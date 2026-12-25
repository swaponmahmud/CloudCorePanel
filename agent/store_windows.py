"""Portable x64 Windows packages, kept separate from PATH, services and Laragon."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import time
import urllib.request
import zipfile

PHP = "https://downloads.php.net/~windows/releases/"
NODE = "https://nodejs.org/dist/"
RCLONE = "https://downloads.rclone.org/"
PYTHON = "https://www.python.org/ftp/python/"
PYTHON_WINDOWS = "https://www.python.org/downloads/windows/"
BRANCHES = {"php-" + v.replace(".", ""): v for v in ("8.2", "8.3", "8.4", "8.5", "8.6")}
BINS = {**{key: "php.exe" for key in BRANCHES}, "nodejs": "node.exe",
        "google-drive": "rclone.exe", "python-manager": "python.exe"}
VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,4}")
DIGEST = re.compile(r"[0-9a-f]{64}")
MANIFEST = ".ccp-install.json"


class StoreError(Exception):
    pass


class Unavailable(StoreError):
    """The vendor returned a readable index without a matching release."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise StoreError("The official download moved. Verify the source before retrying.")


def download(url, path=None):
    # Caller supplies only fixed vendor URLs with validated numeric version components.
    opener = urllib.request.build_opener(NoRedirect())
    req = urllib.request.Request(url, headers={"User-Agent": "CloudCorePanel/0.3"})
    with opener.open(req, timeout=10) as response:
        if response.status != 200:
            raise StoreError("The release server did not return the requested file.")
        if path is None:
            raw = response.read(4194305)
            if len(raw) > 4194304:
                raise StoreError("Unexpected vendor metadata size.")
            return raw.decode("utf-8")
        start = time.monotonic()
        size, digest = 0, hashlib.sha256()
        with path.open("xb") as out:
            while chunk := response.read(262144):
                size += len(chunk)
                if size > 180 * 1024**2 or time.monotonic()-start > 420:
                    raise StoreError("Package download exceeded its size or time limit.")
                digest.update(chunk)
                out.write(chunk)
        return digest.hexdigest()


def verify_version(version):
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise StoreError("Unexpected release version.")
    return version


def triplet(version):
    return tuple(int(n) for n in verify_version(version).split("."))


def python_package(text):
    # Only use the Windows listing to discover stable manifest versions. Never
    # fetch a submitted or scraped URL. Reconstruct and validate both paths.
    releases = re.findall(
        r'''href\s*=\s*["'](?:https://www\.python\.org)?/ftp/python/(3\.[0-9]{1,3}\.[0-9]{1,4})/windows-\1\.json["']''',
        text(PYTHON_WINDOWS))
    if not releases:
        raise StoreError("Could not find a stable Windows release manifest on python.org.")
    version = max(releases, key=triplet)
    base = PYTHON + version + "/"
    manifest = json.loads(text(base + "windows-" + version + ".json"))
    entries = manifest["versions"]
    if not isinstance(entries, list) or not entries or not all(isinstance(r, dict) for r in entries):
        raise StoreError("Unexpected Python release manifest.")
    name = "python-" + version + "-embeddable-amd64.zip"
    package_id = "pythonembed-" + version.rsplit(".", 1)[0] + "-64"
    for entry in entries:
        if entry.get("id") != package_id:
            continue
        if (entry.get("schema") != 1 or entry.get("company") != "PythonEmbed"
                or entry.get("sort-version") != version or entry.get("url") != base + name):
            raise StoreError("The Python embeddable file did not match its release manifest.")
        return version, name, base + name, entry["hash"]["sha256"].lower()
    raise Unavailable("This Python release has no x64 embeddable ZIP.")


