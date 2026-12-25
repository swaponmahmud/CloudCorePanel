"""Ubuntu App Store. Loaded by the installed root helper under its management lock."""
from contextlib import closing, contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import stat
import sys


# Only these identifiers can enter the native solver. Target service packages
# directly so removing an application cannot just remove an empty metapackage.
PACKAGES = {
    "nginx": "nginx", "apache": "apache2", "mariadb": "mariadb-server",
    "redis": "redis-server", "phpmyadmin": "phpmyadmin", "php-81": "php8.1-fpm",
    "php-83": "php8.3-fpm", "pure-ftpd": "pure-ftpd", "nodejs": "nodejs",
    "ffmpeg": "ffmpeg", "memcached": "memcached", "fail2ban": "fail2ban",
    "rabbitmq": "rabbitmq-server", "postgresql": "postgresql-16", "clamav": "clamav",
    "supervisor": "supervisor", "java": "openjdk-17-jre-headless", "s3-storage": "s3cmd",
    "google-drive": "rclone", "ddns": "ddclient", "log-analyzer": "goaccess",
    "benchmark": "sysbench", "ftp-storage": "lftp", "nginx-firewall": "libnginx-mod-http-modsecurity",
    "intrusion-detection": "aide", "anti-spam": "spamassassin", "server-benchmark": "stress-ng",
    "linux-tools": "htop", "webhook": "webhook", "php-guardian": "monit",
    "migration": "rsync", "log-cleanup": "logrotate", "python-manager": "python3.12-venv",
}
JAMMY = {"nginx": "nginx-core", "mariadb": "mariadb-server-10.6", "postgresql": "postgresql-14",
         "python-manager": "python3.10-venv"}
ONLY_ON = {"php-81": "jammy", "php-83": "noble", "nginx-firewall": "noble"}
RELEASES = {"22.04": "jammy", "24.04": "noble"}
SERVICE_PORTS = {
    "nginx": (80, 443), "apache": (80, 443), "mariadb": (3306,), "redis": (6379,),
    "pure-ftpd": (21,), "memcached": (11211,), "rabbitmq": (5672, 25672),
    "postgresql": (5432,), "webhook": (9000,),
}
CONFLICTS = {
    "nginx": ("apache2", "nginx-full", "nginx-light", "nginx-extras", "lighttpd", "caddy"),
    "apache": ("nginx", "nginx-core", "nginx-full", "nginx-light", "nginx-extras", "lighttpd", "caddy"),
    "mariadb": ("mysql-server", "mysql-server-8.0", "mysql-community-server", "percona-server-server"),
    "pure-ftpd": ("vsftpd", "proftpd-core", "pure-ftpd-mysql", "pure-ftpd-ldap"),
    "redis": ("valkey-server",),
}
PROTECTED = re.compile(
    r"^(apt|dpkg|sudo|polkitd|passwd|login|cloud-init|ssh|openssh|systemd|libsystemd|linux|"
    r"grub|shim|ufw|iptables|nftables|netplan|network-manager|python3-apt|libc6|libpam|"
    r"initramfs-tools|libapt-pkg|ubuntu-minimal|ubuntu-standard|ubuntu-server)(?:$|-|[0-9.])")
PYTHON_RUNTIME = re.compile(r"(?:lib)?python3(?:\.\d+)?(?:-(?:minimal|stdlib))?(?:t64)?")
OTHER_PANELS = ("/www/server/panel", "/www/server/nginx", "/www/server/mysql", "/www/server/php",
                "/www/server/apache", "/usr/local/cpanel", "/usr/local/psa", "/usr/local/CyberCP",
                "/usr/local/lsws", "/usr/local/hestia", "/usr/local/directadmin", "/usr/local/ispconfig")
ROOT = Path("/var/lib/cloud-core-store")
RECEIPTS = ROOT / "managed.json"
MARKER = Path("/etc/cloud-core-store/enabled")
INSTALLED = Path("/usr/local/lib/cloud-core-panel/ccp_store.py")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root", "LANG": "C.UTF-8",
       "LC_ALL": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive", "UCF_FORCE_CONFFOLD": "1",
       "NEEDRESTART_MODE": "l"}


class ProvisionError(Exception):
    """Only fixed, non-sensitive diagnostics reach the browser."""


