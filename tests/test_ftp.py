"""Offline FTPS adapter tests. No network, sudo, real UIDs or system mutations."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ccp_ftp", ROOT / "agent/ccp_ftp.py")
ftp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ftp)
NAME = "publish@example.org"
PASSWORD = "test-secret-1234"


class TestFTPS(unittest.TestCase):
    def setUp(self):
        self.temp_root = Path(tempfile.gettempdir()).resolve()
        self.root = self.temp_root / ("ccp-test-ftp-" + uuid.uuid4().hex)
        self.root.mkdir(mode=0o755)
        self.addCleanup(self.clean)
        self.database = self.root / "state"
        self.homes = self.root / "homes"
        self.database.mkdir(mode=0o755)
        self.homes.mkdir(mode=0o755)
        self.live = self.database / "users.pdb"
        self.calls = []
        self.fail_compile = False
        original_mkdir = Path.mkdir

        def mock_mkdir(path, mode=0o777, parents=False, exist_ok=False):
            # Python 3.12 may apply a Windows ACL for mode 0700.
            return original_mkdir(path, 0o755, parents, exist_ok)

        for item in (patch.object(ftp, "STATE", self.database),
                     patch.object(ftp, "HOMES", self.homes),
                     patch.object(ftp, "host", return_value=("/test/pure-pw", 1001, 1002)),
                     patch.object(ftp, "trusted"), patch.object(ftp, "check_home"),
                     patch.object(os, "chown", create=True),
                     patch.object(Path, "mkdir", mock_mkdir),
                     patch.object(ftp.subprocess, "run", self.mock_run)):
            item.start()
            self.addCleanup(item.stop)

    def clean(self):
        self.assertFalse(self.root.is_symlink())
        self.assertEqual(self.root.resolve(), self.root)
        self.assertEqual(self.root.parent, self.temp_root)
        self.assertRegex(self.root.name, r"^ccp-test-ftp-[0-9a-f]{32}$")
        shutil.rmtree(self.root)

    def mock_run(self, args, **kwargs):
        self.calls.append(args)
        self.assertEqual(args[0], "/test/pure-pw")
        self.assertNotIn(PASSWORD, str(args))
        self.assertFalse(kwargs.get("shell"))
        self.assertEqual(kwargs["env"], ftp.ENV)
        source = Path(args[args.index("-f") + 1])
        self.assertEqual(source.parent.parent, self.database)
        if args[1] == "useradd":
            password, repeat = kwargs["input"].splitlines()
            self.assertEqual(password, repeat)
            home = args[args.index("-d") + 1]
            self.assertEqual(home, (self.homes / args[2]).as_posix())
            # A deterministic stand-in for Pure-FTPd's hash, used only in these fixtures.
            marker = "$argon2id$" + hashlib.sha256(password).hexdigest()
            source.write_text(f"{args[2]}:{marker}:1001:1002::{home}/./:::::::::::::\n", encoding="ascii")
        elif args[1] == "mkdb":
            self.assertEqual(kwargs["input"], b"")
            if self.fail_compile:
                return subprocess.CompletedProcess(args, 1, b"", PASSWORD.encode())
            Path(args[2]).write_bytes(b"PDB\n" + source.read_bytes())
        else:
            self.fail("Unexpected command")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    def create(self, name=NAME):
        return ftp.manage({"op": "create", "name": name, "password": PASSWORD})

    def test_lifecycle_and_isolation(self):
        self.assertEqual(ftp.manage({"op":"list"}), {"accounts":[]})
        result = self.create()
        self.assertEqual(result, {"name":NAME, "enabled":True})
        self.create("other@example.org")
        self.assertTrue((self.homes / NAME).is_dir())
        before = self.live.read_bytes()
        self.assertNotIn(PASSWORD.encode(), before)
        ftp.manage({"op":"reset","name":NAME,"password":"test-secret-9876"})
        self.assertNotEqual(before, self.live.read_bytes())
        private_data = self.homes / NAME / "kept.txt"
        private_data.write_text("kept", encoding="ascii")
        ftp.manage({"op":"suspend","name":NAME})
        self.assertNotIn(NAME.encode(), self.live.read_bytes())
        self.assertIn(b"other@example.org", self.live.read_bytes())
        status = ftp.manage({"op":"list"})
        self.assertNotIn("entry", json.dumps(status))
        self.assertNotIn("argon2", json.dumps(status))
        self.assertIn({"name":NAME, "enabled":False}, status["accounts"])
        self.assertRaises(ftp.ProvisionError, ftp.manage,
                          {"op":"reset","name":NAME,"password":PASSWORD})
        ftp.manage({"op":"resume","name":NAME})
        self.assertIn(NAME.encode(), self.live.read_bytes())
        self.assertEqual(private_data.read_text(encoding="ascii"), "kept")

    def test_last_suspension(self):
        self.create()
        ftp.manage({"op":"suspend","name":NAME})
        self.assertEqual(self.live.read_bytes(), b"PDB\n")
        self.assertRaises(ftp.ProvisionError, ftp.manage, {"op":"suspend","name":NAME})

    def test_bad_requests_rejected_before_execution(self):
        for name in (None, "../bad@example.org", "-u@example.org", "bad@localhost",
                     "bad@ex ample.org", "user@a.com\n", "a@1.23", "a"*65 + "@example.com"):
            self.assertRaises(ftp.ProvisionError, self.create, name)
        for password in ("tiny", PASSWORD + "\n", "a"*73, PASSWORD + "\x00x", []):
            self.assertRaises(ftp.ProvisionError, ftp.manage,
                              {"op":"create","name":NAME,"password":password})
        for data in (None, {}, {"op":"list","uid":0}, {"op":"delete","name":NAME},
                     {"op":"suspend","name":NAME,"path":"/root"}):
            self.assertRaises(ftp.ProvisionError, ftp.manage, data)
        self.assertFalse(self.calls)

    def test_puredb_failure_rolls_back_new_home_and_hides_error_stream(self):
        self.create()
        original = self.live.read_bytes()
        self.fail_compile = True
        with self.assertRaises(ftp.ProvisionError) as error:
            self.create("new@example.org")
        self.assertNotIn(PASSWORD, str(error.exception))
        self.assertFalse((self.homes / "new@example.org").exists())
        self.assertEqual(original, self.live.read_bytes())
        self.assertFalse(list(self.database.glob(".stage-*")))

    def test_interrupted_promotion_recovers_matching_version(self):
        self.create()
        original_replace = Path.replace

        def replace(path, destination):
            if destination == self.live:
                raise OSError("fixture")
            return original_replace(path, destination)

        with patch.object(Path, "replace", replace):
            self.assertRaises(ftp.ProvisionError, ftp.manage, {"op":"suspend","name":NAME})
        self.assertEqual(ftp.manage({"op":"list"})["accounts"], [{"name":NAME,"enabled":True}])
        ftp.manage({"op":"suspend","name":NAME})
        self.assertNotIn(NAME.encode(), self.live.read_bytes())

    def test_refuse_replaced_puredb_or_altered_homes(self):
        self.create()
        self.assertRaises(ftp.ProvisionError, self.create)
        self.live.write_bytes(b"unexpected")
        self.assertRaises(ftp.ProvisionError, ftp.manage, {"op":"list"})
        invalid = {"enabled":True, "entry":f"{NAME}:$argon2id${'x'*32}:1001:1002::/tmp/./:::"}
        self.assertRaises(ftp.ProvisionError, ftp.check_row, NAME, invalid, 1001, 1002)
        (self.homes / "old@example.org").mkdir(mode=0o755)
        self.assertRaises(ftp.ProvisionError, self.create, "old@example.org")

    def test_no_takeover_of_existing_home(self):
        (self.homes / NAME).mkdir(mode=0o755)
        self.assertRaises(ftp.ProvisionError, self.create)
        self.assertFalse(self.calls)

    def test_service_spec(self):
        unit = (ROOT / "deploy/ftp-cloud-core-ftps.service").read_text(encoding="utf-8")
        self.assertIn("ExecStart=" + ftp.START, unit.splitlines())
        self.assertIn(" -Y 3 -E -A ", ftp.START)
        self.assertEqual(ftp.START.count(" -l "), 1)
        self.assertIn(" -l puredb:/var/lib/cloud-core-ftps/users.pdb ", ftp.START)


@unittest.skipUnless(shutil.which("php"), "Requires PHP CLI")
class TestFTPSPHP(unittest.TestCase):
    def test_api_guards_and_auditing(self):
        source = r"""
        require 'modules/hosting.php';
        require 'modules/ftp.php';
        function panel_db():PDO { static $db; return $db ??= new PDO('sqlite::memory:'); }
        function panel_can_manage():bool { return $GLOBALS['managed']; }
        function audit($action,$detail) { $GLOBALS['log'][]=[$action,$detail]; }
        function panel_agent($action,$params) {
            if ($action!=='ftp' || !isset($params['payload'])) throw new Exception('Routing error');
            $data=$params['payload'];
            if ($data['op']==='list') return ['accounts'=>[['name'=>'orphan@example.org','enabled'=>true]]];
            return ['name'=>$data['name'], 'enabled'=>$data['op']!=='suspend', 'password'=>'secret'];
        }
        function check($result) { if (!$result) throw new Exception('Failed test assertion'); }
        function denied($op,$data) {
            try { ftp_api($op,$data); } catch (RuntimeException $error) { return; }
            throw new Exception('Expected rejection');
        }
        hosting_db()->exec("INSERT INTO hosting_items(kind,name,site_id) VALUES
            ('websites','example.org',NULL),('ftp','user@example.org',1)");
        $managed=false;
        $body=['name'=>'user@example.org','confirmed'=>true,'password'=>'test-secret-1234'];
        check(!ftp_api('ftp.list',[])['ready']);
        denied('ftp.create',$body);
        $managed=true;
        check(count(ftp_api('ftp.list',[])['accounts'])===2);
        denied('ftp.create',['confirmed'=>false]+$body);
        denied('ftp.create',['password'=>'short']+$body);
        denied('ftp.create',['name'=>'unknown@example.org']+$body);
        check(ftp_api('ftp.create',$body)===['name'=>'user@example.org','enabled'=>true]);
        check(count($log)===1 && !str_contains(json_encode($log),'secret'));
        hosting_db()->exec("UPDATE hosting_items SET archived=1 WHERE id=1");
        denied('ftp.resume',$body);
        check(ftp_api('ftp.suspend',$body)['enabled']===false);
        check(ftp_api('ftp.suspend',['name'=>'orphan@example.org','confirmed'=>true])['enabled']===false);
        denied('ftp.delete',$body);
        """
        result = subprocess.run(["php", "-r", source], cwd=ROOT, capture_output=True, text=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class TestServiceChecks(unittest.TestCase):
    def test_only_expected_active_ftps_service_is_accepted(self):
        account = SimpleNamespace(pw_uid=733, pw_gid=733, pw_shell="/usr/sbin/nologin")
        details = (f"ActiveState=active\nFragmentPath={ftp.UNIT}\nNeedDaemonReload=no\n"
                   f"ExecStart={{ path=/usr/sbin/pure-ftpd ; argv[]={ftp.START} ; ignore_errors=no }}\n")
        with (patch.dict("sys.modules", {"pwd":SimpleNamespace(getpwnam=lambda _:account)}),
              patch.object(os, "geteuid", return_value=0, create=True),
              patch.object(ftp, "trusted"),
              patch.object(Path, "exists", return_value=True),
              patch.object(Path, "read_text", return_value="ExecStart=" + ftp.START),
              patch.object(ftp, "run", return_value=details) as command):
            self.assertEqual(ftp.host()[1:], (733,733))
            for bad in (details.replace("=active", "=inactive"),
                        details.replace("-Y 3", "-Y 1"),
                        details.replace("Reload=no", "Reload=yes"),
                        details + "DropInPaths=/etc/local.conf\n"):
                command.return_value = bad
                self.assertRaises(ftp.ProvisionError, ftp.host)
            command.return_value = details
            account.pw_shell = "/bin/bash"
            self.assertRaises(ftp.ProvisionError, ftp.host)


if __name__ == "__main__":
    unittest.main()