def release(key, sources):
    def text(url):
        if url not in sources:
            try:
                sources[url] = download(url)
            except (OSError, StoreError, ValueError):
                # A shared index may serve several branches. Avoid repeated timeouts.
                sources[url] = None
                raise
        if sources[url] is None:
            raise StoreError("The release feed is unavailable.")
        return sources[url]
    if key in BRANCHES:
        branch = BRANCHES[key]
        index = json.loads(text(PHP + "releases.json"))
        if not isinstance(index, dict) or not any(
                re.fullmatch(r"[0-9]+\.[0-9]+", k) and isinstance(v, dict) and v.get("version")
                for k, v in index.items()):
            raise StoreError("Unexpected PHP release index.")
        if branch not in index:
            raise Unavailable("The PHP release index no longer lists this branch.")
        entry = index[branch]
        version = verify_version(entry.get("version"))
        if not version.startswith(branch + "."):
            raise StoreError("Release branch does not match.")
        build = next((b for b in entry if re.fullmatch(r"ts-vs\d{2}-x64", b)), None)
        if build is None:
            raise Unavailable("This PHP branch has no thread-safe x64 release.")
        file = entry[build]["zip"]
        name = file["path"]
        if not re.fullmatch(r"php-" + re.escape(version) + r"-Win32-vs\d{2}-x64\.zip", name):
            raise StoreError("Unexpected PHP build.")
        digest, url = file["sha256"].lower(), PHP + name
    elif key == "python-manager":
        version, name, url, digest = python_package(text)
    else:
        if key == "nodejs":
            entries = json.loads(text(NODE+"index.json"))
            if not isinstance(entries, list) or not all(isinstance(r, dict) and "version" in r
                                                        and "files" in r and "lts" in r for r in entries):
                raise StoreError("Unexpected Node.js release index.")
            candidates = [r["version"][1:] for r in entries if r.get("lts") and
                          "win-x64-zip" in r["files"] and re.fullmatch(r"v\d+\.\d+\.\d+", r["version"])]
            if not candidates:
                raise Unavailable("The Node.js release index has no x64 Windows LTS ZIP.")
            version = max(candidates, key=triplet)
            root, name, sums = NODE + "v"+version+"/", "node-v"+version+"-win-x64.zip", "SHASUMS256.txt"
        elif key == "google-drive":
            version = verify_version(text(RCLONE + "version.txt").strip().removeprefix("rclone v"))
            root, name, sums = RCLONE + "v"+version+"/", "rclone-v"+version+"-windows-amd64.zip", "SHA256SUMS"
        else:
            raise StoreError("This application has no portable package.")
        url = root + name
        digest = next((parts[0].lower() for line in text(root+sums).splitlines()
                       if len(parts := line.split()) == 2 and parts[1].lstrip("*") == name), "")
    if not DIGEST.fullmatch(digest):
        raise StoreError("A vendor checksum is required for this release.")
    return {"version": version, "url": url, "sha256": digest, "name": name}


def ensure_plain(path):
    meta = path.lstat()
    if (getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not (stat.S_ISDIR(meta.st_mode) or (stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1))):
        raise StoreError("Links and special files are not allowed inside portable apps.")


def tree_digest(folder):
    digest = hashlib.sha256()
    def walk(current):
        ensure_plain(current)
        for file in sorted(current.iterdir(), key=lambda p: p.name.casefold()):
            ensure_plain(file)
            rel = file.relative_to(folder).as_posix()
            if rel == MANIFEST:
                continue
            digest.update(rel.encode("utf-8")+b"\0")
            if file.is_dir():
                digest.update(b"D")
                walk(file)
            else:
                h = hashlib.sha256()
                with file.open("rb") as stream:
                    while block := stream.read(262144):
                        h.update(block)
                digest.update(b"F"+h.digest())
    walk(folder)
    return digest.hexdigest()


def existing(base, key, check=False):
    folder = base / key
    if not os.path.lexists(folder):
        return None
    ensure_plain(folder)
    manifest = folder / MANIFEST
    if not manifest.is_file() or not (folder/BINS[key]).is_file():
        raise StoreError("An unrecognized or incomplete copy is present. Inspect it manually.")
    ensure_plain(manifest)
    ensure_plain(folder / BINS[key])
    data = json.loads(manifest.read_text(encoding="utf8"))
    if data["id"] != key or not DIGEST.fullmatch(data["tree"]):
        raise StoreError("Invalid installation receipt.")
    verify_version(data["version"])
    if check and tree_digest(folder) != data["tree"]:
        raise StoreError("Files changed since installation. Back up and move the modified copy before continuing.")
    return data


def unpack(file, target, key, package):
    prefix = package["name"][:-4]+"/" if key in ("nodejs", "google-drive") else ""
    with zipfile.ZipFile(file) as archive:
        if len(archive.infolist()) > 15000 or sum(i.file_size for i in archive.infolist()) > 640 * 1024**2:
            raise StoreError("This package exceeds the extraction limits.")
        for member in archive.infolist():
            name = member.filename
            if not name.startswith(prefix) or "\\" in name or stat.S_ISLNK(member.external_attr >> 16):
                raise StoreError("Invalid package layout.")
            path = name[len(prefix):]
            if not path and prefix:
                continue
            parts = path.removesuffix("/").split("/")
            if any(not p or p.endswith((" ", ".")) or re.search(r'[\x00-\x1f<>:"|?*]', p)
                   or re.fullmatch(r"(con|nul|prn|aux|com[0-9]|lpt[0-9])(\..*)?", p, re.I)
                   or p.lower() == MANIFEST for p in parts):
                raise StoreError("Unexpected filename in package.")
            destination = target.joinpath(*parts)
            if not destination.resolve().is_relative_to(target):
                raise StoreError("Invalid package location.")
            if member.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, destination.open("xb") as output:
                    shutil.copyfileobj(src, output, 262144)
    if not (target / BINS[key]).is_file():
        raise StoreError("The portable executable is missing.")


def clear_stage(base, stage):
    if (stage.parent != base or not re.fullmatch(r"\.stage-[a-f0-9]{24}", stage.name)
            or stage.resolve() != stage or base.resolve() != base):
        raise StoreError("Invalid staging directory.")
    ensure_plain(stage)
    shutil.rmtree(stage)


