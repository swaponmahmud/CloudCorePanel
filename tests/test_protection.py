"""Protection helper fixtures. Never call real firewall or system services."""
import importlib.util
import shutil
import stat
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("protection", ROOT / "agent/ccp_protection.py")
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
ACTIVE = "Status: active\n22/tcp ALLOW 192.0.2.44\n"
WEB = ACTIVE + "80,443/tcp   ALLOW   Anywhere\n80,443/tcp (v6) ALLOW Anywhere (v6)\n"
FAIL = {p.FAILUNIT: {"ActiveState": "active"}}


class Protection(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.gettempdir()).resolve() / ("ccp-protection-" + uuid.uuid4().hex)
        self.temp.mkdir(mode=0o755)
        self.addCleanup(shutil.rmtree, self.temp)
        self.run = self.mock(patch.object(p, "_run"))
        self.trusted = self.mock(patch.object(p, "_trusted"))
        self.mock(patch.object(p, "WAF", self.temp / "waf"))
        self.mock(patch.object(p, "SNAPSHOTS", self.temp / "snapshots"))

    def mock(self, item):
        self.addCleanup(item.stop)
        return item.start()

    def test_validation(self):
        for value in (None, {}, {"op": "start"}, {"op": "allowWeb", "port": 22}, {"op": "startFail2ban", "cmd": "x"},
                      {"op": "prepareWaf", "domain": "../example.test"}, {"op": "prepareWaf", "domain": "a..b"},
                      {"op": "backupNow", "path": "/etc"}, {"op": "status", "args": []}):
            with self.assertRaises(p.ProvisionError):
                p.manage(value)
        self.run.assert_not_called()

    def test_active_web_firewall_only(self):
        with patch.object(Path, "is_file", return_value=True):
            for status in ("Status: inactive\n", "UNKNOWN", ACTIVE + "80/tcp DENY Anywhere\n"):
                self.run.reset_mock()
                self.run.return_value = status
                with self.assertRaises(p.ProvisionError):
                    p.manage({"op": "allowWeb"})
                self.run.assert_called_once_with(p.UFW, "status")
            self.run.reset_mock()
            self.run.side_effect = [ACTIVE, "", WEB]
            self.assertEqual(p.manage({"op": "allowWeb"}), {"web": True})
            self.assertEqual(self.run.call_args_list, [call(p.UFW, "status"),
                             call(p.UFW, "allow", "proto", "tcp", "from", "any", "to", "any", "port", "80,443"),
                             call(p.UFW, "status")])

    def test_single_missing_port(self):
        with patch.object(Path, "is_file", return_value=True):
            self.run.side_effect = [ACTIVE + "443/tcp ALLOW Anywhere\n", "", WEB]
            p.manage({"op": "allowWeb"})
            self.assertEqual(self.run.call_args_list[1].args[-1], "80")
            self.run.reset_mock()
            self.run.side_effect = [WEB]
            self.assertTrue(p.manage({"op": "allowWeb"})["web"])
            self.run.assert_called_once_with(p.UFW, "status")

    def test_service_status_without_private_output(self):
        self.run.return_value = ("Id=fail2ban.service\nLoadState=loaded\nActiveState=active\nSecret=private\n\n"
                                 f"Id={p.TIMER}\nLoadState=loaded\nActiveState=active\n\n"
                                 f"Id={p.BACKUP}\nLoadState=loaded\nActiveState=failed\nResult=exit-code\n")
        with patch.object(Path, "is_file", return_value=False), patch.object(p, "_waf_ready", return_value=False):
            self.assertEqual(p.manage({"op": "status"}), {"web": False, "ufw": "missing",
                             "fail2ban": "active", "waf": False, "backupTimer": True, "backupRunning": False,
                             "backupFailed": True, "backupLast": None})

    def test_fail2ban(self):
        inactive = {p.FAILUNIT: {"ActiveState": "inactive"}}
        with patch.object(p, "_services", side_effect=[inactive, FAIL, FAIL, FAIL, inactive, FAIL, {}]):
            p.manage({"op": "startFail2ban"})
            p.manage({"op": "reloadFail2ban"})
            for op in ("reloadFail2ban", "startFail2ban", "startFail2ban"):
                with self.assertRaises(p.ProvisionError):
                    p.manage({"op": op})
        self.assertEqual(self.run.call_args_list, [
            call(p.FAILCLIENT, "-t"), call(p.SYSTEMCTL, "--no-ask-password", "start", p.FAILUNIT),
            call(p.FAILCLIENT, "-t"), call(p.FAILCLIENT, "reload")])

    def test_backup_service(self):
        with patch.object(p, "_services", side_effect=[{}, {p.BACKUP: {"ActiveState": "activating"}},
                                                       {p.BACKUP: {"ActiveState": "inactive"}}]):
            for _ in range(2):
                with self.assertRaises(p.ProvisionError):
                    p.manage({"op": "backupNow"})
            self.assertTrue(p.manage({"op": "backupNow"})["queued"])
        self.run.assert_called_once_with(p.SYSTEMCTL, "--no-ask-password", "--no-block", "start", p.BACKUP)

    def test_last_backup(self):
        for name in ("20261225T150100Z-3210abcd", "invalid", "20261231T000000Z-00000000", "20261340T200000Z-0000aaaa"):
            folder = p.SNAPSHOTS / name
            folder.mkdir(parents=True)
            if "31T" not in name:
                (folder / "manifest.json").write_text("private contents")
        self.trusted.side_effect = lambda path, **kw: path.lstat()
        self.assertEqual(p._last_backup(), "2026-12-25T15:01:00Z")

    def test_prepare_immutable_waf(self):
        request = {"op": "prepareWaf", "domain": "client.test"}
        with patch.object(p, "_waf_ready", side_effect=[False, True, True, True]):
            with self.assertRaises(p.ProvisionError):
                p.manage(request)
            self.assertFalse(p.WAF.exists())
            for _ in range(2):
                self.assertTrue(p.manage(request)["prepared"])
            file = p.WAF / "client.test.rules"
            self.assertEqual(file.read_text(), p.INCLUDE)
            rules = (p.WAF / "cloud-core-crs.conf").read_text()
            self.assertIn("SecRuleEngine On", rules)
            self.assertIn("/usr/share/modsecurity-crs/rules/*.conf", rules)
            file.write_text("local change")
            with self.assertRaises(p.ProvisionError):
                p.manage(request)
            self.assertEqual(file.read_text(), "local change")
        self.run.assert_not_called()

    def test_untrusted_paths(self):
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o777)):
            with self.assertRaises(p.ProvisionError):
                TRUSTED(p.WAF, directory=True)
        self.trusted.side_effect = p.ProvisionError("bad ownership")
        self.assertFalse(p._waf_ready())


TRUSTED = p._trusted
if __name__ == "__main__":
    unittest.main()
