"""Exercise the portable store using inert ZIP fixtures and an offline HTTP opener."""
import hashlib
import importlib.util
import io
import json
import shutil
import stat
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("store_windows", ROOT / "agent/store_windows.py")
store = importlib.util.module_from_spec(spec)
spec.loader.exec_module(store)

PHP = "https://downloads.php.net/~windows/releases/"
NODE = "https://nodejs.org/dist/"
RCLONE = "https://downloads.rclone.org/"
PYTHON = "https://www.python.org/ftp/python/"
WINDOWS = "https://www.python.org/downloads/windows/"
VERSIONS = {"php-83": "8.3.10", "nodejs": "22.10.0", "google-drive": "1.69.0", "python-manager": "3.15.3"}


def archive(*members):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as out:
        for path, content in members:
            out.writestr(path, content)
    return buffer.getvalue()


class PortableStore(unittest.TestCase):
    def setUp(self):
        self.parent = Path(tempfile.gettempdir()).resolve()
        self.base = self.parent / ("ccp-portable-test-" + uuid.uuid4().hex)
        self.base.mkdir(mode=0o755)
        self.addCleanup(self.cleanup)
        self.responses = {}
        self.requests = []
        for mock in (patch.object(store.platform, "machine", return_value="AMD64"),
                     patch.object(store.urllib.request, "build_opener", return_value=self),
                     patch("socket.create_connection", side_effect=AssertionError("Network disabled")),
                     patch("subprocess.Popen", side_effect=AssertionError("Process execution disabled"))):
            mock.start()
            self.addCleanup(mock.stop)
        self.php()
        self.node()
        self.python()
        name = "rclone-v1.69.0-windows-amd64"
        payload = archive((name + "/rclone.exe", b"rclone fixture"))
        self.responses[RCLONE + "version.txt"] = b"rclone v1.69.0\n"
        self.responses[RCLONE + "v1.69.0/SHA256SUMS"] = (
            hashlib.sha256(payload).hexdigest() + " *" + name + ".zip\n").encode()
        self.responses[RCLONE + "v1.69.0/" + name + ".zip"] = payload

    def cleanup(self):
        self.assertEqual(self.base.resolve(), self.base)
        self.assertEqual(self.base.parent, self.parent)
        self.assertRegex(self.base.name, r"^ccp-portable-test-[a-f0-9]{32}$")
        shutil.rmtree(self.base)

    def open(self, request, timeout):
        url = request.full_url
        self.assertIn(url, self.responses)
        self.requests.append(url)
        result = io.BytesIO(self.responses[url])
        result.status = 200
        return result

    def php(self, payload=None):
        name = "php-8.3.10-Win32-vs16-x64.zip"
        if payload is None:
            payload = archive(("php.exe", b"PHP fixture"), ("ext/example.dll", b"extension"))
        file = {"path": name, "sha256": hashlib.sha256(payload).hexdigest()}
        self.responses[PHP + "releases.json"] = json.dumps({
            "8.3": {"version": "8.3.10", "ts-vs16-x64": {"zip": file}}
        }).encode()
        self.responses[PHP + name] = payload

    def node(self, version="22.10.0"):
        name = "node-v" + version + "-win-x64"
        root = NODE + "v" + version + "/"
        payload = archive((name + "/", b""), (name + "/node.exe", version.encode()))
        self.responses[NODE + "index.json"] = json.dumps([
            {"version": "v25.0.0", "lts": False, "files": ["win-x64-zip"]},
            {"version": "v24.0.0", "lts": "Test", "files": ["linux-x64"]},
            {"version": "v22.9.0", "lts": "Test", "files": ["win-x64-zip"]},
            {"version": "v" + version, "lts": "Test", "files": ["win-x64-zip"]},
        ]).encode()
        self.responses[root + "SHASUMS256.txt"] = (
            "0" * 64 + "  unrelated.zip\n" + hashlib.sha256(payload).hexdigest() + "  " + name + ".zip\n"
        ).encode()
        self.responses[root + name + ".zip"] = payload
        return root + name + ".zip"

    def python(self, version="3.15.3"):
        root = PYTHON + version + "/"
        file = root + "python-" + version + "-embeddable-amd64.zip"
        manifest = root + "windows-" + version + ".json"
        payload = archive(("python.exe", b"inert Python fixture"), ("python315.zip", b"inert library fixture"))
        self.responses[WINDOWS] = (
            '<a href="https://www.python.org/ftp/python/3.14.12/windows-3.14.12.json">Previous</a>'
            '<a href="https://www.python.org/ftp/python/3.16.0a1/windows-3.16.0a1.json">Pre-release</a>'
            '<a href="https://example.invalid/ftp/python/3.99.0/windows-3.99.0.json">Third party</a>'
            '<a href="' + manifest + '">Windows release manifest</a>').encode()
        self.responses[manifest] = json.dumps({"versions": [
            {"id": "pythonembed-3.15-32", "company": "PythonEmbed"},
            {"id": "pythonembed-3.15-64", "schema": 1, "company": "PythonEmbed",
             "sort-version": version, "url": file, "hash": {"sha256": hashlib.sha256(payload).hexdigest()}}
        ]}).encode()
        self.responses[file] = payload
        return manifest

    def status(self):
        result = store.manage(self.base, {"op": "status"})
        return {item["id"]: item for item in result["items"]}

    def plan(self, key, verb):
        return store.manage(self.base, {"op": "plan", "id": key, "verb": verb})

    def execute(self, key, verb, plan=None):
        if plan is None:
            plan = self.plan(key, verb)
        return store.manage(self.base, {"op": "execute", "id": key, "verb": verb,
                                        "fingerprint": plan["fingerprint"]})

    def test_offline_status_refresh_and_partial_feeds(self):
        self.assertIsNone(self.status()["nodejs"]["candidate"])
        self.assertFalse(self.requests)
        store.manage(self.base, {"op": "refresh"})
        rows = self.status()
        for key, version in VERSIONS.items():
            self.assertEqual(rows[key]["candidate"], version)
            self.assertIsNone(rows[key]["installed"])
        self.assertIsNone(rows["php-82"]["candidate"])
        self.assertTrue(rows["php-82"]["unavailable"])
        self.assertEqual(self.requests.count(PHP + "releases.json"), 1)
        self.assertFalse(any(url.endswith(".zip") for url in self.requests))
        self.responses[NODE + "index.json"] = b"[]"
        store.manage(self.base, {"op": "refresh"})
        self.assertIsNone(self.status()["nodejs"]["candidate"])
        self.assertTrue(self.status()["nodejs"]["unavailable"])
        self.assertEqual(self.status()["google-drive"]["candidate"], VERSIONS["google-drive"])

    def test_failed_feeds_retain_last_known_release_cache(self):
        store.manage(self.base, {"op": "refresh"})
        cached = (self.base / "versions.json").read_bytes()
        with patch.object(store, "download", side_effect=OSError("offline")) as mock:
            with self.assertRaisesRegex(store.StoreError, "official release feeds"):
                store.manage(self.base, {"op": "refresh"})
            self.assertEqual(mock.call_count, 4)
        self.assertEqual((self.base / "versions.json").read_bytes(), cached)
        self.responses[PHP + "releases.json"] = b"<html>temporary outage</html>"
        self.responses[NODE + "index.json"] = b"[null]"
        self.python("3.15.4")
        result = store.manage(self.base, {"op": "refresh"})
        self.assertIn("Existing data retained", result["message"])
        self.assertEqual(self.status()["php-83"]["candidate"], "8.3.10")
        self.assertFalse(self.status()["php-83"].get("unavailable"))
        self.assertTrue(self.status()["php-82"]["unavailable"])
        self.assertEqual(self.status()["nodejs"]["candidate"], "22.10.0")
        self.assertEqual(self.status()["python-manager"]["candidate"], "3.15.4")

    def test_missing_branch_keeps_installed_copy_removable(self):
        self.execute("php-83", "install")
        self.responses[PHP + "releases.json"] = b'{"7.4":{"version":"7.4.33"}}'
        store.manage(self.base, {"op": "refresh"})
        row = self.status()["php-83"]
        self.assertFalse(row.get("unavailable"))
        self.assertFalse(row.get("checkUpdate"))
        self.assertFalse(row.get("blocked"))
        self.assertEqual(row["installed"], "8.3.10")
        self.execute("php-83", "remove")
        self.assertTrue(self.status()["php-83"]["unavailable"])
        with self.assertRaises(store.StoreError):
            self.plan("php-83", "install")
        self.php()
        store.manage(self.base, {"op": "refresh"})
        self.assertFalse(self.status()["php-83"].get("unavailable"))

    def test_python_manifest_must_match_stable_x64_path_and_digest(self):
        for name, value in (("schema", 9), ("company", "PythonCore"), ("sort-version", "3.15.9"),
                            ("url", "https://example.invalid/other.zip"), ("hash", {"sha256":"000"})):
            with self.subTest(name=name):
                manifest = self.python()
                data = json.loads(self.responses[manifest])
                data["versions"][1][name] = value
                self.responses[manifest] = json.dumps(data).encode()
                with self.assertRaises(store.StoreError):
                    self.plan("python-manager", "install")
        self.assertFalse(any(url.endswith(".zip") for url in self.requests))
        self.python()
        self.execute("python-manager", "install")
        self.python("3.15.4")
        self.execute("python-manager", "update")
        self.assertEqual(self.status()["python-manager"]["installed"], "3.15.4")

    def test_unexpected_feed_and_cached_metadata_shapes(self):
        (self.base/"versions.json").write_text("[]", encoding="utf8")
        self.assertIsNone(self.status()["nodejs"]["candidate"])
        self.responses[PHP+"releases.json"]=b"[]"
        self.responses[NODE+"index.json"]=b"[null]"
        store.manage(self.base, {"op": "refresh"})
        self.assertEqual(self.status()["google-drive"]["candidate"], VERSIONS["google-drive"])
        self.assertIsNone(self.status()["php-83"]["candidate"])
        with self.assertRaises(store.StoreError):
            store.manage(self.base, {"op":"plan", "id":"nodejs", "verb":"install"})

    def test_all_vendor_layouts_install_and_remove(self):
        for key, version in VERSIONS.items():
            with self.subTest(key=key):
                plan = self.plan(key, "install")
                self.assertFalse((self.base / key).exists())
                self.assertEqual(plan["changes"][0]["to"], version)
                self.execute(key, "install", plan)
                row = self.status()[key]
                self.assertEqual(row["installed"], version)
                self.assertTrue(Path(row["path"]).is_file())
                receipt = store.existing(self.base, key, check=True)
                self.assertEqual(receipt["id"], key)
                with self.assertRaises(store.StoreError):
                    self.plan(key, "install")
                self.requests.clear()
                self.execute(key, "remove")
                self.assertFalse(self.requests)
                self.assertEqual(list(self.base.iterdir()), [])

    def test_update_needs_current_plan_and_newer_release(self):
        self.execute("nodejs", "install")
        binary = self.base / "nodejs/node.exe"
        with self.assertRaises(store.StoreError):
            self.plan("nodejs", "update")
        self.node("22.11.0")
        stale = self.plan("nodejs", "update")
        self.node("22.12.0")
        with self.assertRaises(store.StoreError):
            self.execute("nodejs", "update", stale)
        self.assertEqual(binary.read_bytes(), b"22.10.0")
        store.manage(self.base, {"op": "refresh"})
        self.assertTrue(self.status()["nodejs"]["upgradable"])
        self.execute("nodejs", "update")
        self.assertEqual(binary.read_bytes(), b"22.12.0")
        self.assertFalse(self.status()["nodejs"]["upgradable"])
        self.node("22.10.0")
        with self.assertRaises(store.StoreError):
            self.plan("nodejs", "update")

    def test_unapproved_or_modified_removal_and_update(self):
        self.execute("nodejs", "install")
        self.node("22.11.0")
        remove = self.plan("nodejs", "remove")
        update = self.plan("nodejs", "update")
        for invalid in ({"fingerprint": "0" * 64}, update):
            with self.assertRaises(store.StoreError):
                self.execute("nodejs", "remove", invalid)
        binary = self.base / "nodejs/node.exe"
        binary.write_bytes(b"local edit")
        for verb, plan in (("remove", remove), ("update", update)):
            with self.assertRaises(store.StoreError):
                self.execute("nodejs", verb, plan)
            self.assertEqual(binary.read_bytes(), b"local edit")
        binary.write_bytes(b"22.10.0")
        (binary.parent / "settings.ini").write_bytes(b"user settings")
        with self.assertRaises(store.StoreError):
            self.plan("nodejs", "remove")

    def test_foreign_folder_is_preserved(self):
        folder = self.base / "php-83"
        folder.mkdir(mode=0o755)
        (folder / "php.exe").write_bytes(b"unmanaged")
        self.assertTrue(self.status()["php-83"]["blocked"])
        for verb in ("install", "update", "remove"):
            with self.assertRaises(store.StoreError):
                self.plan("php-83", verb)
        self.assertEqual((folder / "php.exe").read_bytes(), b"unmanaged")

    def test_invalid_release_metadata(self):
        self.responses[RCLONE + "v1.69.0/SHA256SUMS"] = b"bad *rclone-v1.69.0-windows-amd64.zip"
        php = json.loads(self.responses[PHP + "releases.json"])
        php["8.3"]["ts-vs16-x64"]["zip"]["path"] = "../untrusted.zip"
        self.responses[PHP + "releases.json"] = json.dumps(php).encode()
        for key in ("google-drive", "php-83"):
            with self.assertRaises(store.StoreError):
                self.plan(key, "install")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_bad_checksum_preserves_installed_files(self):
        self.execute("nodejs", "install")
        url = self.node("22.11.0")
        self.responses[url] += b"unexpected change"
        with self.assertRaisesRegex(store.StoreError, "checksum"):
            self.execute("nodejs", "update")
        self.assertEqual((self.base / "nodejs/node.exe").read_bytes(), b"22.10.0")
        self.assertEqual(list(self.base.iterdir()), [self.base / "nodejs"])

    def test_unsafe_archive_paths_and_missing_executable(self):
        link = zipfile.ZipInfo("ext/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../escape", "ext/../../escape", r"..\escape", "file:stream",
                     "CON.txt", "ext/file.", ".CCP-INSTALL.JSON", link):
            with self.subTest(name=name):
                self.php(archive(("php.exe", b"PHP fixture"), (name, b"untrusted")))
                with self.assertRaises(store.StoreError):
                    self.execute("php-83", "install")
                self.assertEqual(list(self.base.iterdir()), [])
        self.php(archive(("README", b"no executable"),))
        with self.assertRaises(store.StoreError):
            self.execute("php-83", "install")
        self.assertEqual(list(self.base.iterdir()), [])

    def test_failed_swap_restores_original_copy(self):
        self.execute("nodejs", "install")
        self.node("22.11.0")
        original = Path.rename

        def deny_swap(source, destination):
            if source.name == "new":
                raise PermissionError("simulated lock")
            return original(source, destination)

        with patch.object(Path, "rename", deny_swap), self.assertRaises(store.StoreError):
            self.execute("nodejs", "update")
        self.assertEqual(store.existing(self.base, "nodejs", check=True)["version"], "22.10.0")
        self.assertEqual(list(self.base.iterdir()), [self.base / "nodejs"])


if __name__ == "__main__":
    unittest.main()
