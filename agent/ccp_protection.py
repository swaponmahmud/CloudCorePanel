"""Small, fixed host operations called under the installed agent's management lock."""
import os
import re
import secrets
import stat
import subprocess
from datetime import datetime
from pathlib import Path

SYSTEMCTL = "/usr/bin/systemctl"
UFW = "/usr/sbin/ufw"
FAILCLIENT = "/usr/bin/fail2ban-client"
FAILUNIT = "fail2ban.service"
BACKUP = "cloud-core-live-backup.service"
TIMER = "cloud-core-live-backup.timer"
SNAPSHOTS = Path("/var/backups/cloud-core-panel")
WAF = Path("/etc/nginx/ccp-waf")
MODULE = Path("/usr/lib/nginx/modules/ngx_http_modsecurity_module.so")
LOADER = Path("/etc/nginx/modules-enabled/50-mod-http-modsecurity.conf")
AVAILABLE = Path("/usr/share/nginx/modules-available/mod-http-modsecurity.conf")
RULES = Path("/usr/share/modsecurity-crs/rules")
SETUP = Path("/etc/modsecurity/crs/crs-setup.conf")
BASE = Path("/etc/nginx/modsecurity.conf")
POLICY = """# Managed by Cloud Core Panel. OWASP CRS with request blocking.
Include /etc/nginx/modsecurity.conf
SecRuleEngine On
SecRequestBodyAccess On
SecAuditLogParts AHZ
Include /etc/modsecurity/crs/crs-setup.conf
Include /etc/modsecurity/crs/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf
Include /usr/share/modsecurity-crs/rules/*.conf
Include /etc/modsecurity/crs/RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf
"""
INCLUDE = """# Managed by Cloud Core Panel.
modsecurity on;
modsecurity_rules_file /etc/nginx/ccp-waf/cloud-core-crs.conf;
"""


class ProvisionError(Exception):
    """Reviewed messages only."""


def _trusted(path, directory=False):
    for current in (*reversed(path.parents), path):
        info = current.lstat()
        kind = stat.S_ISDIR if directory or current != path else stat.S_ISREG
        if info.st_uid != 0 or info.st_mode & 0o022 or not kind(info.st_mode):
            raise ProvisionError("Expected a root-owned path without group or public write access.")


def _run(*argv, inspect=False):
    _trusted(Path(argv[0]))
    process = subprocess.run(argv, cwd="/", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=10, text=True, encoding="utf-8", errors="replace", check=False)
    if process.returncode and not inspect:
        raise ProvisionError("The host operation failed. Review local service configuration and logs.")
    return process.stdout


def _services():
    text = _run(SYSTEMCTL, "--no-pager", "show", "--property=Id,LoadState,ActiveState,Result",
                FAILUNIT, TIMER, BACKUP, inspect=True)
    units = {}
    for block in text.split("\n\n"):
        row = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = row.get("Id")
        if name in (FAILUNIT, TIMER, BACKUP) and row.get("LoadState") == "loaded":
            units[name] = row
    return units


def _firewall():
    if not Path(UFW).is_file():
        return "missing", set(), False
    status = _run(UFW, "status")
    if not re.search(r"^Status:\s*active\s*$", status, re.M):
        if not re.search(r"^Status:\s*inactive\s*$", status, re.M):
            raise ProvisionError("Could not verify UFW status.")
        return "inactive", set(), False
    ports = set()
    restricted = False
    for line in status.splitlines():
        # Count only explicit, global IPv4 web allowances. Never send rule text to the panel.
        text = line.partition("#")[0].strip()
        match = re.fullmatch(r"(80|443|80,443|443,80)(?:/tcp)?\s+ALLOW(?: IN)?\s+Anywhere", text)
        if match:
            ports.update(match[1].split(","))
        if re.match(r"^(?:80|443)(?:/|,|\s|:)", text) and re.search(r"\s(?:DENY|REJECT|LIMIT)\s", text):
            restricted = True
    return "active", ports, restricted


def _allow_web():
    status, ports, restricted = _firewall()
    if status != "active":
        raise ProvisionError("Configure UFW on the host first. The panel only updates active firewalls.")
    if restricted:
        raise ProvisionError("Review existing web restrictions on the server before allowing HTTP and HTTPS.")
    missing = [port for port in ("80", "443") if port not in ports]
    if missing:
        _run(UFW, "allow", "proto", "tcp", "from", "any", "to", "any", "port", ",".join(missing))
        status, ports, restricted = _firewall()
        if status != "active" or len(ports) != 2 or restricted:
            raise ProvisionError("The web rule could not be verified. Review UFW on the host.")
    return {"web": True}


