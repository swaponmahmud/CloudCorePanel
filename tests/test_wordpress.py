"""Local fixtures for WordPress. No external network, system accounts or database needed."""
import hashlib
import importlib.util
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ccp_wordpress", ROOT / "agent/ccp_wordpress.py")
wp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wp)
DOMAIN = "portal.example.test"
DATA = {"domain": DOMAIN, "title": "পরীক্ষা", "admin": "site-owner", "email": "owner@example.test",
        "version": "8.3", "password": "Only-a-fixture-1234", "dbName": "ccp_wp_db",
        "dbUser": "ccpu_portal_dcf3e9a0", "dbPassword": "dummySecret-database"}
CHECK = {"op": "check", "domain": DOMAIN, "version": "8.3"}


def archive(*additional):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as package:
        package.writestr("wordpress/", "")
        for name in wp.REQUIRED:
            content = "<?php $x=0;\n"
            if name == "wp-includes/version.php":
                content = "<?php\n$wp_version = '7.1.2';\n"
            package.writestr("wordpress/" + name, content)
        for name in additional:
            package.writestr(name, b"other")
    return output.getvalue()


class Validation(unittest.TestCase):
    def test_fields(self):
        wp._validate(DATA)
        wp._validate(CHECK)
        for bad in [None, {}, {**DATA, "source": "https://invalid.test"}, {**CHECK, "title": "x"},
                    {**CHECK, "op": "create"}, {**DATA, "dbPassword": 0}]:
            with self.assertRaises(wp.ProvisionError):
                wp._validate(bad)
        for field, bad in [("admin", "a"), ("email", "invalid@localhost"), ("title", "<b>name</b>"),
                           ("version", "/bin/sh"), ("domain", "../../etc"), ("password", "short"),
                           ("dbName", "clients"), ("dbUser", "root"), ("dbPassword", "mydb\\password"),
                           ("dbPassword", "aaaa'aaaaaaaaaa"), ("password", "multiple\nlines")]:
            with self.subTest(field=field), self.assertRaises(wp.ProvisionError):
                wp._validate({**DATA, field: bad})

    def test_official_download(self):
        for url in ("http://wordpress.org/", "https://wordpress.org:9999/", "https://wordpress.org.bad/",
                    "https://admin@wordpress.org/", "https://localhost/"):
            with self.assertRaises(ValueError):
                wp._check_url(url)
        bundle = archive()
        digest = hashlib.sha1(bundle, usedforsecurity=False).hexdigest().encode("ascii")
        offers = b'{"offers":[{"current":"7.1.2","download":"https://invalid.test/"}]}'
        with patch.object(wp, "_fetch", side_effect=[offers, digest + b"\n", bundle]) as fetch:
            self.assertEqual(wp._release(), ("7.1.2", bundle))
            self.assertTrue(all("invalid.test" not in c.args[0] for c in fetch.call_args_list))
            self.assertEqual(fetch.call_args_list[-1].args[0], "https://wordpress.org/wordpress-7.1.2.zip")
        with patch.object(wp, "_fetch", side_effect=[offers, b"0" * 40, bundle]):
            with self.assertRaises(zipfile.BadZipFile):
                wp._release()
        with patch.object(wp, "_fetch", return_value=b'{"offers":[{"current":"7.1-beta"}]}') as fetch:
            with self.assertRaises(ValueError):
                wp._release()
            self.assertEqual(fetch.call_count, 1)

    def test_unprivileged_process(self):
        account = SimpleNamespace(pw_uid=901, pw_gid=902)
        with patch.object(wp.subprocess, "Popen") as popen:
            child = popen.return_value
            child.returncode = 0
            child.communicate.return_value = (b"7.1.2", None)
            self.assertEqual(wp._invoke(DATA, account, ROOT), "7.1.2")
            kw = popen.call_args.kwargs
            self.assertEqual((kw["user"], kw["group"], kw["extra_groups"]), (901, 902, []))
            self.assertEqual(kw["umask"], 0o077)
            for key in ("password", "dbPassword"):
                self.assertNotIn(DATA[key], str(popen.call_args))
            self.assertEqual(json.loads(child.communicate.call_args.args[0]), DATA)
            child.returncode = 22
            child.communicate.return_value = (DATA["password"].encode(), None)
            with self.assertRaises(wp.ProvisionError) as exc:
                wp._invoke(DATA, account, ROOT)
            self.assertNotIn(DATA["password"], str(exc.exception))
        with patch.object(wp.os, "geteuid", return_value=0, create=True):
            self.assertEqual(wp._worker(), 25)

    def test_php_secrets(self):
        with patch.object(wp.subprocess, "run") as run:
            wp._php("/usr/bin/php8.3", wp.PHP_INSTALL, DATA)
            self.assertEqual(json.loads(run.call_args.kwargs["input"]), DATA)
            for key in ("password", "dbPassword"):
                self.assertNotIn(DATA[key], str(run.call_args.args))
                self.assertNotIn(DATA[key], str(run.call_args.kwargs["env"]))

    @unittest.skipUnless(shutil.which("php"), "PHP CLI unavailable")
    def test_php_syntax(self):
        for code in (wp.PHP_CHECK, wp.PHP_INSTALL):
            check = subprocess.run(["php", "-l"], input="<?php\n" + code, text=True, capture_output=True)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)

    def test_account_matches_dedicated_site(self):
        name = "ccs" + hashlib.sha256(DOMAIN.encode("ascii")).hexdigest()[:16]
        account = SimpleNamespace(pw_uid=901, pw_gid=900, pw_dir=str(wp.WEB / DOMAIN), pw_shell="/usr/sbin/nologin")
        group = SimpleNamespace(gr_gid=900)
        with patch.dict("sys.modules", {"pwd": SimpleNamespace(getpwnam={name: account}.__getitem__),
                                       "grp": SimpleNamespace(getgrnam={name: group}.__getitem__)}):
            self.assertIs(wp._account(DOMAIN), account)
            account.pw_uid = 0
            with self.assertRaises(wp.ProvisionError):
                wp._account(DOMAIN)


