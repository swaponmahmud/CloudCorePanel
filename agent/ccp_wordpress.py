"""Install official WordPress into a new managed tree. Only the panel agent runs manage()."""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path


WEB = Path("/var/www/cloud-core-panel")
SOCKET = Path("/run/mysqld/mysqld.sock")
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
VERSION = r"[1-9]\d?\.\d{1,2}(?:\.\d{1,2})?"
FIELDS = {"domain", "title", "admin", "email", "password", "dbName", "dbUser", "dbPassword"}
OFFICIAL = {"api.wordpress.org", "wordpress.org", "downloads.wordpress.org"}
REQUIRED = {"index.php", "wp-load.php", "wp-settings.php", "wp-admin/includes/upgrade.php",
            "wp-includes/version.php", "wp-login.php"}
ERRORS = {
    20: "WordPress download failed. Check HTTPS access to WordPress.org and the server CA bundle.",
    21: "WordPress package integrity or archive validation failed. No website was published.",
    22: "WordPress needs a new local panel database with only its ownership marker and schema privileges.",
    23: "WordPress setup failed. Inspect the reserved database before retrying. Existing sites were preserved.",
    24: "WordPress needs a matching PHP CLI with mysqli and access to the local database socket.",
    25: "Could not create the private WordPress staging files. Check storage and site permissions.",
}


class ProvisionError(Exception):
    """Only reviewed messages cross the privilege boundary."""


def _domain(value):
    return (isinstance(value, str) and 3 <= len(value) <= 180 and "." in value
            and not value.split(".")[-1].isdigit() and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                for part in value.split(".")))


def _validate(data):
    if (not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values())
            or not _domain(data.get("domain"))):
        raise ProvisionError("Select a valid website.")
    if "version" in data and not re.fullmatch(r"8\.[1-5]", data["version"]):
        raise ProvisionError("Select an installed PHP version from 8.1 through 8.5.")
    keys = set(data) - {"version"}
    if keys == {"op", "domain"} and data["op"] == "check":
        return
    if keys != FIELDS:
        raise ProvisionError("Unsupported WordPress request.")
    title, password = data["title"], data["password"]
    if (not 1 <= len(title.strip()) <= 120 or title != title.strip() or not title.isprintable()
            or any(c in title for c in "<>")):
        raise ProvisionError("Use a plain text site title of 1 to 120 characters.")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{2,39}", data["admin"]):
        raise ProvisionError("Use 3 to 40 letters, digits, dots, hyphens or underscores, starting with a letter.")
    if not 12 <= len(password) <= 128 or not password.isprintable() or password.strip() != password:
        raise ProvisionError("Use 12 to 128 printable password characters without surrounding spaces.")
    local, _, domain = data["email"].partition("@")
    if (len(data["email"]) > 254 or not re.fullmatch(r"[a-zA-Z0-9_+.-]{1,64}", local)
            or ".." in local or local.startswith(".") or local.endswith(".") or not _domain(domain.lower())):
        raise ProvisionError("Enter a valid administrator email.")
    if (not re.fullmatch(r"ccp_[a-z][a-z0-9_]{0,59}", data["dbName"])
            or not re.fullmatch(r"ccpu_[a-z][a-z0-9_]{0,17}_[a-f0-9]{8}", data["dbUser"])
            or not re.fullmatch(r"[!-~]{12,64}", data["dbPassword"])
            or any(c in data["dbPassword"] for c in "'\"\\")):
        raise ProvisionError("Use a dedicated local application account and a new panel database.")


def _check_url(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in OFFICIAL:
        raise ValueError("Untrusted WordPress origin.")


class _OfficialRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url, cap):
    _check_url(url)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _OfficialRedirects())
    with opener.open(url, timeout=20) as response:
        _check_url(response.geturl())
        body = response.read(cap + 1)
        if response.status != 200 or not 0 < len(body) <= cap:
            raise ValueError("Unexpected WordPress download size.")
        return body


