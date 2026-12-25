"""Run with python3 -B -m unittest discover -s agent -v. No host writes or service calls."""
import json
from contextlib import nullcontext
from pathlib import Path
from shutil import rmtree
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import panel_agent as agent


def completed(stdout="", code=0, stderr=""):
    return SimpleNamespace(stdout=stdout, returncode=code, stderr=stderr)


class TestAdapter(TestCase):
    def setUp(self):
        # Inherit the workspace ACL on Windows restricted tokens.
        root = Path(__file__).resolve().parent / ("panel-test-" + uuid4().hex)
        root.mkdir()
        self.addCleanup(rmtree, root)
        for key in ("PROC", "SYS", "WEB_DIR", "NGINX_DIR"):
            directory = root / key
            directory.mkdir()
            self.start(patch.object(agent, key, directory))
        # Reject unexpected subprocess calls even when the suite runs on Linux.
        self.start(patch.object(agent.subprocess, "run", side_effect=AssertionError("Real command")))
        self.command = self.start(patch.object(agent, "command", return_value=completed()))

    def start(self, replacement):
        self.addCleanup(replacement.stop)
        return replacement.start()

    def fixture(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    def test_json_protocol(self):
        for raw in (b"{", b"\xff", b"\n", b"x" * 4097, b"[" * 2000):
            self.assertFalse(agent.handle(raw, [])["ok"])
        self.assertFalse(agent.handle(b'{"action":"sites"}', ["--other"])["ok"])
        with patch.object(agent.sys, "platform", "linux"):
            reply = agent.handle(b'{"action":"sites"}', [])
            self.assertEqual(json.loads(json.dumps(reply)), {"ok": True, "data": []})
            self.assertFalse(agent.handle(b'{"action":"site.create"}', [])["ok"])

    def test_strict_read_and_write_modes(self):
        for request in (None, [], {}, {"action": ["sites"]}, {"action": "shell"},
                        {"action": "metrics", "argv": "unused"},
                        {"action": "site.create", "domain": "demo.example"}):
            with self.assertRaises(agent.PanelError):
                agent.dispatch(request)
        for request in ({"action": "sites"}, {"action": "site.enable"},
                        {"action": "service.restart", "name": "ssh"},
                        {"action": "service.restart", "name": "nginx --all"},
                        {"action": "nginx.reload", "arg": "custom"}):
            with self.assertRaises(agent.PanelError):
                agent.dispatch(request, manage=True)
        self.command.assert_not_called()

    def test_domain_validation(self):
        self.assertEqual(agent.domain_name("APP.SALES-1.EXAMPLE"), "app.sales-1.example")
        for value in (None, "", "127.0.0.1", "localhost", "site.", "bad..example",
                      "*.example", "x.example\n", "../outside.example", "-x.example",
                      "x-.example", "test.example; return 200", "server.test/path",
                      "a" * 64 + ".test", "é.com", "foo.example\x00", "a.b:80"):
            with self.assertRaises(agent.PanelError, msg=repr(value)):
                agent.domain_name(value)

    def test_metrics(self):
        self.fixture(agent.PROC / "stat", "cpu 10 2 5 80 3 0 0 0 10 0\n")
        self.fixture(agent.PROC / "net/dev", "header\ncolumns\n"
                     "lo: 5000 0 0 0 0 0 0 0 5000\neth0: 200 0 0 0 0 0 0 0 300\n")
        self.fixture(agent.SYS / "class/net/eth0/operstate", "up\n")
        for name in ("sda", "dm-0", "loop0"):
            (agent.SYS / "block" / name).mkdir(parents=True)
        self.fixture(agent.PROC / "diskstats", "8 0 sda 0 0 9 0 0 0 15 0\n"
                     "8 1 sda1 0 0 9 0 0 0 15 0\n253 0 dm-0 0 0 30 0 0 0 60 0\n")
        self.fixture(agent.PROC / "meminfo", "MemTotal: 1024 kB\nMemAvailable: 768 kB\n"
                     "SwapTotal: 512 kB\nSwapFree: 500 kB\n")
        self.fixture(agent.PROC / "uptime", "142.51 240.28")
        self.fixture(agent.PROC / "cpuinfo", "processor: 0\nmodel name : Test CPU\n")
        sample = agent.io_sample()
        self.assertEqual(sample["ticks"], 100)
        self.assertEqual(sample["idle"], 83)
        self.assertEqual(sample["diskReadBytes"], 9 * 512)
        self.assertEqual(sample["diskWriteBytes"], 15 * 512)
        self.assertEqual((sample["rxBytes"], sample["txBytes"]), (200, 300))
        self.assertEqual(sample["interfaces"][1]["state"], "up")
        after = dict(sample, ticks=200, idle=158, rxBytes=250, txBytes=0,
                     timestamp=sample["timestamp"] + 0.25)
        self.start(patch.object(agent, "io_sample", side_effect=[sample, after]))
        self.start(patch.object(agent.os, "getloadavg", create=True, return_value=(1, 2, 3)))
        self.start(patch.object(agent.platform, "freedesktop_os_release",
                                return_value={"PRETTY_NAME": "Test OS"}))
        for name in ("node", "release", "machine"):
            self.start(patch.object(agent.platform, name, return_value="mock"))
        self.start(patch.object(agent.time, "sleep"))
        self.start(patch.object(agent.shutil, "disk_usage",
                                return_value=SimpleNamespace(total=200, used=120, free=75)))
        result = agent.dispatch({"action": "metrics"})
        self.assertEqual(result["memoryUsed"], 256 * 1024)
        self.assertEqual(result["swapUsed"], 12 * 1024)
        self.assertEqual(result["diskUsed"], 120)
        self.assertEqual(result["cpuModel"], "Test CPU")
        self.assertEqual(result["uptimeSeconds"], 142)
        self.assertEqual(result["load"], [1, 2, 3])
        self.assertEqual(result["cpuPercent"], 25.0)
        self.assertEqual(result["rxBps"], 200)
        self.assertEqual(result["txBps"], 0)

    def test_storage(self):
        self.fixture(agent.PROC / "self/mounts", "/dev/sda / ext4 rw 0 0\nproc /proc proc rw 0 0\n"
                     "/dev/loop0 /snap/core squashfs ro 0 0\n/dev/sdb /data\\040disk xfs rw 0 0\n")
        with patch.object(agent.shutil, "disk_usage", return_value=SimpleNamespace(
                total=200, used=120, free=80)):
            rows = agent.storage()
        self.assertEqual([row["mount"] for row in rows], ["/", "/data disk"])

    def test_processes_and_services(self):
        self.command.return_value = completed(" 24 admin 1.5 100 worker thread\n" * 55)
        rows = agent.processes()
        self.assertEqual(len(rows), 50)
        self.assertEqual(rows[0]["memoryBytes"], 102400)
        self.assertEqual(rows[0]["name"], "worker thread")
        self.command.return_value = completed(
            "Id=nginx.service\nActiveState=active\nLoadState=loaded\nUnitFileState=enabled\n\n"
            "Id=apache2.service\nLoadState=not-found\n\n"
            "Id=ssh.service\nLoadState=loaded\nActiveState=inactive\nUnitFileState=disabled\n", code=4)
        rows = agent.services()
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["enabled"])
        self.assertFalse(rows[1]["restartable"])
        self.command.return_value = completed(code=1)
        with self.assertRaises(agent.PanelError):
            agent.services()

    def test_service_allowlist(self):
        self.start(patch.object(agent, "management_lock", return_value=nullcontext()))
        agent.dispatch({"action": "service.restart", "name": "php8.3-fpm"}, manage=True)
        self.assertEqual(self.command.call_args.args[0], [
            agent.SYSTEMCTL, "--no-ask-password", "restart", "php8.3-fpm.service"])
        self.command.return_value = completed(code=1)
        with self.assertRaises(agent.PanelError):
            agent.dispatch({"action": "nginx.reload"}, manage=True)
        self.assertEqual(self.command.call_args.args[0], [agent.NGINX, "-t"])

    def mock_privileged_env(self):
        self.start(patch.object(agent, "management_lock", side_effect=nullcontext))
        self.start(patch.object(agent, "trusted_path"))
        self.start(patch.object(agent.os, "chown", create=True))
        self.start(patch.dict("sys.modules", {"pwd": SimpleNamespace(
            getpwnam=lambda _: SimpleNamespace(pw_uid=1000, pw_gid=1000))}))

    def manage_site(self, action):
        return agent.dispatch({"action": "site." + action, "domain": "demo.example"}, manage=True)

    def test_site_lifecycle(self):
        self.mock_privileged_env()
        result = self.manage_site("create")
        self.assertTrue(result["enabled"])
        self.assertEqual(agent.sites(), [result])
        self.assertTrue((Path(result["root"]) / "index.html").is_file())
        self.assertEqual(self.command.call_args_list[0].args[0], [agent.NGINX, "-t"])
        self.assertEqual(self.command.call_args_list[1].args[0][-2:], ["reload", "nginx.service"])
        with self.assertRaises(agent.PanelError):
            self.manage_site("create")
        self.assertFalse(self.manage_site("disable")["enabled"])
        self.assertTrue(self.manage_site("enable")["enabled"])
        config = agent.config_path("demo.example", True)
        config.write_text("edited locally", encoding="ascii")
        self.assertEqual(agent.sites(), [])
        with self.assertRaises(agent.PanelError):
            self.manage_site("disable")
        self.assertTrue(config.exists())

    def test_failed_validation_and_reload_preserve_state(self):
        self.mock_privileged_env()
        self.command.return_value = completed(stderr="conflicting server name")
        with self.assertRaisesRegex(agent.PanelError, "Previous config restored"):
            self.manage_site("create")
        row = agent.sites()[0]
        self.assertFalse(row["enabled"])
        self.assertTrue((Path(row["root"]) / "index.html").exists())
        self.command.side_effect = [completed(), completed(code=1)]
        with self.assertRaisesRegex(agent.PanelError, "Previous config restored"):
            self.manage_site("enable")
        self.assertEqual(agent.sites(), [row])

    def test_trust_checks_reject_untrusted_paths(self):
        for mode, uid in ((0o040777, 0), (0o040755, 1000), (0o120777, 0)):
            info = SimpleNamespace(st_uid=uid, st_mode=mode)
            with patch.object(Path, "lstat", return_value=info), self.assertRaises(agent.PanelError):
                agent.trusted_path(agent.WEB_DIR)

    def test_optional_helpers(self):
        self.mock_privileged_env()
        self.start(patch.object(agent, "INSTALLED", Path(agent.__file__).resolve()))
        for kind in ("ftp", "mail"):
            data = {"action": kind, "payload": {"op": "unsupported"}}
            with self.assertRaises(agent.PanelError):
                agent.dispatch(data)
            with self.assertRaises(agent.PanelError):
                agent.dispatch(data, manage=True)
            with self.assertRaises(agent.PanelError):
                agent.dispatch(dict(data, script="unknown.py"), manage=True)
        self.command.assert_not_called()


    def runtime(self, op, **values):
        if op != "status":
            values.setdefault("domain", "demo.example")
        return agent.dispatch({"action": "runtime", "payload": dict(values, op=op)}, manage=True)

    def runtime_fixture(self):
        self.mock_privileged_env()
        for key in ("FPM_CONFIG", "RUN_DIR", "SITE_LOGS", "WAF_DIR", "APP_UNITS"):
            directory = agent.WEB_DIR.parent / key
            directory.mkdir()
            self.start(patch.object(agent, key, directory))
        for version in ("8.1", "8.3"):
            (agent.FPM_CONFIG / version / "fpm" / "pool.d").mkdir(parents=True)
        self.start(patch.object(agent, "installed_fpm", return_value=["8.1", "8.3"]))
        self.start(patch.object(agent, "runtime_user", return_value=SimpleNamespace(
            pw_name="ccs" + agent.runtime_token("demo.example"), pw_uid=141, pw_gid=141)))
        self.start(patch.object(agent, "ensure_private_temp"))
        self.start(patch.object(agent, "reload_pool"))
        self.start(patch.object(agent, "wait_for_fpm"))
        self.manage_site("create")
        self.command.reset_mock()
        return agent.config_path("demo.example", True)

    def test_runtime_payload_and_configuration_guards(self):
        config = self.runtime_fixture()
        original = agent.read(config)
        with self.assertRaises(agent.PanelError):
            agent.dispatch({"action": "runtime", "payload": {"op": "status"}})
        for op, data in (("status", {"domain": "missing.example"}),
                         ("prepare", {"user": "ccpanel"}), ("waf", {"enabled": 1}),
                         ("apply", {"mode": "node", "version": "", "socket": "/run/other"}),
                         ("apply", {"mode": "php", "version": "../8.3"}),
                         ("apply", {"mode": "php", "version": "8.2"}),
                         ("apply", {"mode": "go", "version": "8.3"}),
                         ("apply", {"mode": "static", "version": [], "domain": "demo.example"}),
                         ("apply", {"mode": "unsupported", "version": ""}),
                         ("apply", {"mode": "php", "version": "8.3", "domain": "other.test"})):
            with self.assertRaises(agent.PanelError):
                self.runtime(op, **data)
        self.assertEqual(agent.read(config), original)
        config.write_text(original + "# operator edit\n", encoding="ascii")
        with self.assertRaisesRegex(agent.PanelError, "changed outside"):
            self.runtime("apply", mode="php", version="8.3")
        self.assertEqual(agent.sites(), [])
        self.assertEqual(self.runtime("status")["sites"], [])

    def test_php_version_switches_and_revert_to_static(self):
        config = self.runtime_fixture()
        domain = "demo.example"
        static = agent.read(config)
        self.assertIn("access_log ", static)
        self.assertEqual(self.runtime("prepare")["user"], "ccs" + agent.runtime_token(domain))
        old_pool, _ = agent.pool_spec(domain, "php", "8.1")
        new_pool, _ = agent.pool_spec(domain, "php", "8.3")
        self.runtime("apply", mode="php", version="8.1")
        self.assertTrue(old_pool.is_file())
        self.runtime("apply", mode="php", version="8.3")
        self.assertFalse(old_pool.exists())
        self.assertIn("fastcgi_pass unix:" + str(agent.fpm_socket(domain, "php", "8.3")), agent.read(config))
        self.assertIn("try_files $uri =404;", agent.read(config))
        self.assertIn("user = ccs" + agent.runtime_token(domain), agent.read(new_pool))
        self.assertIn("listen.mode = 0660", agent.read(new_pool))
        self.assertIn("security.limit_extensions = .php", agent.read(new_pool))
        status = self.runtime("status")
        self.assertEqual(status["versions"], ["8.1", "8.3"])
        self.assertEqual(status["sites"][0]["version"], "8.3")
        self.assertEqual(status["sites"][0]["mode"], "php")
        self.manage_site("disable")
        self.assertFalse(self.runtime("status")["sites"][0]["enabled"])
        with self.assertRaises(agent.PanelError):
            self.runtime("apply", mode="static", version="")
        self.manage_site("enable")
        self.runtime("apply", mode="static", version="")
        self.assertEqual(agent.read(config), static)
        self.assertFalse(new_pool.exists())

    def test_php_pool_failures_and_nginx_rollback(self):
        config = self.runtime_fixture()
        original = agent.read(config)
        pool, _ = agent.pool_spec("demo.example", "php", "8.3")
        self.fixture(pool, "locally customized")
        with self.assertRaisesRegex(agent.PanelError, "local changes"):
            self.runtime("apply", mode="php", version="8.3")
        self.assertEqual(agent.read(pool), "locally customized")
        pool.unlink()
        with patch.object(agent, "wait_for_fpm", side_effect=agent.PanelError("missing socket")):
            with self.assertRaisesRegex(agent.PanelError, "missing socket"):
                self.runtime("apply", mode="php", version="8.3")
        self.assertFalse(pool.exists())
        self.assertEqual(agent.read(config), original)
        self.command.side_effect = lambda argv, **kw: completed(
            code=int(argv[0] == agent.NGINX and "fastcgi_pass" in agent.read(config)))
        with self.assertRaisesRegex(agent.PanelError, "validation failed"):
            self.runtime("apply", mode="php", version="8.3")
        self.assertFalse(pool.exists())
        self.assertEqual(agent.read(config), original)

    def test_fpm_validation_start_reload_and_socket_permissions(self):
        self.mock_privileged_env()
        with patch.object(agent.os, "access", side_effect=lambda p, mode: str(p).endswith("8.3")):
            self.assertEqual(agent.installed_fpm(), ["8.3"])
            self.command.return_value = completed(code=1)
            with self.assertRaisesRegex(agent.PanelError, "validation failed"):
                agent.reload_pool("8.3", start=True)
            self.command.assert_called_once_with([str(Path("/usr/sbin/php-fpm8.3")), "-t", "-y",
                                                  str(agent.FPM_CONFIG / "8.3/fpm/php-fpm.conf")])
            self.command.side_effect = [completed(), completed(code=1), completed()]
            agent.reload_pool("8.3", start=True)
            self.assertEqual(self.command.call_args.args[0][-2:], ["start", "php8.3-fpm.service"])
            self.command.side_effect = [completed(), completed(), completed()]
            agent.reload_pool("8.3", start=True)
            self.assertEqual(self.command.call_args.args[0][-2:], ["reload", "php8.3-fpm.service"])
        info = SimpleNamespace(st_mode=0o140660, st_uid=1000, st_gid=1000)
        with patch.object(Path, "lstat", return_value=info):
            agent.wait_for_fpm("demo.example", "php", "8.3")
            for mode in (0o140666, 0o120777, 0o100660):
                info.st_mode = mode
                with self.assertRaisesRegex(agent.PanelError, "permissions"):
                    agent.wait_for_fpm("demo.example", "php", "8.3")

    def test_runtime_wordpress_tls_and_waf(self):
        config = self.runtime_fixture()
        domain = "demo.example"
        self.start(patch.object(agent, "tls_requirements"))
        self.start(patch.object(agent, "tls_expiry", return_value=2145916800))
        self.start(patch.object(agent, "tls_names", return_value={domain}))
        with self.assertRaises(agent.PanelError):
            self.runtime("apply", mode="wordpress", version="8.3")
        wp = agent.site_root(domain, "wordpress")
        wp.mkdir()
        with self.assertRaisesRegex(agent.PanelError, "WordPress installation"):
            self.runtime("apply", mode="wordpress", version="8.3")
        self.start(patch.object(agent, "verify_wordpress"))
        self.runtime("apply", mode="wordpress", version="8.3")
        rules = agent.WAF_DIR / "demo.example.rules"
        self.fixture(rules, "modsecurity on;\n")
        self.runtime("waf", enabled=True)
        def respond(argv, **kw):
            if argv[0] == agent.CERTBOT:
                text = agent.read(config)
                self.assertIn("fastcgi_pass", text)
                self.assertIn("location ^~ /.well-known/", text)
                self.assertIn(str(rules), text)
            return completed()
        self.command.side_effect = respond
        agent.issue_tls(domain, "admin@example.test")
        text = agent.read(config)
        for expected in ("listen 443 ssl;", "include " + str(rules), "wp-config", "wp-content",
                         "try_files $uri $uri/ /index.php?$args;", "root " + str(wp)):
            self.assertIn(expected, text)
        self.assertTrue(self.runtime("status")["sites"][0]["waf"])
        self.assertTrue(agent.tls_row(domain, True)["https"])
        self.runtime("apply", mode="static", version="")
        self.assertIn("include " + str(rules), agent.read(config))
        self.runtime("waf", enabled=False)
        self.assertNotIn(str(rules), agent.read(config))
        self.assertIn("listen 443 ssl;", agent.read(config))

    def test_runtime_proxy_socket_and_legacy_static_config(self):
        config = self.runtime_fixture()
        domain = "demo.example"
        config.write_text(agent.vhost(domain), encoding="ascii")
        self.assertFalse(self.runtime("status")["sites"][0]["logs"])
        with self.assertRaisesRegex(agent.PanelError, "application release"):
            self.runtime("apply", mode="node", version="")
        with patch.object(agent, "check_app_socket") as verify, patch.object(agent, "proxy_unit", return_value="test.service"):
            for mode in agent.PROXY_MODES:
                self.runtime("apply", mode=mode, version="")
                self.assertEqual(agent.sites()[0]["mode"], mode)
                self.assertIn("proxy_pass http://unix:" + str(agent.app_socket(domain)), agent.read(config))
                self.assertNotIn("fastcgi_pass", agent.read(config))
            self.assertEqual(verify.call_count, len(agent.PROXY_MODES))

    def test_proxy_unit_lifecycle_guards_and_recovery(self):
        config = self.runtime_fixture()
        domain = "demo.example"
        token = agent.runtime_token(domain)
        unit = agent.APP_UNITS / f"ccp-app-{token}.service"
        self.start(patch.object(agent, "INSTALLED", Path(agent.__file__).resolve()))
        helper = agent.INSTALLED.parent / agent.OPTIONAL_MODULES["apps"]
        canonical = agent.runpy.run_path(str(helper))["unit_content"](domain, token, "node")
        self.fixture(unit, canonical)
        operations = []
        flags = {"custom": False, "fail_reload": False, "fail_stop": False}
        def respond(argv, **kw):
            if argv[0] == agent.SYSTEMCTL:
                if argv[1] == "show":
                    dropins = "/local.conf" if flags["custom"] else ""
                    return completed(f"FragmentPath={unit}\nDropInPaths={dropins}\nNeedDaemonReload=no\n")
                if argv[1] in ("is-active", "is-enabled"):
                    return completed(code=1)
                if argv[-1] == unit.name:
                    operations.append(argv[2:-1])
                    if flags["fail_stop"] and argv[2] == "disable":
                        return completed(code=1)
                if flags["fail_reload"] and argv[-1] == "nginx.service" and "proxy_pass" in agent.read(config):
                    return completed(code=1)
            return completed()
        self.command.side_effect = respond
        self.start(patch.object(agent, "check_app_socket"))
        with self.assertRaisesRegex(agent.PanelError, "do not match"):
            self.runtime("apply", mode="python", version="")
        self.fixture(unit, canonical + "# edited locally\n")
        with self.assertRaisesRegex(agent.PanelError, "do not match"):
            self.runtime("apply", mode="node", version="")
        self.fixture(unit, canonical)
        flags["custom"] = True
        with self.assertRaisesRegex(agent.PanelError, "overrides"):
            self.runtime("apply", mode="node", version="")
        self.assertEqual(operations, [])
        flags.update(custom=False, fail_reload=True)
        with self.assertRaises(agent.PanelError):
            self.runtime("apply", mode="node", version="")
        self.assertEqual(operations, [["enable", "--now"], ["disable", "--now"]])
        self.assertNotIn("proxy_pass", agent.read(config))
        operations.clear()
        flags["fail_reload"] = False
        self.runtime("apply", mode="node", version="")
        self.manage_site("disable")
        self.manage_site("enable")
        self.runtime("apply", mode="static", version="")
        self.assertEqual(operations, [["enable", "--now"], ["disable", "--now"]] * 2)
        self.runtime("apply", mode="node", version="")
        flags["fail_stop"] = True
        result = self.manage_site("disable")
        self.assertIn("warning", result)
        self.assertFalse(result["enabled"])

    def test_runtime_account_identity(self):
        self.mock_privileged_env()
        domain = "demo.example"
        account = SimpleNamespace(pw_name="ccs" + agent.runtime_token(domain), pw_uid=131, pw_gid=132,
                                  pw_dir=str(agent.WEB_DIR / domain), pw_shell="/usr/sbin/nologin")
        pwd = SimpleNamespace(getpwnam=lambda _: account, getpwuid=lambda _: account)
        grp = SimpleNamespace(getgrgid=lambda _: SimpleNamespace(gr_name=account.pw_name))
        self.start(patch.dict("sys.modules", {"pwd": pwd, "grp": grp}))
        self.start(patch.object(agent.os, "getgrouplist", return_value=[132], create=True))
        self.assertEqual(agent.runtime_user(domain), account)
        account.pw_shell = "/bin/bash"
        with self.assertRaises(agent.PanelError):
            agent.runtime_user(domain)
        self.command.assert_not_called()

    def prepare_ssl(self):
        self.mock_privileged_env()
        self.start(patch.object(agent, "tls_requirements"))
        self.start(patch.object(agent, "ACME_CONFIG", agent.WEB_DIR.parent / "config"))
        self.manage_site("create")
        self.command.reset_mock()
        return ({"action": "ssl", "payload": {"op": "issue", "domain": "demo.example",
                "email": "admin@example.test"}}, agent.config_path("demo.example", True))

    def test_certificate_workflow(self):
        request, path = self.prepare_ssl()
        chain = agent.ACME_CONFIG / "live" / "demo.example" / "fullchain.pem"
        def respond(argv, **kw):
            if argv[0] == agent.CERTBOT:
                self.assertIn("--keep-until-expiring", argv)
                self.assertEqual(argv[argv.index("-w")+1], str(agent.ACME_ROOT))
                self.assertIn("location ^~ /.well-known/acme-challenge/", agent.read(path))
                self.fixture(chain, "fixture")
            elif argv[0] == "/usr/bin/openssl":
                if "-ext" in argv:
                    return completed("X509v3 Subject Alternative Name:\n    DNS:demo.example\n")
                return completed("notAfter=Jan  1 00:00:00 2038 GMT\n")
            elif "is-failed" in argv:
                return completed(code=1)
            return completed()
        self.command.side_effect = respond
        first = agent.dispatch(request, manage=True)
        self.assertTrue(first["https"] and first["expires"] > 0)
        self.assertIn("listen 443 ssl;", agent.read(path))
        self.assertEqual(first, agent.dispatch(request, manage=True))
        status = agent.dispatch({"action": "ssl", "payload": {"op": "status"}}, manage=True)
        self.assertEqual(status, {"ready": True, "timer": True, "autoTimer": True,
                                  "renewalFailed": False, "sites": [first]})
        self.manage_site("disable")
        self.assertFalse(path.exists())
        with self.assertRaises(agent.PanelError):
            agent.dispatch(request, manage=True)
        self.manage_site("enable")
        self.assertIn("listen 443 ssl;", agent.read(path))

    def test_ssl_rollback(self):
        request, path = self.prepare_ssl()
        original = agent.read(path)
        self.command.side_effect = lambda argv, **kw: completed(code=int(argv[0]==agent.CERTBOT))
        with self.assertRaisesRegex(agent.PanelError, "Certificate unavailable"):
            agent.dispatch(request, manage=True)
        self.assertEqual(agent.read(path), original)
        self.start(patch.object(agent, "tls_expiry", return_value=2145916800))
        self.start(patch.object(agent, "tls_names", return_value={"demo.example"}))
        self.command.side_effect = lambda argv, **kw: completed(code=int(
            argv[0]==agent.NGINX and "443 ssl" in agent.read(path)))
        with self.assertRaisesRegex(agent.PanelError, "validation failed"):
            agent.dispatch(request, manage=True)
        self.assertEqual(agent.read(path), original)
        self.assertEqual(len(list(agent.NGINX_DIR.iterdir())), 1)

    def test_ssl_rejects_unmanaged_domains(self):
        request, path = self.prepare_ssl()
        for values in ({"email": "x@example.test\n"}, {"domain": "other.example"},
                       {"path": "unused"}, {"domain": "*.example"}, {"op": "run"}):
            with self.assertRaises(agent.PanelError):
                agent.dispatch({"action": "ssl", "payload": dict(request["payload"], **values)}, manage=True)
        path.write_text("# externally managed", encoding="ascii")
        with self.assertRaises(agent.PanelError):
            agent.dispatch(request, manage=True)
        self.command.assert_not_called()

    def auto_fixture(self):
        self.mock_privileged_env()
        self.start(patch.object(agent, "tls_requirements"))
        self.start(patch.object(agent, "SSL_PUBLIC_IPS", agent.WEB_DIR.parent / "ssl-public-ips"))
        self.start(patch.object(agent, "ACME_CONFIG", agent.WEB_DIR.parent / "certs"))
        self.address = "93.184.216.34"
        self.ipv6 = "2606:2800:220:1:248:1893:25c8:1946"
        self.records = {("demo.example", "A"): [self.address],
                        ("www.demo.example", "AAAA"): [self.ipv6]}
        self.interfaces = [self.address, self.ipv6]
        self.failed = False
        self.renewal_failed = False
        self.active = ""
        self.issued = []
        self.stages = []
        self.path = agent.config_path("demo.example", True)

        def respond(argv, **kw):
            if argv[0] == agent.IP:
                return completed(json.dumps([{"flags": ["UP"], "addr_info": [
                    {"local": addr} for addr in self.interfaces]}]))
            if argv[0] == agent.DIG:
                hostname, kind = argv[argv.index("-q")+1], argv[argv.index("-t")+1]
                self.assertTrue(hostname.endswith("."))
                rows = self.records.get((hostname[:-1], kind), [])
                if rows is None:
                    return completed(";; ->>HEADER<<- opcode: QUERY, status: SERVFAIL, id: 10\n")
                return completed(";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 2\n" +
                                 "".join(f"{hostname}\t30 IN {kind} {ip}\n" for ip in rows))
            if argv[0] == agent.NGINX and "-T" in argv:
                return completed(self.active)
            if argv[0] == agent.SYSTEMCTL and "is-failed" in argv:
                return completed(code=0 if self.renewal_failed else 1)
            if argv[0] == agent.CERTBOT:
                names = [argv[i+1] for i, item in enumerate(argv) if item == "-d"]
                self.issued.append(names)
                path = agent.config_path(names[0], True)
                self.assertIsNotNone(agent.recognize_config(path, names[0]))
                self.stages.append(agent.read(path))
                if self.failed:
                    return completed(code=1)
                self.fixture(agent.ACME_CONFIG / "live" / names[0] / "fullchain.pem",
                             ", ".join("DNS:" + name for name in names))
            if argv[0] == "/usr/bin/openssl":
                if "-ext" in argv:
                    return completed("X509v3 Subject Alternative Name:\n    " +
                                     agent.read(Path(argv[argv.index("-in")+1])) + "\n")
                return completed("notAfter=Jan  1 00:00:00 2038 GMT\n")
            return completed()
        self.command.side_effect = respond

    def auto(self, **values):
        payload = dict(op="auto", domain="demo.example", email="owner@example.org",
                       create=True, www=True, force=True)
        payload.update(values)
        return agent.dispatch({"action": "ssl", "payload": payload}, manage=True)

    def test_autossl_create_dual_stack_and_redirect(self):
        self.auto_fixture()
        result = self.auto()
        self.assertTrue(result["www"] and result["https"] and result["force"])
        self.assertEqual(self.issued, [["demo.example", "www.demo.example"]])
        self.assertIn("server_name www.demo.example;", self.stages[0])
        self.assertIn("location / { return 404; }", self.stages[0])
        text = agent.read(self.path)
        for directive in ("listen [::]:80;", "listen [::]:443 ssl;",
                          "location / { return 301 https://demo.example$request_uri; }",
                          "server_name demo.example www.demo.example;"):
            self.assertIn(directive, text)
        self.assertEqual(text.count("location ^~ /.well-known/acme-challenge/"), 2)
        self.assertEqual(result, self.auto())
        self.assertEqual(len(self.issued), 1)
        self.assertTrue(self.runtime("status")["sites"][0]["force"])
        self.runtime("waf", enabled=True)
        self.assertIn("return 301", agent.read(self.path))
        self.assertIn("demo.example.rules", agent.read(self.path))
        self.assertTrue(self.auto(force=False, www=False, create=False)["www"])
        self.assertNotIn("return 301", agent.read(self.path))
        self.assertEqual(len(self.issued), 1)
        agent.issue_tls("demo.example", "owner@example.org")
        self.assertEqual(self.issued[-1], ["demo.example", "www.demo.example"])
        self.renewal_failed = True
        status = agent.manage_tls({"op": "status"})
        self.assertTrue(status["autoTimer"] and status["renewalFailed"])
        self.assertTrue(status["sites"][0]["www"])
        self.assertFalse(status["sites"][0]["force"])

    def test_autossl_dns_preflight_and_nat(self):
        self.auto_fixture()
        for bad in (None, ["127.0.0.1"], ["192.168.1.2"], ["93.184.216.35", self.address]):
            self.records[("demo.example", "A")] = bad
            with self.assertRaisesRegex(agent.PanelError, "DNS"):
                self.auto()
        self.records[("demo.example", "A")] = [self.address]
        self.records[("demo.example", "AAAA")] = ["2606:4700:4700::1111"]
        with self.assertRaisesRegex(agent.PanelError, "DNS"):
            self.auto()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.issued, [])
        self.records.pop(("demo.example", "AAAA"))
        self.interfaces = ["10.0.1.1"]
        with self.assertRaisesRegex(agent.PanelError, "No public"):
            self.auto()
        self.fixture(agent.SSL_PUBLIC_IPS, "bad ip\n")
        with self.assertRaisesRegex(agent.PanelError, "one public"):
            self.auto()
        self.fixture(agent.SSL_PUBLIC_IPS, "# NAT ingress\n" + self.address + " # primary\n")
        self.assertTrue(self.auto(www=False)["https"])
        self.assertNotIn("[::]", agent.read(self.path))
        agent.trusted_path.assert_any_call(agent.SSL_PUBLIC_IPS, file=True)

    def test_autossl_www_retry_and_expansion_rollback(self):
        self.auto_fixture()
        self.records.pop(("www.demo.example", "AAAA"))
        partial = self.auto()
        self.assertTrue(partial["https"] and partial["force"])
        self.assertFalse(partial["www"])
        self.assertIn("pending", partial["warning"])
        self.assertEqual(self.auto(), partial)
        self.assertEqual(self.issued, [["demo.example"]])
        original = agent.read(self.path)
        self.records[("www.demo.example", "A")] = [self.address]
        self.failed = True
        with self.assertRaisesRegex(agent.PanelError, "Certificate unavailable"):
            self.auto()
        self.assertIn("listen 443 ssl;", self.stages[-1])
        self.assertIn("return 301", self.stages[-1])
        self.assertIn("server_name www.demo.example;", self.stages[-1])
        self.assertNotIn("server_name demo.example www.demo.example;", self.stages[-1])
        self.assertEqual(agent.read(self.path), original)
        self.failed = False
        self.assertTrue(self.auto()["www"])
        self.assertIn("--expand", [c.args[0] for c in self.command.call_args_list
                                    if c.args[0][0] == agent.CERTBOT][-1])

    def test_autossl_rejects_foreign_sites_and_invalid_options(self):
        self.auto_fixture()
        for data in ({"force": 1}, {"create": None}, {"www": "yes"}, {"path": "/tmp/test"},
                     {"email": "bad\n@example.org"}, {"domain": "*.example.org"}, {"create": False}):
            with self.assertRaises(agent.PanelError):
                self.auto(**data)
        self.command.assert_not_called()
        self.active = "server { listen 80; server_name DEMO.EXAMPLE foo.example; }"
        with self.assertRaisesRegex(agent.PanelError, "Another Nginx site"):
            self.auto()
        self.assertFalse(self.path.exists())
        self.active = "server { server_name www.demo.example; }"
        result = self.auto()
        self.assertIn("another Nginx site", result["warning"])
        self.assertEqual(self.issued, [["demo.example"]])
        self.active = ""
        self.fixture(agent.config_path("www.demo.example", False), "disabled")
        self.assertFalse(self.auto()["www"])
        self.manage_site("disable")
        with self.assertRaisesRegex(agent.PanelError, "disabled"):
            self.auto()
        self.assertFalse(self.path.exists())
        self.manage_site("enable")
        self.fixture(self.path, "# external configuration")
        with self.assertRaisesRegex(agent.PanelError, "changed outside"):
            self.auto()
        self.assertEqual(agent.read(self.path), "# external configuration")

    def test_autossl_no_nested_www_or_foreign_lineage(self):
        self.auto_fixture()
        self.assertFalse(self.auto(domain="www.demo.example")["www"])
        self.assertEqual(self.issued, [["www.demo.example"]])
        self.fixture(agent.ACME_CONFIG / "live/demo.example/fullchain.pem",
                     "DNS:demo.example, DNS:other.example")
        with self.assertRaisesRegex(agent.PanelError, "Unexpected names"):
            self.auto()
        self.assertFalse(self.path.exists())
        self.assertEqual(len(self.issued), 1)

    def test_autossl_disabled_parent_retains_www(self):
        self.auto_fixture()
        self.assertTrue(self.auto()["www"])
        self.manage_site("disable")
        with self.assertRaisesRegex(agent.PanelError, "parent site"):
            self.auto(domain="www.demo.example")
        self.assertFalse(agent.config_path("www.demo.example", True).exists())
        self.assertEqual(len(self.issued), 1)