class Staging(unittest.TestCase):
    def setUp(self):
        parent = Path(tempfile.gettempdir()).resolve()
        self.temp = parent / ("ccp-wp-test-" + uuid.uuid4().hex)
        self.temp.mkdir(mode=0o755)
        self.addCleanup(shutil.rmtree, self.temp)
        self.home = self.temp / DOMAIN
        self.home.mkdir()
        self.site = self.home / "wordpress"
        self.account = SimpleNamespace(pw_uid=self.home.stat().st_uid, pw_gid=self.home.stat().st_gid)
        for item in (patch.object(wp, "WEB", self.temp), patch.object(wp, "_trusted"),
                     patch.object(wp, "_account", return_value=self.account),
                     patch.object(wp.os, "chown", create=True)):
            item.start()
            self.addCleanup(item.stop)
        if os.name == "nt":
            # Windows 0700 applies a private ACL that blocks sandbox cleanup.
            original = Path.mkdir

            def mkdir(path, mode=0o777, parents=False, exist_ok=False):
                return original(path, 0o755 if mode == 0o700 else mode, parents, exist_ok)

            item = patch.object(Path, "mkdir", mkdir)
            item.start()
            self.addCleanup(item.stop)

    def test_download_and_configuration(self):
        wp._unpack(self.home, archive("wordpress/wp-content/plugins/akismet/.htaccess"), "7.1.2")
        self.assertFalse((self.home / "wp-content/plugins/akismet/.htaccess").exists())
        wp._config(self.home, DATA)
        config = self.home / "wp-config.php"
        raw = config.read_text()
        self.assertIn("https://" + DOMAIN, raw)
        self.assertIn(DATA["dbPassword"], raw)
        self.assertNotIn(DATA["password"], raw)
        self.assertIn("FORCE_SSL_ADMIN", raw)
        self.assertEqual(raw.count("_SALT'"), 4)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(config.stat().st_mode), 0o600)
        with self.assertRaises(FileExistsError):
            wp._config(self.home, DATA)
        if shutil.which("php"):
            self.assertEqual(subprocess.run(["php", "-l", str(config)], capture_output=True).returncode, 0)

    def test_bad_archives(self):
        symlink = zipfile.ZipInfo("wordpress/link")
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        for i, name in enumerate(("wordpress/../escape", "wordpress/./bad", "wordpress/wp-config.php",
                                  "wordpress/a//b", "external/file", "wordpress/c:/bad", symlink)):
            folder = self.home / str(i)
            folder.mkdir()
            with self.subTest(member=i), self.assertRaises(ValueError):
                wp._unpack(folder, archive(name), "7.1.2")
        self.assertFalse((self.home / "escape").exists())
        with self.assertRaises(ValueError):
            wp._unpack(self.home, archive(), "7.2")

    def test_existing_site(self):
        self.site.mkdir()
        prior = self.site / "index.php"
        prior.write_text("existing")
        with patch.object(wp, "_invoke") as invoke:
            for data in (CHECK, DATA):
                with self.assertRaises(wp.ProvisionError):
                    wp.manage(data)
            invoke.assert_not_called()
        self.assertEqual(prior.read_text(), "existing")

    def test_incomplete_install(self):
        with patch.object(wp, "_invoke", side_effect=wp.ProvisionError("Unavailable.")), \
                patch.object(shutil.rmtree, "avoids_symlink_attacks", True):
            with self.assertRaises(wp.ProvisionError):
                wp.manage(DATA)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_stage_before_activation(self):
        def fixture(data, user, cwd):
            self.assertEqual(user, self.account)
            self.assertFalse(self.site.exists())
            if data == CHECK:
                return None
            wp._unpack(cwd, archive(), "7.1.2")
            wp._config(cwd, data)
            return "7.1.2"

        original = Path.lstat

        def metadata(path):
            info = original(path)
            if os.name == "nt" and path.name == "wp-config.php":
                return SimpleNamespace(st_mode=stat.S_IFREG | 0o600, st_nlink=1, st_uid=self.account.pw_uid)
            return info

        with patch.object(wp, "_invoke", side_effect=fixture), patch.object(Path, "lstat", metadata):
            self.assertTrue(wp.manage(CHECK)["ready"])
            self.assertEqual(list(self.home.iterdir()), [])
            result = wp.manage(DATA)
        self.assertEqual(result, {"domain": DOMAIN, "version": "7.1.2", "installed": True,
                                  "adminUrl": "https://" + DOMAIN + "/wp-admin/"})
        self.assertTrue((self.site / "wp-config.php").is_file())
        self.assertNotIn(DATA["password"], str(result))
        self.assertNotIn(DATA["dbPassword"], str(result))


if __name__ == "__main__":
    unittest.main()