def validate(payload):
    if not isinstance(payload, dict):
        raise ProvisionError("Expected an App Store operation.")
    op = payload.get("op")
    if op in ("status", "refresh") and set(payload) == {"op"}:
        return
    fields = {"op", "id", "verb"}
    if op == "execute":
        fields.add("fingerprint")
        token = payload.get("fingerprint")
        if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{64}", token):
            raise ProvisionError("Review the package plan again.")
    if (op not in ("plan", "execute") or set(payload) != fields
            or not isinstance(payload["id"], str) or payload["id"] not in PACKAGES
            or payload["verb"] not in ("install", "update", "remove")):
        raise ProvisionError("Unsupported App Store request.")


def trusted(path, *, file=False, mode=None):
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        regular = file and part == path
        valid = stat.S_ISREG(info.st_mode) and info.st_nlink == 1 if regular else stat.S_ISDIR(info.st_mode)
        if (not valid or info.st_uid or info.st_mode & 0o022
                or (part == path and mode is not None and stat.S_IMODE(info.st_mode) != mode)):
            raise ProvisionError("Check App Store file ownership and permissions on the host.")


def host():
    if (sys.platform != "linux" or not sys.flags.isolated or os.geteuid() != 0
            or Path(__file__).absolute() != INSTALLED):
        raise ProvisionError("Use the installed Ubuntu App Store helper.")
    trusted(INSTALLED, file=True)
    if not MARKER.is_file():
        raise ProvisionError("The administrator must enable the App Store on this server.")
    trusted(MARKER, file=True, mode=0o644)
    if MARKER.stat().st_size > 32 or MARKER.read_bytes().rstrip(b"\r\n") != b"enabled":
        raise ProvisionError("App Store management is disabled on this host.")
    os_info = platform.freedesktop_os_release()
    release = RELEASES.get(os_info.get("VERSION_ID"))
    if os_info.get("ID") != "ubuntu" or not release:
        raise ProvisionError("Package management supports Ubuntu 22.04 and 24.04 only.")
    if any(os.path.lexists(p) for p in OTHER_PANELS):
        raise ProvisionError("Another hosting stack was detected. Use an isolated Ubuntu host.")
    return release


def targets(release):
    return PACKAGES | JAMMY if release == "jammy" else PACKAGES.copy()


def receipts():
    if not os.path.lexists(ROOT):
        return {}
    trusted(ROOT, mode=0o700)
    if not os.path.lexists(RECEIPTS):
        return {}
    trusted(RECEIPTS, file=True, mode=0o600)
    if RECEIPTS.stat().st_size > 65536:
        raise ProvisionError("Inspect the App Store installation receipts.")
    data = json.loads(RECEIPTS.read_bytes())
    if (not isinstance(data, dict) or not set(data) <= PACKAGES.keys()
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in data.values())):
        raise ProvisionError("Inspect the App Store installation receipts.")
    return data