def change(base, key, package, prior):
    folder = base / key
    stage = base / (".stage-"+secrets.token_hex(12))
    stage.mkdir(mode=0o755)
    old, new, archive = stage/"old", stage/"new", stage/"package.zip"
    keep = False
    try:
        if package:
            if download(package["url"], archive) != package["sha256"]:
                raise StoreError("Package checksum mismatch. Nothing was installed.")
            new.mkdir(mode=0o755)
            unpack(archive, new, key, package)
            record = {"id": key, "version": package["version"], "tree": tree_digest(new)}
            (new / MANIFEST).write_text(json.dumps(record), encoding="utf8")
        if existing(base, key, True) != prior:
            raise StoreError("Application changed during the operation. Refresh first.")
        if prior:
            folder.rename(old)
        try:
            if package:
                new.rename(folder)
        except Exception:
            if prior:
                keep = True
                old.rename(folder)
                keep = False
            raise
    finally:
        if not keep:
            try:
                clear_stage(base, stage)
            except OSError:
                raise StoreError("Check the app status. Some staged files are locked in the portable-apps folder.") from None
    return {"message": "Portable copy installed in "+str(folder) if package else "Portable copy uninstalled."}


def cached_versions(cache):
    # A missing key is unverified. An explicit null means a successful lookup
    # confirmed no package. Existing versions.json files remain compatible.
    try:
        versions = json.loads(cache.read_text(encoding="utf8")) if cache.is_file() else {}
    except ValueError:
        return {}
    if not isinstance(versions, dict):
        return {}
    return {k: v for k, v in versions.items() if k in BINS and
            (v is None or (isinstance(v, str) and VERSION.fullmatch(v)))}


def _manage(base, payload):
    op = payload["op"]
    cache = base / "versions.json"
    if op == "refresh":
        sources, versions, missing, failed = {}, cached_versions(cache), [], []
        for key in BINS:
            try:
                versions[key] = release(key, sources)["version"]
            except Unavailable:
                versions[key] = None
                missing.append(key)
            except (ValueError, KeyError, TypeError, AttributeError, OSError, StoreError):
                failed.append(key)
        if len(failed) == len(BINS):
            raise StoreError("Could not reach the official release feeds. Check HTTPS access and retry.")
        tmp = base / (".versions-"+secrets.token_hex(12))
        tmp.write_text(json.dumps(versions), encoding="utf8")
        tmp.replace(cache)
        message = "Updated portable releases."
        if missing:
            message += " No current ZIP for " + ", ".join(missing) + "."
        if failed:
            message += " Could not check " + ", ".join(failed) + ". Existing data retained."
        return {"message": message}
    if op == "status":
        rows = []
        versions = cached_versions(cache)
        for key, exe in BINS.items():
            row = {"id": key, "package": exe, "installed": None, "candidate": None, "blocked": ""}
            try:
                data = existing(base, key)
                if data:
                    row.update(installed=data["version"], path=str(base / key / exe))
                if versions.get(key):
                    row.update(candidate=verify_version(versions[key]),
                               upgradable=bool(data and triplet(versions[key]) > triplet(data["version"])))
                elif key in versions:
                    if not data:
                        row.update(unavailable=True, blocked="No current x64 ZIP from the provider.")
                elif data:
                    row["checkUpdate"] = True
                if platform.machine().lower() not in ("amd64", "x86_64"):
                    row.update(blocked="This portable package requires x64 Windows.")
            except (ValueError, KeyError, TypeError, OSError, StoreError):
                row["blocked"] = "Inspect the existing copy in portable-apps before making changes."
            rows.append(row)
        return {"ready": True, "warning": "", "items": rows}
    key, verb = payload["id"], payload["verb"]
    if (op not in ("plan", "execute") or key not in BINS or verb not in ("install", "update", "remove")
            or platform.machine().lower() not in ("amd64", "x86_64")):
        raise StoreError("Unknown or unsupported portable package request.")
    prior = existing(base, key, True)
    if (verb == "install") != (prior is None):
        raise StoreError("This installation changed. Refresh the store.")
    package = None if verb == "remove" else release(key, {})
    if verb == "update" and triplet(package["version"]) <= triplet(prior["version"]):
        raise StoreError("This portable app is already up to date.")
    fingerprint = hashlib.sha256(json.dumps([key, verb, package, prior], sort_keys=True).encode()).hexdigest()
    if op == "plan":
        note = ("Only the unchanged portable folder will be removed." if not package else
                "Download "+package["name"]+" over HTTPS and verify its SHA-256 before extraction.")
        return {"fingerprint": fingerprint, "changes": [{"package": BINS[key],
                "from": prior["version"] if prior else None, "to": package["version"] if package else None}],
                "warnings": [note, "Location: "+str(base / key), "Laragon, system services and PATH remain unchanged."]}
    if payload["fingerprint"] != fingerprint:
        raise StoreError("The vendor release or local copy has changed. Review a new plan.")
    return change(base, key, package, prior)


def manage(base, payload):
    try:
        return _manage(base, payload)
    except StoreError:
        raise
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
        raise StoreError("Check access to the official release feed, free space and portable app files.") from exc
