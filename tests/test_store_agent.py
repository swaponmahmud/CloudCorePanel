"""App Store offline tests. No service, system package or repository access."""
from contextlib import nullcontext
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
import ccp_store as store
sys.path.pop(0)


def version(number, release="noble"):
    origin = NS(trusted=True, origin="Ubuntu", label="Ubuntu", archive=release, component="universe")
    return NS(version=number, origins=[origin], downloadable=True, sha256="a" * 64, record={}, architecture="amd64")


class Package:
    def __init__(self, name, old=None, new="2", release="noble"):
        self.name = name
        self.fullname = name + ":amd64"
        self.installed = version(old, release) if old is not None else None
        self.candidate = version(new, release)
        self._pkg = NS(selected_state=1)
        self.marked_delete = self.essential = self.marked_downgrade = self.marked_reinstall = False
        self.marked = False
        self.args = {}

    @property
    def is_installed(self):
        return self.installed is not None

    def mark_install(self, **args):
        self.args = args
        self.marked = True

    def mark_delete(self, **args):
        self.args = args
        self.marked = self.marked_delete = True


class Cache(dict):
    required_download = 12345
    required_space = 333
    dpkg_journal_dirty = False
    broken_count = 0
    req_reinstall_pkgs = set()

    def __init__(self, *packages):
        super().__init__((p.name, p) for p in packages)
        self.more = []
        self.commits = 0
        self.verify_changes = True
        self.update = Mock(return_value=True)
        self.close = Mock()

    def get_changes(self):
        marked = [p for p in self.values() if p.marked]
        return marked + self.more if marked else []

    def commit(self, *, allow_unauthenticated):
        if allow_unauthenticated:
            raise AssertionError("Unsigned packages enabled")
        self.commits += 1
        if self.verify_changes:
            for p in self.get_changes():
                p.installed = None if p.marked_delete else p.candidate
        return True

    def open(self, progress):
        for p in self.values():
            p.marked = p.marked_delete = False


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.apt_pkg = NS(SELSTATE_HOLD=2, config=Mock(), init=Mock(), SystemLock=Mock(side_effect=nullcontext),
                          version_compare=lambda a, b: int(a)-int(b))
        self.cache = Cache(Package("htop"))
        self.modules = {"apt": NS(Cache=lambda: self.cache), "apt_pkg": self.apt_pkg}
        self.start(patch.dict(sys.modules, self.modules))
        self.start(patch.object(store, "private_io", side_effect=nullcontext))
        self.host = self.start(patch.object(store, "host", return_value="noble"))
        self.ports = self.start(patch.object(store, "listener_ports", return_value=set()))
        self.known = {}
        self.start(patch.object(store, "receipts", side_effect=lambda: self.known.copy()))
        self.save = self.start(patch.object(store, "save_receipts", side_effect=self.save_state))
        self.real_receipt = store.receipt
        self.stamp = self.start(patch.object(store, "receipt", side_effect=lambda *args: store.digest(args)))
        self.start(patch.object(store.os.path, "lexists", return_value=False))
        self.start(patch.object(store.os.path, "islink", return_value=False))

    def start(self, replacement):
        self.addCleanup(replacement.stop)
        return replacement.start()

    def save_state(self, data):
        self.known = data.copy()

    def plan(self, verb="install", app="linux-tools"):
        try:
            return store.manage({"op": "plan", "id": app, "verb": verb})
        finally:
            self.cache.open(None)

    def execute(self, plan, verb="install", app="linux-tools"):
        return store.manage({"op": "execute", "id": app, "verb": verb,
                             "fingerprint": plan["fingerprint"]})

    def test_strict_protocol(self):
        plan = {"op": "plan", "id": "linux-tools", "verb": "install"}
        for invalid in (None, [], {}, {"op": "refresh", "args": []}, {"op": "upgrade"},
                        dict(plan, id=["nginx"]), dict(plan, id="nginx;id"), dict(plan, op="execute"),
                        dict(plan, id="sudo"), dict(plan, verb="purge"), dict(plan, command="any"),
                        dict(plan, op="execute", fingerprint="a"*63), dict(plan, id="--install")):
            self.assertRaises(store.ProvisionError, store.manage, invalid)
        self.host.assert_not_called()

    def test_release_mapping_and_inventory(self):
        for release, series, unavailable, pg in (("noble", "php-83", "php-81", "postgresql-16"),
                                                 ("jammy", "php-81", "php-83", "postgresql-14")):
            self.host.return_value = release
            self.cache = Cache(Package(store.PACKAGES[series], release=release), Package("htop", "1", release=release))
            result = store.manage({"op": "status"})
            rows = {entry["id"]: entry for entry in result["items"]}
            self.assertEqual(len(rows), 33)
            self.assertEqual(rows["postgresql"]["package"], pg)
            self.assertFalse(rows[series]["blocked"])
            self.assertTrue(rows[unavailable]["blocked"])
            self.assertTrue(rows["linux-tools"]["upgradable"])
            self.assertTrue(rows["linux-tools"]["removeBlocked"])
            self.assertTrue(result["ready"])
            self.assertFalse(self.cache.commits)

    def test_public_tools_lifecycle_for_both_releases(self):
        for release, venv in (("jammy", "python3.10-venv"), ("noble", "python3.12-venv")):
            self.host.return_value = release
            for key, package in (("migration", "rsync"), ("log-cleanup", "logrotate"), ("python-manager", venv)):
                with self.subTest(release=release, key=key):
                    target = Package(package, release=release)
                    self.cache = Cache(target)
                    for verb in ("install", "update", "remove"):
                        if verb == "update":
                            target.candidate = version("3", release)
                        plan = self.plan(verb, key)
                        self.assertEqual([c["package"] for c in plan["changes"]], [package])
                        self.assertGreater(len(plan["warnings"]), 1)
                        self.execute(plan, verb, key)
                    self.assertFalse(target.is_installed)
                    self.assertEqual(self.cache.commits, 3)
                    self.assertFalse(self.known)

    def test_release_specific_modsecurity(self):
        for release in ("jammy", "noble"):
            self.host.return_value = release
            names = store.targets(release)
            self.cache = Cache(Package(names["nginx"], "1", release=release),
                               Package(names["nginx-firewall"], release=release))
            if release == "jammy":
                self.assertRaises(store.ProvisionError, self.plan, "install", "nginx-firewall")
            else:
                self.assertTrue(self.plan("install", "nginx-firewall")["changes"])

    def test_no_unverified_or_undownloadable_candidates(self):
        for key, value in (("downloadable", False), ("sha256", ""), ("sha256", "invalid")):
            self.cache = Cache(Package("htop"))
            setattr(self.cache["htop"].candidate, key, value)
            rows = {r["id"]: r for r in store.manage({"op": "status"})["items"]}
            self.assertIsNone(rows["linux-tools"]["candidate"])
            self.assertTrue(rows["linux-tools"]["blocked"])
            self.assertRaises(store.ProvisionError, self.plan)
        self.cache = Cache(Package("htop"))
        self.cache.more = [Package("libfixture")]
        self.cache.more[0].candidate.downloadable = False
        self.assertRaises(store.ProvisionError, self.plan)

    def test_existing_rsync_daemon_and_system_python_are_protected(self):
        self.cache = Cache(Package("rsync"))
        with patch.object(store.os.path, "lexists", side_effect=lambda name: name == "/etc/rsyncd.conf"):
            self.assertRaises(store.ProvisionError, self.plan, "install", "migration")
        self.cache = Cache(Package("python3.12-venv"))
        for dep in ("python3", "python3.12", "python3.10-minimal", "libpython3.12t64", "libpython3.12-stdlib"):
            self.cache.more = [Package(dep, "1")]
            self.assertRaises(store.ProvisionError, self.plan, "install", "python-manager")
        self.cache.more = [Package("python3-pip-whl")]
        self.assertEqual(len(self.plan("install", "python-manager")["changes"]), 2)
        self.assertEqual(self.cache.commits, 0)

    def test_dirty_or_broken_host(self):
        for key in ("dpkg_journal_dirty", "broken_count", "req_reinstall_pkgs"):
            self.cache = Cache(Package("htop"))
            setattr(self.cache, key, 1)
            self.assertFalse(store.manage({"op": "status"})["ready"])
            self.assertRaises(store.ProvisionError, self.plan)

    def test_install_update_remove_and_receipts(self):
        install = self.plan()
        self.assertEqual(install["changes"], [{"package": "htop", "from": None, "to": "2"}])
        self.assertEqual(install["downloadBytes"], 12345)
        self.assertFalse(self.cache.commits)
        self.execute(install)
        self.assertIn("linux-tools", self.known)
        self.assertRaises(store.ProvisionError, self.plan)
        self.assertRaises(store.ProvisionError, self.plan, "update")
        self.cache["htop"].candidate = version("3")
        update = self.plan("update")
        self.assertEqual(update["changes"][0]["from"], "2")
        self.execute(update, "update")
        self.assertEqual(self.cache["htop"].installed.version, "3")
        remove = self.plan("remove")
        self.assertIsNone(remove["changes"][0]["to"])
        self.execute(remove, "remove")
        self.assertEqual(self.cache["htop"].args, {"auto_fix": False, "purge": False})
        self.assertFalse(self.cache["htop"].is_installed)
        self.assertFalse(self.known)
        self.assertEqual(self.cache.commits, 3)
        self.assertEqual(self.save.call_count, 3)

    def test_preexisting_install_does_not_become_removable_on_update(self):
        self.cache = Cache(Package("htop", "1"))
        self.assertRaises(store.ProvisionError, self.plan, "remove")
        self.execute(self.plan("update"), "update")
        self.assertRaises(store.ProvisionError, self.plan, "remove")
        self.save.assert_not_called()

    def test_reinstall_invalidates_receipt(self):
        self.execute(self.plan())
        self.stamp.side_effect = lambda *args: "b"*64
        self.assertRaises(store.ProvisionError, self.plan, "remove")

    def test_multiarch_receipts_bind_to_the_installed_architecture(self):
        candidate = self.cache["htop"].candidate
        candidate.record["Multi-Arch"] = "same"
        self.execute(self.plan())
        self.stamp.assert_called_once_with("noble", "htop:amd64", "2")
        self.plan("remove")
        self.stamp.assert_called_with("noble", "htop:amd64", "2")
        candidate.architecture = "arm64"
        self.assertRaises(store.ProvisionError, self.plan, "remove")
        self.stamp.assert_called_with("noble", "htop:arm64", "2")

    def test_dpkg_file_list_name(self):
        installed = version("1")
        for value in ("foreign", "allowed", "no"):
            installed.record["Multi-Arch"] = value
            self.assertEqual(store.dpkg_name("htop", installed), "htop")
        installed.record["Multi-Arch"] = "same"
        with (patch.object(store, "trusted") as check,
              patch.object(Path, "is_file", return_value=True),
              patch.object(Path, "stat", return_value=NS(st_ino=7, st_mtime_ns=10))):
            self.real_receipt("noble", store.dpkg_name("libfixture", installed), "1")
            check.assert_called_once_with(Path("/var/lib/dpkg/info/libfixture:amd64.list"), file=True)
        installed.architecture = "amd64/../other"
        self.assertRaises(store.ProvisionError, store.dpkg_name, "libfixture", installed)

    def test_changed_target_dependency_or_archive_blocks_execution(self):
        for difference in ("target", "dependency", "digest"):
            self.cache = Cache(Package("htop"))
            plan = self.plan()
            if difference == "target":
                self.cache["htop"].candidate = version("3")
            if difference == "dependency":
                self.cache.more = [Package("libfixture")]
            if difference == "digest":
                self.cache["htop"].candidate.sha256 = "b"*64
            self.assertRaises(store.ProvisionError, self.execute, plan)
            self.assertFalse(self.cache.commits)

    def test_only_trusted_ubuntu_candidates(self):
        for key, value in (("origin", "LP-PPA"), ("trusted", False), ("archive", "focal-security"),
                           ("component", "multiverse"), ("label", "External")):
            self.cache = Cache(Package("htop"))
            setattr(self.cache["htop"].candidate.origins[0], key, value)
            self.assertRaises(store.ProvisionError, self.plan)
            self.assertFalse(self.cache.commits)
        self.cache = Cache(Package("htop"))
        self.cache.more = [Package("libfixture")]
        self.cache.more[0].candidate.origins[0].trusted = False
        self.assertRaises(store.ProvisionError, self.plan)

    def test_prior_install_origins(self):
        self.cache = Cache(Package("htop", "1"))
        old = self.cache["htop"].installed
        old.origins[0].origin = "LP-PPA"
        self.assertRaises(store.ProvisionError, self.plan, "update")
        old.origins = [NS(archive="now")]
        self.assertEqual(self.plan("update")["changes"][0]["from"], "1")
        self.cache.more = [Package("libfixture", "1")]
        self.cache.more[0].installed.origins[0].origin = "LP-PPA"
        self.assertRaises(store.ProvisionError, self.plan, "update")
        self.assertFalse(self.cache.commits)

    def test_conflicting_services(self):
        self.cache = Cache(Package("nginx"), Package("apache2", "1"))
        self.assertRaises(store.ProvisionError, self.plan, "install", "nginx")
        self.cache = Cache(Package("nginx"))
        self.ports.return_value = {80}
        self.assertRaises(store.ProvisionError, self.plan, "install", "nginx")
        self.ports.return_value = set()
        self.cache = Cache(Package("pure-ftpd"))
        self.assertRaises(store.ProvisionError, self.plan, "install", "pure-ftpd")
        self.cache = Cache(Package("mariadb-server"))
        with patch.object(store.os.path, "lexists", return_value=True):
            self.assertRaises(store.ProvisionError, self.plan, "install", "mariadb")

    def test_rejects_unsafe_solver_side_effects(self):
        for dep in ("sudo", "openssh-server", "linux-image-generic", "libc6", "apache2"):
            self.cache.more = [Package(dep)]
            self.assertRaises(store.ProvisionError, self.plan)
        for attr in ("marked_delete", "essential", "marked_reinstall", "marked_downgrade"):
            self.cache.more = [Package("other")]
            setattr(self.cache.more[0], attr, True)
            self.assertRaises(store.ProvisionError, self.plan)
        self.cache.more = [Package("other")]
        self.cache.more[0]._pkg.selected_state = 2
        self.assertRaises(store.ProvisionError, self.plan)
        self.assertFalse(self.cache.commits)

    def test_remove_never_uninstalls_or_changes_other_packages(self):
        self.execute(self.plan())
        self.cache.more = [Package("other", "1")]
        self.assertRaises(store.ProvisionError, self.plan, "remove")
        self.cache.more[0].marked_delete = True
        self.assertRaises(store.ProvisionError, self.plan, "remove")
        self.assertEqual(self.cache.commits, 1)

    def test_refresh_uses_metadata_only(self):
        store.manage({"op": "refresh"})
        self.cache.update.assert_called_once_with(raise_on_error=True)
        self.assertFalse(self.cache.commits)
        self.cache.update.return_value = False
        self.assertRaises(store.ProvisionError, store.manage, {"op": "refresh"})

    def test_no_receipt_if_postcheck_fails(self):
        self.cache.verify_changes = False
        self.assertRaises(store.ProvisionError, self.execute, self.plan())
        self.save.assert_not_called()

    def test_lock_or_commit_failure_never_grants_ownership(self):
        plan = self.plan()
        self.apt_pkg.SystemLock.side_effect = OSError("lock unavailable")
        self.assertRaises(store.ProvisionError, self.execute, plan)
        self.assertFalse(self.cache.commits)
        self.apt_pkg.SystemLock.side_effect = nullcontext
        self.cache.commit = Mock(return_value=False)
        self.assertRaises(store.ProvisionError, self.execute, plan)
        self.cache.commit.assert_called_once_with(allow_unauthenticated=False)
        self.save.assert_not_called()

    def test_unsupported_host_blocks_all_actions(self):
        self.host.side_effect = store.ProvisionError("Server not supported.")
        status = store.manage({"op": "status"})
        self.assertFalse(status["ready"])
        self.assertEqual(len(status["items"]), 33)
        self.assertTrue(all(row["blocked"] for row in status["items"]))
        self.assertRaises(store.ProvisionError, self.plan)
        self.assertRaises(store.ProvisionError, store.manage, {"op": "refresh"})
        self.apt_pkg.init.assert_not_called()

    def test_apt_errors_cannot_expose_repository_credentials(self):
        self.cache.update.side_effect = OSError("sensitive-url")
        with self.assertRaises(store.ProvisionError) as raised:
            store.manage({"op": "refresh"})
        self.assertNotIn("sensitive-url", str(raised.exception))