def save_receipts(data):
    trusted(ROOT.parent)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    trusted(ROOT, mode=0o700)
    temp = ROOT / (".receipt-" + secrets.token_hex(12))
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump(data, stream, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(RECEIPTS)
    finally:
        temp.unlink(missing_ok=True)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def dpkg_name(name, installed):
    # For Multi-Arch: same dpkg keeps a distinct file list per installed architecture.
    if installed.record.get("Multi-Arch") == "same":
        arch = installed.architecture
        if not isinstance(arch, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", arch):
            raise ProvisionError("Check the installed package architecture on the host.")
        return f"{name}:{arch}"
    return name


def receipt(release, package, version):
    # External reinstallation or a distribution upgrade invalidates permission to uninstall.
    path = Path("/var/lib/dpkg/info") / (package + ".list")
    if not path.is_file():
        return None
    trusted(path, file=True)
    info = path.stat()
    return digest([release, package, version, info.st_ino, info.st_mtime_ns])


def listener_ports():
    # Only check local TCP listeners for service startup conflicts.
    ports = set()
    for family in ("tcp", "tcp6"):
        path = Path("/proc/net") / family
        if family == "tcp6" and not path.exists():
            continue
        with path.open(encoding="ascii") as rows:
            next(rows)
            for row in rows:
                fields = row.split()
                if fields[3] == "0A":
                    ports.add(int(fields[1].split(":")[-1], 16))
    return ports


def trusted_version(version, release):
    if version is None:
        return False
    origins = [o for o in version.origins if o.archive != "now"]
    archives = {release, release + "-updates", release + "-security", release + "-backports"}
    return bool(origins) and all(
        o.trusted and o.origin == "Ubuntu" and o.label == "Ubuntu" and o.archive in archives
        and o.component in ("main", "universe") for o in origins)


def foreign_install(version, release):
    # An older version may have disappeared from Ubuntu's indexes. Where origin
    # data still exists, never replace packages from another distribution or PPA.
    return (version is not None and any(o.archive != "now" for o in version.origins)
            and not trusted_version(version, release))


def available_candidate(version, release):
    # Installed-only and unverified records are not downloadable store releases.
    return (trusted_version(version, release) and version.downloadable
            and bool(re.fullmatch("[0-9a-f]{64}", version.sha256 or "")))


def manual_guard(app, cache, names, ports):
    for other in CONFLICTS.get(app, ()):
        if other in cache and cache[other].is_installed:
            return "Another service package conflicts with the requested application."
    for port in SERVICE_PORTS.get(app, ()):
        if port in ports:
            return f"TCP port {port} is already in use. Resolve the service conflict on the host."
    existing = {
        "mariadb": ("/var/lib/mysql/ibdata1", "/var/lib/mysql/mysql", "/usr/local/mysql"),
        "postgresql": ("/var/lib/postgresql/14/main/PG_VERSION", "/var/lib/postgresql/16/main/PG_VERSION"),
        "nginx": ("/usr/local/nginx", "/usr/local/sbin/nginx"),
        "apache": ("/usr/local/apache2", "/usr/local/apache"),
        "redis": ("/usr/local/bin/redis-server", "/var/lib/redis/dump.rdb"),
        "migration": ("/etc/rsyncd.conf",),
    }
    if any(os.path.lexists(p) for p in existing.get(app, ())):
        return "Existing service files or data detected. Review the installation on the host."
    if app == "nginx-firewall" and (names["nginx"] not in cache or not cache[names["nginx"]].is_installed):
        return "Install the compatible Ubuntu Nginx package first."
    if app == "pure-ftpd" and not any(
            os.path.islink(p) and os.readlink(p) == "/dev/null"
            for p in ("/etc/systemd/system/pure-ftpd.service", "/run/systemd/system/pure-ftpd.service")):
        return "Mask the default pure-ftpd.service before installing. Use the dedicated TLS unit in FTP.md."
    return ""


def remove_guard(app, managed):
    if not managed:
        return "Only installations recorded by this App Store can be removed."
    if app == "pure-ftpd" and Path("/etc/systemd/system/cloud-core-ftps.service").exists():
        return "Retire the dedicated FTPS service on the host before removal."
    if app in ("nginx", "apache"):
        directory = Path("/etc/nginx" if app == "nginx" else "/etc/apache2")
        for location in ("sites-enabled", "conf.d"):
            for entry in (directory / location).glob("*"):
                if entry.name != "default" and entry.name != "000-default.conf":
                    return "Review enabled sites and hosting dependencies before removing this web server."
    if app in ("php-81", "php-83"):
        pool = Path("/etc/php") / ("8.1" if app == "php-81" else "8.3") / "fpm/pool.d"
        if any(path.name != "www.conf" for path in pool.glob("*.conf")):
            return "Custom PHP-FPM pools are present. Review the hosting configuration first."
    return ""


def basic_row(app, package, blocked=""):
    return {"id": app, "package": package, "installed": None, "candidate": None,
            "upgradable": False, "blocked": blocked, "removeBlocked": "", "managed": False}


def inventory(cache, apt_pkg, release, owned):
    names = targets(release)
    ports = listener_ports()
    items = {}
    for app, name in names.items():
        row = items[app] = basic_row(app, name)
        package = cache.get(name)
        old = package.installed if package is not None else None
        new = package.candidate if package is not None else None
        if old:
            row["installed"] = old.version
            row["managed"] = app in owned and owned[app] == receipt(release, dpkg_name(name, old), old.version)
            row["removeBlocked"] = remove_guard(app, row["managed"])
        if app in ONLY_ON and release != ONLY_ON[app]:
            row["blocked"] = "This package is unavailable for the current Ubuntu release."
        elif package is None or not new:
            row["blocked"] = "Package unavailable. Check the Ubuntu repository components and refresh."
        elif package._pkg.selected_state == apt_pkg.SELSTATE_HOLD:
            row["blocked"] = "This package is held by the server administrator."
        elif foreign_install(old, release):
            row["blocked"] = "Review the existing non-Ubuntu installation on the host."
        elif not available_candidate(new, release):
            row["blocked"] = "No verified download is available from Ubuntu main or universe."
        else:
            row["candidate"] = new.version
            row["upgradable"] = bool(old and apt_pkg.version_compare(new.version, old.version) > 0)
            if not old:
                row["blocked"] = manual_guard(app, cache, names, ports)
    return items


def check_request(row, verb):
    if row["blocked"]:
        raise ProvisionError(row["blocked"])
    if verb == "remove" and row["removeBlocked"]:
        raise ProvisionError(row["removeBlocked"])
    if (verb == "install") == bool(row["installed"]):
        raise ProvisionError("Package state changed. Refresh the store.")
    if verb == "update" and not row["upgradable"]:
        raise ProvisionError("There is no newer approved version of this package.")


def pending_repairs(cache):
    return cache.dpkg_journal_dirty or cache.broken_count or cache.req_reinstall_pkgs


def simulate(cache, apt_pkg, release, row, verb):
    """Resolve only in memory. The executable plan reuses this exact marked cache."""
    check_request(row, verb)
    name, app = row["package"], row["id"]
    target = cache[name]
    if pending_repairs(cache) or cache.get_changes():
        raise ProvisionError("Resolve pending or broken package operations on the host first.")
    if verb == "remove":
        target.mark_delete(auto_fix=False, purge=False)
    else:
        target.mark_install(auto_fix=True, auto_inst=True, from_user=True)
    if cache.broken_count:
        raise ProvisionError("Dependencies cannot be satisfied without affecting other software.")
    changes = []
    artifacts = {}
    for pkg in sorted(cache.get_changes(), key=lambda p: p.fullname):
        if len(changes) >= 350:
            raise ProvisionError("This transaction is too large for a single-app change.")
        if (pkg.essential or PROTECTED.match(pkg.name) or PYTHON_RUNTIME.fullmatch(pkg.name)
                or pkg._pkg.selected_state == apt_pkg.SELSTATE_HOLD
                or pkg.marked_downgrade or pkg.marked_reinstall):
            raise ProvisionError("The solver requested a protected package, downgrade, hold or reinstall.")
        if foreign_install(pkg.installed, release):
            raise ProvisionError("A dependency would replace software from a different source.")
        old = pkg.installed.version if pkg.installed else None
        if pkg.marked_delete:
            if verb != "remove" or pkg.fullname != target.fullname:
                raise ProvisionError("The solver would remove additional software. No change was made.")
            new = None
        else:
            if verb == "remove":
                raise ProvisionError("Removal would also install or update unrelated packages.")
            version = pkg.candidate
            if not available_candidate(version, release):
                raise ProvisionError("The plan requires packages outside trusted Ubuntu main or universe.")
            new = version.version
            if old and apt_pkg.version_compare(new, old) <= 0:
                raise ProvisionError("Refusing a downgrade or reinstallation.")
            if pkg.name != name and pkg.name in {
                    "nginx", "nginx-core", "nginx-full", "apache2", "mariadb-server", "mariadb-server-10.6",
                    "mysql-server", "mysql-server-8.0", "pure-ftpd", "postgresql-14", "postgresql-16",
                    "vsftpd", "postfix", "exim4-daemon-light", "php8.1-fpm", "php8.3-fpm"} and not old:
                raise ProvisionError("Install the required server application separately after reviewing conflicts.")
            artifacts[pkg.fullname] = version.sha256
        changes.append({"package": pkg.name, "from": old, "to": new})
    if not any(c["package"] == name and c["from"] == row["installed"]
               and c["to"] == (None if verb == "remove" else row["candidate"]) for c in changes):
        raise ProvisionError("The package resolver did not select the reviewed version.")
    warnings = ["Package scripts can start or restart services. Use a maintenance window and verify access afterwards."]
    if verb == "remove":
        warnings.append("Remove the selected package only. Back up application data and configuration first.")
    if app in ("mariadb", "postgresql", "rabbitmq", "redis"):
        warnings.append("Verify a current, restorable data backup. Database and queue services may stop.")
    if app == "pure-ftpd":
        warnings.append("Keep the standard listener masked. Configure the dedicated FTPS service separately.")
    if app == "phpmyadmin":
        warnings.append("Verify database access, web server routing and network restrictions after packaging.")
    if app == "log-cleanup":
        warnings.append("Review scheduled log rotation and retention rules. Existing policies can expire old logs.")
    if app == "migration":
        warnings.append("This changes the rsync tool only. It does not copy files or configure a migration.")
    if app == "python-manager":
        warnings.append("This changes the venv module. Create virtual environments separately for each project.")
    if app in ("fail2ban", "nginx-firewall", "webhook", "ddns"):
        warnings.append("Review network exposure and access policies before proceeding.")
    plan = {"changes": changes, "warnings": warnings, "downloadBytes": cache.required_download,
            "diskBytes": cache.required_space}
    plan["fingerprint"] = digest([release, app, verb, row["managed"], changes, artifacts, warnings])
    return plan


def transact(cache, apt_pkg, release, payload):
    owned = receipts()
    items = inventory(cache, apt_pkg, release, owned)
    if payload["op"] == "status":
        ready = not pending_repairs(cache)
        return {"ready": ready, "items": list(items.values()), "release": release,
                "warning": "" if ready else "Finish pending or broken package operations on the host first."}
    app, verb = payload["id"], payload["verb"]
    row = items[app]
    plan = simulate(cache, apt_pkg, release, row, verb)
    if payload["op"] == "plan":
        return plan
    if payload["fingerprint"] != plan["fingerprint"]:
        raise ProvisionError("Versions or dependencies changed. Review a fresh plan before proceeding.")
    if cache.commit(allow_unauthenticated=False) is not True:
        raise ProvisionError("Package operation incomplete. Review APT and dpkg logs before retrying.")
    cache.open(None)
    name = row["package"]
    package = cache.get(name)
    actual = package.installed.version if package is not None and package.installed else None
    if (actual != (None if verb == "remove" else row["candidate"])
            or pending_repairs(cache)):
        raise ProvisionError("Could not verify the installed state. Inspect APT and dpkg logs on this host.")
    if verb == "remove":
        owned.pop(app, None)
    elif verb == "install" or row["managed"]:
        stamp = receipt(release, dpkg_name(name, package.installed), actual)
        if not stamp:
            raise ProvisionError("Package changed but the installation receipt needs verification on this host.")
        owned[app] = stamp
    if verb != "update" or row["managed"]:
        save_receipts(owned)
    result = {"install": "installed", "update": "updated", "remove": "removed"}[verb]
    return {"message": f"{name} {result}. Package state verified."}


@contextmanager
def private_io():
    # Each helper process handles a single request. Keep all APT/dpkg output out
    # of the JSON protocol, including child-process output and configuration paths.
    env = os.environ.copy()
    saved = []
    try:
        os.environ.clear()
        os.environ.update(ENV)
        sys.stdout.flush()
        sys.stderr.flush()
        with open(os.devnull, "r+b") as empty:
            for fd in (0, 1, 2):
                saved.append((fd, os.dup(fd)))
                os.dup2(empty.fileno(), fd)
            try:
                yield
            finally:
                sys.stdout.flush()
                sys.stderr.flush()
    finally:
        for fd, previous in saved:
            os.dup2(previous, fd)
            os.close(previous)
        os.environ.clear()
        os.environ.update(env)


def native(payload, release):
    import apt
    import apt_pkg

    apt_pkg.init()
    for key, value in (
        ("APT::Install-Recommends", "false"), ("APT::Install-Suggests", "false"),
        ("APT::Get::AllowUnauthenticated", "false"), ("Acquire::AllowInsecureRepositories", "false"),
        ("Acquire::AllowDowngradeToInsecureRepositories", "false"), ("APT::Update::Error-Mode", "any"),
        ("Acquire::http::Timeout", "25"), ("Acquire::https::Timeout", "25"),
        ("Acquire::Retries", "1"), ("Dpkg::Options::", "--force-confold"),
    ):
        apt_pkg.config.set(key, value)
    if payload["op"] == "refresh":
        with closing(apt.Cache()) as cache:
            if cache.update(raise_on_error=True) is False:
                raise ProvisionError("Package index refresh failed. Check the host's Ubuntu repositories.")
        return {"message": "Package indexes refreshed. Installed packages are unchanged."}
    if payload["op"] == "status":
        with closing(apt.Cache()) as cache:
            return transact(cache, apt_pkg, release, payload)
    with apt_pkg.SystemLock(), closing(apt.Cache()) as cache:
        return transact(cache, apt_pkg, release, payload)


def manage(payload):
    validate(payload)
    release = None
    try:
        release = host()
        with private_io():
            return native(payload, release)
    except ProvisionError as exc:
        message = str(exc)
    except ImportError:
        message = "Install the Ubuntu python3-apt package for /usr/bin/python3 and retry."
    except Exception:
        message = "Check the APT lock, package sources, store permissions and dpkg logs before retrying."
    if payload["op"] == "status":
        return {"ready": False, "warning": message,
                "items": [basic_row(app, name, message) for app, name in targets(release).items()]}
    raise ProvisionError(message)