def _release():
    offers = json.loads(_fetch("https://api.wordpress.org/core/version-check/1.7/", 512 * 1024))["offers"]
    version = offers[0]["current"]
    # Never follow an offer-provided package URL. Only choose the numeric stable release.
    if not isinstance(version, str) or not re.fullmatch(VERSION, version, re.ASCII):
        raise ValueError("No stable WordPress release.")
    base = f"https://wordpress.org/wordpress-{version}.zip"
    checksum = _fetch(base + ".sha1", 128).strip().lower()
    archive = _fetch(base, 64 * 1024 * 1024)
    # HTTPS authenticates both downloads. This verifies the published archive checksum.
    if not secrets.compare_digest(hashlib.sha1(archive, usedforsecurity=False).hexdigest().encode("ascii"), checksum):
        raise zipfile.BadZipFile("Unexpected WordPress archive digest.")
    return version, archive


def _unpack(root, archive, version):
    # All extraction happens as the dedicated site account. Reject links and never overwrite.
    seen, total = set(), 0
    with zipfile.ZipFile(io.BytesIO(archive)) as package:
        if len(package.infolist()) > 12000:
            raise ValueError("Too many files.")
        for info in package.infolist():
            name = info.filename
            if not name.startswith("wordpress/") or "\\" in name or name != info.orig_filename:
                raise ValueError("Invalid package member.")
            kind = stat.S_IFMT(info.external_attr >> 16)
            if kind not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG) or info.flag_bits & 1:
                raise ValueError("Only ordinary files are accepted.")
            if name == "wordpress/":
                continue
            relative = name[len("wordpress/"):].removesuffix("/")
            parts = relative.split("/")
            if (len(parts) > 32 or len(relative) > 1024 or relative in seen or
                    any(part in ("", ".", "..") or ":" in part for part in parts)
                    or relative.lower() == "wp-config.php"):
                raise ValueError("Invalid path in package.")
            seen.add(relative)
            total += info.file_size
            if total > 196 * 1024 * 1024 or info.file_size > 16 * 1024 * 1024:
                raise ValueError("Package exceeds disk budget.")
            # Some bundled plugins ship Apache .htaccess files. Never publish dotfiles.
            if any(part.startswith(".") for part in parts):
                continue
            path = root.joinpath(*parts)
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            with package.open(info) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target, 1024 * 128)
    if not REQUIRED.issubset(seen) or not all((root / name).is_file() for name in REQUIRED):
        raise ValueError("Missing WordPress core files.")
    declared = (root / "wp-includes/version.php").read_text(encoding="utf-8")
    if not re.search(r"(?m)^\$wp_version\s*=\s*'" + re.escape(version) + r"'\s*;", declared):
        raise ValueError("Unexpected WordPress release.")


