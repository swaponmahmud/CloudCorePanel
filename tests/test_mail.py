"""Offline tests. No real service, mail database or privileged account is touched."""
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ccp_mail", ROOT / "agent/ccp_mail.py")
mail = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mail)
EMAIL = "help@example.org"
DIGEST = "$argon2id$v=19$m=65536,t=4,p=1$" + "b" * 22 + "$" + "f" * 43
CREATE = {"op": "create", "email": EMAIL, "digest": DIGEST}


class MailPreflight(unittest.TestCase):
    def test_configuration_and_permission_checks(self):
        user = SimpleNamespace(pw_uid=1100, pw_gid=1100, pw_shell="/usr/sbin/nologin")
        mocks = {"pwd": SimpleNamespace(getpwnam=lambda name: user),
                 "grp": SimpleNamespace(getgrnam=lambda name: SimpleNamespace(gr_gid=121))}
        perms = {mail.HOME: (1100, 1100, stat.S_IFDIR | 0o700),
                 mail.ACCOUNTS.parent: (0, 121, stat.S_IFDIR | 0o750),
                 mail.ACCOUNTS: (0, 121, stat.S_IFREG | 0o640)}

        def metadata(path):
            uid, gid, mode = perms.get(path, (0, 0, stat.S_IFDIR | 0o755))
            return SimpleNamespace(st_uid=uid, st_gid=gid, st_mode=mode, st_nlink=1, st_size=100)

        block = " {\n  args = " + str(mail.ACCOUNTS) + "\n  driver = passwd-file\n}\n"
        conf = "passdb" + block + "userdb" + block
        outputs = {"--version": "2.3.21", "-n": conf, "-l": "ARGON2ID CRYPT",
                   "ssl": "required", "auth_cache_size": "0",
                   "virtual_mailbox_domains": "example.org, Other.org",
                   "virtual_transport": "lmtp:unix:private/dovecot-lmtp",
                   "smtpd_recipient_restrictions": "reject_unauth_destination, reject_unverified_recipient"}
        with patch.dict("sys.modules", mocks), patch.object(Path, "lstat", metadata), \
                patch.object(mail, "_command", side_effect=lambda *cmd: outputs.get(cmd[-1], "")):
            self.assertEqual(mail._preflight(), (1100, 1100, 121, ["example.org", "other.org"]))
            for key, bad in [("-n", conf + "passdb {\n  driver = pam\n}\n"),
                             ("auth_cache_size", "1M"), ("ssl", "no"), ("--version", "2.4.2"),
                             ("virtual_mailbox_domains", "hash:/etc/postfix/domains"),
                             ("smtpd_recipient_restrictions", "permit_mynetworks")]:
                with patch.dict(outputs, {key: bad}), self.assertRaises(mail.ProvisionError):
                    mail._preflight()
            perms[mail.ACCOUNTS] = (0, 121, stat.S_IFREG | 0o644)
            with self.assertRaises(mail.ProvisionError):
                mail._preflight()