def _last_backup():
    try:
        _trusted(SNAPSHOTS, directory=True)
        latest = None
        for item in SNAPSHOTS.iterdir():
            if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}", item.name):
                continue
            try:
                stamp = datetime.strptime(item.name[:16], "%Y%m%dT%H%M%SZ")
                _trusted(item / "manifest.json")
            except (OSError, ValueError, ProvisionError):
                continue
            if latest is None or stamp > latest:
                latest = stamp
        return latest.isoformat() + "Z" if latest else None
    except (OSError, ProvisionError):
        return None


def _waf_ready():
    try:
        _trusted(LOADER.parent, directory=True)
        if LOADER.is_symlink():
            if LOADER.lstat().st_uid != 0 or LOADER.resolve(strict=True) != AVAILABLE:
                return False
            _trusted(AVAILABLE)
        else:
            _trusted(LOADER)
        for path in (MODULE, SETUP, BASE,
                     SETUP.parent / "REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf",
                     SETUP.parent / "RESPONSE-999-EXCLUSION-RULES-AFTER-CRS.conf",
                     RULES / "REQUEST-901-INITIALIZATION.conf",
                     RULES / "REQUEST-949-BLOCKING-EVALUATION.conf"):
            _trusted(path)
        for path in RULES.glob("*.conf"):
            _trusted(path)
        return True
    except (ProvisionError, OSError, RuntimeError):
        return False


def _ensure_include(path, text):
    if os.path.lexists(path):
        _trusted(path)
        if path.stat().st_size != len(text) or path.read_bytes() != text.encode("ascii"):
            raise ProvisionError("The WAF configuration was edited outside the panel. Review it on the server.")
        return
    tmp = WAF / (".ccp-" + secrets.token_hex(16))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(text.encode("ascii"))
            out.flush()
            os.fsync(out.fileno())
        # Atomic and never overwrites an existing host configuration.
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _prepare_waf(domain):
    if (not isinstance(domain, str) or len(domain) > 180 or "." not in domain
            or domain.split(".")[-1].isdigit()
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in domain.split("."))):
        raise ProvisionError("Select a valid managed domain.")
    if not _waf_ready():
        raise ProvisionError("Check the Ubuntu Nginx ModSecurity connector, loader, and modsecurity-crs rules.")
    _trusted(WAF.parent, directory=True)
    WAF.mkdir(mode=0o755, exist_ok=True)
    _trusted(WAF, directory=True)
    _ensure_include(WAF / "cloud-core-crs.conf", POLICY)
    _ensure_include(WAF / (domain + ".rules"), INCLUDE)
    # The runtime helper checks the complete Nginx config before it reloads the site.
    return {"prepared": True}


def _manage(payload):
    if not isinstance(payload, dict):
        raise ProvisionError("Invalid protection request.")
    op = payload.get("op")
    if op == "prepareWaf" and set(payload) == {"op", "domain"}:
        return _prepare_waf(payload["domain"])
    if set(payload) != {"op"} or op not in ("status", "allowWeb", "startFail2ban", "reloadFail2ban", "backupNow"):
        raise ProvisionError("Unsupported protection request.")
    if op == "allowWeb":
        return _allow_web()
    units = _services()
    running = units.get(BACKUP, {}).get("ActiveState") in ("active", "activating", "reloading", "deactivating")
    fail = units.get(FAILUNIT, {}).get("ActiveState") == "active"
    if op == "status":
        ufw, ports, restricted = _firewall()
        backup = units.get(BACKUP, {})
        return {"ufw": ufw, "web": len(ports) == 2 and not restricted,
                "fail2ban": "active" if fail else "inactive" if FAILUNIT in units else "missing",
                "waf": _waf_ready(), "backupTimer": units.get(TIMER, {}).get("ActiveState") == "active",
                "backupRunning": running, "backupLast": _last_backup(),
                "backupFailed": backup.get("ActiveState") == "failed" or
                                (not running and backup.get("Result", "success") not in ("", "success"))}
    if op == "backupNow":
        if BACKUP not in units:
            raise ProvisionError("Install the Cloud Core live backup service on this host.")
        if running:
            raise ProvisionError("A live backup is already running.")
        _run(SYSTEMCTL, "--no-ask-password", "--no-block", "start", BACKUP)
        return {"queued": True}
    if FAILUNIT not in units:
        raise ProvisionError("Install Fail2ban on this host.")
    if fail != (op == "reloadFail2ban"):
        raise ProvisionError("Fail2ban status changed. Refresh and try again.")
    _run(FAILCLIENT, "-t")
    if fail:
        _run(FAILCLIENT, "reload")
    else:
        _run(SYSTEMCTL, "--no-ask-password", "start", FAILUNIT)
    if _services().get(FAILUNIT, {}).get("ActiveState") != "active":
        raise ProvisionError("Fail2ban is not active. Check the server journal.")
    return {"fail2ban": "active"}


def manage(payload):
    try:
        return _manage(payload)
    except (OSError, subprocess.SubprocessError):
        raise ProvisionError("Host operation unavailable. Verify packages, permissions and services.") from None