def _config(root, data):
    # Input validation excludes quotes and backslashes in all interpolated values.
    base = "https://" + data["domain"]
    constants = {
        "DB_NAME": data["dbName"], "DB_USER": data["dbUser"], "DB_PASSWORD": data["dbPassword"],
        "DB_HOST": "localhost:" + SOCKET.as_posix(), "DB_CHARSET": "utf8mb4", "DB_COLLATE": "",
        "WP_HOME": base, "WP_SITEURL": base,
    }
    for suffix in ("KEY", "SALT"):
        for prefix in ("AUTH", "SECURE_AUTH", "LOGGED_IN", "NONCE"):
            constants[prefix + "_" + suffix] = secrets.token_hex(48)
    out = ["<?php", *[f"define('{k}', '{v}');" for k, v in constants.items()],
           "define('WP_DEBUG', false);", "define('DISALLOW_FILE_EDIT', true);",
           "define('FORCE_SSL_ADMIN', true);", "$table_prefix = 'wp_" + secrets.token_hex(5) + "_';",
           "if (!defined('ABSPATH')) define('ABSPATH', __DIR__ . '/');",
           "require_once ABSPATH . 'wp-settings.php';", ""]
    with os.fdopen(os.open(root / "wp-config.php", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                   "w", encoding="utf-8") as fp:
        fp.write("\n".join(out))


# Public, fixed PHP code. Credentials only travel over an anonymous stdin pipe.
PHP_CHECK = r"""
if (PHP_VERSION_ID < 80100 || !extension_loaded('mysqli')
    || !is_writable('/run/mysqld/mysqld.sock')) exit(24);
echo 'ok';
"""
PHP_INSTALL = r"""
$p = json_decode(stream_get_contents(STDIN), true, 8, JSON_THROW_ON_ERROR);
mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
try {
    $db = new mysqli('localhost', $p['dbUser'], $p['dbPassword'], $p['dbName'], 0, '/run/mysqld/mysqld.sock');
    $tables = $db->query('SHOW TABLES')->fetch_all(MYSQLI_NUM);
    if (count($tables) !== 1 || !preg_match('/^_ccp_owner_[0-9a-f]{32}$/D', $tables[0][0])) exit(22);
    $db->close();
} catch (Throwable $e) { exit(22); }
define('WP_INSTALLING', true);
define('WP_HTTP_BLOCK_EXTERNAL', true);
define('DISABLE_WP_CRON', true);
$_SERVER['HTTP_HOST'] = $_SERVER['SERVER_NAME'] = $p['domain'];
$_SERVER['SERVER_PORT'] = 443;
$_SERVER['HTTPS'] = 'on';
$_SERVER['REQUEST_URI'] = $_SERVER['PHP_SELF'] = $_SERVER['SCRIPT_NAME'] = '/wp-admin/install.php';
$_SERVER['REQUEST_METHOD'] = 'POST';
$_SERVER['DOCUMENT_ROOT'] = getcwd();
$_SERVER['SCRIPT_FILENAME'] = getcwd() . '/wp-admin/install.php';
require getcwd() . '/wp-load.php';
require_once ABSPATH . 'wp-admin/includes/upgrade.php';
require_once ABSPATH . 'wp-admin/includes/translation-install.php';
add_filter('pre_wp_mail', '__return_true');
add_filter('pre_http_request', static fn() => new WP_Error('offline_install'));
if (is_blog_installed() || !is_email($p['email']) || !validate_username($p['admin'])) exit(23);
$result = wp_install($p['title'], $p['admin'], $p['email'], true, '', $p['password']);
$user = get_userdata($result['user_id'] ?? 0);
if (!$user || !user_can($user, 'manage_options') || $user->user_login !== $p['admin']
    || !wp_check_password($p['password'], $user->user_pass, $user->ID)) exit(23);
echo 'ok';
"""


def _php(exe, code, data=None):
    return subprocess.run([exe, "-d", "log_errors=0", "-d", "display_errors=0",
                           "-d", "sendmail_path=/bin/false", "-d", "memory_limit=256M", "-r", code],
                          input=json.dumps(data).encode("ascii"), stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=ENV, timeout=45, check=False)


def _worker():
    if os.geteuid() == 0 or os.getegid() == 0 or os.getgroups():
        return 25
    data = json.loads(sys.stdin.buffer.read(4097))
    _validate(data)
    exe = "/usr/bin/php" + data.get("version", "")
    try:
        result = _php(exe, PHP_CHECK)
    except (OSError, subprocess.TimeoutExpired):
        return 24
    if result.returncode or result.stdout != b"ok":
        return 24
    if data.get("op") == "check":
        return 0
    try:
        version, archive = _release()
    except zipfile.BadZipFile:
        return 21
    except Exception:
        return 20
    root = Path.cwd()
    # Stage directory remains 0700 until promotion. Nginx needs public assets to be readable.
    os.umask(0o022)
    try:
        _unpack(root, archive, version)
    except (ValueError, KeyError, zipfile.BadZipFile, RuntimeError):
        return 21
    _config(root, data)
    result = _php(exe, PHP_INSTALL, data)
    if result.returncode == 22:
        return 22
    if result.returncode or result.stdout != b"ok":
        return 23
    print(version, end="")
    return 0


def _account(domain):
    import pwd
    import grp

    user = "ccs" + hashlib.sha256(domain.encode("ascii")).hexdigest()[:16]
    account = pwd.getpwnam(user)
    if (account.pw_uid < 100 or account.pw_gid < 100 or account.pw_gid != grp.getgrnam(user).gr_gid
            or account.pw_shell != "/usr/sbin/nologin" or account.pw_dir != str(WEB / domain)):
        raise ProvisionError("Check the dedicated PHP-FPM site account.")
    return account


def _trusted(path, *, file=False):
    for part in (*reversed(path.parents), path):
        proof = part.lstat()
        kind = stat.S_ISREG if file and part == path else stat.S_ISDIR
        if proof.st_uid != 0 or proof.st_mode & 0o022 or not kind(proof.st_mode):
            raise ProvisionError("Check ownership and permissions of the site or installer.")


def _invoke(data, account, cwd):
    # A fresh interpreter starts after dropping root, including all supplementary groups.
    proc = subprocess.Popen(["/usr/bin/python3", "-I", "-B", str(Path(__file__).absolute()), "--stage"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            cwd=cwd, env=ENV, user=account.pw_uid, group=account.pw_gid, extra_groups=[],
                            umask=0o077, start_new_session=True)
    try:
        output, _ = proc.communicate(json.dumps(data, ensure_ascii=False).encode("utf-8"), timeout=140)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        raise ProvisionError("WordPress installation timed out. Inspect the reserved database.") from None
    if proc.returncode:
        raise ProvisionError(ERRORS.get(proc.returncode, ERRORS[25]))
    if data.get("op") == "check":
        return None
    if not re.fullmatch(VERSION.encode("ascii"), output):
        raise ProvisionError(ERRORS[23])
    return output.decode("ascii")


def _manage(data):
    _validate(data)
    domain = data["domain"]
    parent = WEB / domain
    target = parent / "wordpress"
    _trusted(Path(__file__).absolute(), file=True)
    _trusted(parent)
    if os.path.lexists(target):
        raise ProvisionError("A WordPress directory already exists. No files were replaced.")
    account = _account(domain)
    if data.get("op") == "check":
        _invoke(data, account, parent)
        return {"domain": domain, "ready": True}
    stage = parent / (".ccp-wp-" + secrets.token_hex(16))
    stage.mkdir(mode=0o700)
    try:
        os.chown(stage, account.pw_uid, account.pw_gid)
        release = _invoke(data, account, stage)
        for name in ("index.php", "wp-config.php"):
            info = (stage / name).lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != account.pw_uid
                    or info.st_nlink != 1 or (name == "wp-config.php" and stat.S_IMODE(info.st_mode) != 0o600)):
                raise ProvisionError(ERRORS[23])
        if os.path.lexists(target):
            raise ProvisionError("WordPress directory appeared during staging. Check the host.")
        # Only root can change directory entries inside this trusted parent.
        os.chmod(stage, 0o755)
        stage.rename(target)
    finally:
        if stage.exists() and shutil.rmtree.avoids_symlink_attacks:
            shutil.rmtree(stage)
    return {"domain": domain, "installed": True, "version": release,
            "adminUrl": "https://" + domain + "/wp-admin/"}


def manage(payload):
    try:
        return _manage(payload)
    except (OSError, KeyError, ValueError, subprocess.SubprocessError):
        raise ProvisionError("Check the PHP runtime, site account, local database and WordPress storage.") from None


if __name__ == "__main__":
    if sys.argv[1:] != ["--stage"]:
        sys.exit(25)
    try:
        result = _worker()
    except Exception:
        result = 25
    sys.exit(result)