class HostTest(unittest.TestCase):
    def test_reject_wrong_marker_release_and_competing_panel(self):
        marker = Mock()
        marker.is_file.return_value = True
        marker.stat.return_value.st_size = 8
        marker.read_bytes.return_value = b"enabled\n"
        system = {"ID": "ubuntu", "VERSION_ID": "22.04"}
        with (patch.object(store, "INSTALLED", Path(store.__file__).absolute()),
              patch.object(store, "sys", NS(platform="linux", flags=NS(isolated=True))),
              patch.object(store.os, "geteuid", return_value=0, create=True),
              patch.object(store.platform, "freedesktop_os_release", return_value=system, create=True),
              patch.object(store, "MARKER", marker), patch.object(store, "trusted") as checked,
              patch.object(store.os.path, "lexists", return_value=False) as exists):
            self.assertEqual(store.host(), "jammy")
            checked.assert_any_call(marker, file=True, mode=0o644)
            marker.read_bytes.return_value = b"disabled"
            self.assertRaises(store.ProvisionError, store.host)
            marker.read_bytes.return_value = b"enabled"
            system["VERSION_ID"] = "20.04"
            self.assertRaises(store.ProvisionError, store.host)
            system["VERSION_ID"] = "24.04"
            exists.side_effect = lambda path: path == "/www/server/panel"
            self.assertRaises(store.ProvisionError, store.host)

    def test_root_storage_must_be_private(self):
        directory = Mock(parents=[])
        directory.lstat.return_value = NS(st_mode=0o040700, st_uid=0)
        store.trusted(directory, mode=0o700)
        for mode, uid in ((0o040770, 0), (0o040700, 1000), (0o120700, 0)):
            directory.lstat.return_value = NS(st_mode=mode, st_uid=uid)
            self.assertRaises(store.ProvisionError, store.trusted, directory, mode=0o700)


if __name__ == "__main__":
    unittest.main()