class Mail(unittest.TestCase):
    def setUp(self):
        parent = Path(tempfile.gettempdir()).resolve()
        self.base = parent / ("ccp-mail-test-" + uuid.uuid4().hex)
        self.base.mkdir(mode=0o755)
        self.file = self.base / "accounts"
        self.file.write_bytes(mail.HEADER.encode())
        self.addCleanup(self.base.rmdir)
        self.addCleanup(self.file.unlink)
        for mock in (
            patch.object(mail, "ACCOUNTS", self.file),
            patch.object(mail, "HOME", PurePosixPath("/srv/ccp-vmail")),
            patch.object(mail, "_preflight", return_value=(1100, 1100, 121, ["example.org"])),
            patch.object(os, "fchown", create=True),
            patch.object(os, "fchmod", create=True),
            patch.object(mail, "_command", return_value=""),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def test_lifecycle_and_redaction(self):
        for op, enabled in (("create", True), ("reset", True), ("suspend", False), ("resume", True)):
            request = dict(CREATE, op=op)
            if op == "suspend":
                del request["digest"]
            if op == "reset":
                request["digest"] = DIGEST[:-1] + "z"
            reply = mail.manage(request)
            listing = mail.manage({"op": "status"})
            self.assertEqual(listing["accounts"], [{"email": EMAIL, "enabled": enabled}])
            self.assertNotIn("argon", json.dumps([reply, listing]))
            data = self.file.read_bytes().decode()
            self.assertIn("/srv/ccp-vmail/example.org/help::", data)
            if enabled:
                self.assertIn("{ARGON2ID}" + request["digest"], data)
            else:
                self.assertIn("nologin=y", data)
                self.assertNotIn("argon2id", data)
        self.assertEqual(mail._command.call_count, 2)

    def test_reject_injection_and_wrong_hash(self):
        bad = [
            dict(CREATE, email=x) for x in ("../test@example.org", "aa+bb@example.org",
                                             "bad:name@example.org", "user@attacker.example",
                                             "-a@example.org", "a\nb@example.org", [], "ü@example.org")
        ]
        for req in bad + [dict(CREATE, digest="secret"), dict(CREATE, password="secret"),
                          dict(CREATE, digest=DIGEST + ":inject"), None, {"op": "delete"}]:
            with self.assertRaises(mail.ProvisionError):
                mail.manage(req)
        self.assertEqual(self.file.read_bytes(), mail.HEADER.encode())

    def test_reject_stale_or_duplicate_operations(self):
        with self.assertRaises(mail.ProvisionError):
            mail.manage(dict(CREATE, op="reset"))
        mail.manage(CREATE)
        with self.assertRaises(mail.ProvisionError):
            mail.manage(CREATE)
        mail.manage({"op": "suspend", "email": EMAIL})
        with self.assertRaises(mail.ProvisionError):
            mail.manage(dict(CREATE, op="reset"))

    def test_suspension_after_domain_removed_and_kick_failure(self):
        mail.manage(CREATE)
        mail._preflight.return_value = (1100, 1100, 121, ["elsewhere.example"])
        mail._command.side_effect = mail.ProvisionError("mock kick failure")
        result = mail.manage({"op": "suspend", "email": EMAIL})
        self.assertTrue(result["warning"])
        self.assertFalse(result["enabled"])

    def test_foreign_file_left_intact(self):
        for data in (b"# another file\n", mail.HEADER.encode()+b"bad:line\n"):
            self.file.write_bytes(data)
            with self.assertRaises(mail.ProvisionError):
                mail.manage(CREATE)
            self.assertEqual(self.file.read_bytes(), data)

    def test_atomic_save_failure_leaves_original(self):
        with patch.object(os, "replace", side_effect=OSError("simulated")):
            with self.assertRaises(mail.ProvisionError):
                mail.manage(CREATE)
        self.assertEqual(self.file.read_bytes(), mail.HEADER.encode())
        self.assertEqual(list(self.base.iterdir()), [self.file])

    @unittest.skipUnless(shutil.which("php"), "PHP unavailable")
    def test_php_secret_stops_before_agent(self):
        code = r"""<?php
        require 'modules/mail.php';
        function panel_can_manage(){return true;}
        function hosting_query($q,$args){return new class{function fetchColumn(){return 1;}};}
        function hosting_string($data,$key,$max){return $data[$key];}
        function panel_agent($action,$request){return $request['payload'];}
        function audit($event,$detail){if($detail!=='help@example.org')exit(1);}
        $args=['email'=>'help@example.org','password'=>'mail fixture secret'];
        try {mail_api('mail.create',$args);exit(2);}catch(RuntimeException $e){}
        if(!defined('PASSWORD_ARGON2ID'))exit(77);
        $payload=mail_api('mail.create',$args+['confirm'=>true]);
        if(!password_verify($args['password'],$payload['digest']))exit(3);
        echo json_encode($payload);"""
        result = subprocess.run(["php"], input=code, text=True, cwd=ROOT,
                                capture_output=True, timeout=10)
        if result.returncode == 77:
            self.skipTest("PHP lacks Argon2id")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("mail fixture secret", result.stdout)
        mail.manage(json.loads(result.stdout))


if __name__ == "__main__":
    unittest.main()

