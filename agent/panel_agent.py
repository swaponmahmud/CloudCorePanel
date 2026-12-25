#!/usr/bin/python3
"""Cloud Core Panel local Ubuntu adapter. One JSON request on stdin per run."""
import hashlib
import ipaddress
import json
import os
import platform
import re
import runpy
import secrets
import socket
import ssl
import shutil
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path


PROC = Path("/proc")
SYS = Path("/sys")
NGINX_DIR = Path("/etc/nginx/conf.d")
WEB_DIR = Path("/var/www/cloud-core-panel")
INSTALLED = Path("/usr/local/lib/cloud-core-panel/panel_agent.py")
SYSTEMCTL = "/usr/bin/systemctl"
NGINX = "/usr/sbin/nginx"
CERTBOT = "/usr/bin/certbot"
ACME_ROOT = Path("/var/lib/cloud-core-acme")
ACME_CONFIG = Path("/etc/cloud-core-certs")
ACME_WORK = Path("/var/lib/cloud-core-certbot")
ACME_LOGS = Path("/var/lib/cloud-core-certbot-logs")
if not ACME_LOGS.is_dir():
    ACME_LOGS = Path("/var/log/cloud-core-certbot")
RENEW_TIMER = "cloud-core-renew.timer"
AUTO_TIMER = "cloud-core-autossl.timer"
SSL_PUBLIC_IPS = Path("/etc/cloud-core-panel/ssl-public-ips")
DIG = "/usr/bin/dig"
IP = "/usr/sbin/ip"
OPTIONAL_MODULES = {"mail": "ccp_mail.py", "ftp": "ccp_ftp.py", "wordpress": "ccp_wordpress.py",
                    "apps": "ccp_apps.py", "protection": "ccp_protection.py"}
PHP_VERSIONS = ("8.1", "8.2", "8.3", "8.4", "8.5")
PHP_MODES = ("php", "wordpress")
PROXY_MODES = ("node", "python", "go")
FPM_CONFIG = Path("/etc/php")
WAF_DIR = Path("/etc/nginx/ccp-waf")
SITE_LOGS = Path("/var/lib/cloud-core-site-logs")
if not SITE_LOGS.is_dir():
    SITE_LOGS = Path("/var/log/cloud-core-sites")
APP_UNITS = Path("/etc/systemd/system")
RUN_DIR = Path("/run")
RESTARTABLE = ("nginx",) + tuple(f"php{version}-fpm" for version in PHP_VERSIONS)
SERVICES = RESTARTABLE + (
    "apache2", "mariadb", "mysql", "postgresql", "redis-server", "docker", "ssh",
    "fail2ban", "cron", "postfix", "dovecot", "vsftpd", "cloud-core-ftps", "bind9", "named", "cloudflared",
)
MAX_REQUEST = 4096
SAMPLE_SECONDS = 0.25
COMMAND_ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}


class PanelError(Exception):
    """A short error that is suitable for display by the local panel."""


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def command(argv, *, timeout=6):
    # No inherited stdin, shell, dynamic programs, user paths or caller-controlled options.
    try:
        return subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace", check=False, cwd="/", env=COMMAND_ENV, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise PanelError("Host command timed out. Check service status before retrying.") from exc
    except OSError as exc:
        raise PanelError("Required host command is unavailable.") from exc


def network():
    rows = []
    for line in read(PROC / "net/dev").splitlines()[2:]:
        name, _, counts = line.strip().rpartition(":")
        fields = counts.split()
        if not name or "/" in name or len(fields) < 9:
            continue
        try:
            state = read(SYS / "class/net" / name / "operstate").strip()
        except OSError:
            state = "unknown"
        rows.append({"name": name, "state": state,
                     "rxBytes": int(fields[0]), "txBytes": int(fields[8])})
    return rows


def io_sample():
    cpu = [int(n) for n in read(PROC / "stat").splitlines()[0].split()[1:9]]
    # The guest fields already count towards user/nice. Include iowait in idle.
    result = {"ticks": sum(cpu), "idle": cpu[3] + cpu[4], "interfaces": network()}
    for field in ("rxBytes", "txBytes"):
        result[field] = sum(row[field] for row in result["interfaces"] if row["name"] != "lo")
    # Count whole backing devices once. Linux diskstats reports sectors of 512 bytes.
    devices = {device.name for device in (SYS / "block").iterdir()
               if not device.name.startswith(("loop", "ram", "zram", "dm-", "md", "sr"))}
    result["diskReadBytes"] = result["diskWriteBytes"] = 0
    for line in read(PROC / "diskstats").splitlines():
        fields = line.split()
        if len(fields) >= 10 and fields[2] in devices:
            result["diskReadBytes"] += int(fields[5]) * 512
            result["diskWriteBytes"] += int(fields[9]) * 512
    result["timestamp"] = time.monotonic()
    return result


def rates(before, after):
    elapsed = max(0.001, after["timestamp"] - before["timestamp"])
    ticks = after["ticks"] - before["ticks"]
    idle = after["idle"] - before["idle"]
    busy = (ticks - idle) * 100 / ticks if ticks > 0 else 0
    result = {"cpuPercent": round(min(100, max(0, busy)), 1), "interfaces": after["interfaces"]}
    for counter, speed in (("rxBytes", "rxBps"), ("txBytes", "txBps"),
                           ("diskReadBytes", "readBps"), ("diskWriteBytes", "writeBps")):
        result[counter] = after[counter]
        result[speed] = round(max(0, after[counter] - before[counter]) / elapsed)
    return result


def metrics():
    start = io_sample()
    memory = {}
    for line in read(PROC / "meminfo").splitlines():
        key, _, value = line.partition(":")
        if key in {"MemTotal", "MemAvailable", "SwapTotal", "SwapFree"}:
            memory[key] = int(value.split()[0]) * 1024
    disk = shutil.disk_usage("/")
    model = re.search(r"^(?:model name|Hardware)\s*:\s*(.+)$", read(PROC / "cpuinfo"), re.M)
    os_name = platform.freedesktop_os_release().get("PRETTY_NAME", "Linux")
    result = {
        "hostname": platform.node(), "os": os_name, "kernel": platform.release(),
        "architecture": platform.machine(), "cores": os.cpu_count() or 1,
        "cpuModel": model.group(1).strip() if model else platform.machine(),
        "uptimeSeconds": int(float(read(PROC / "uptime").split()[0])),
        "load": list(os.getloadavg()),
        "memoryTotal": memory["MemTotal"],
        "memoryUsed": memory["MemTotal"] - memory["MemAvailable"],
        "swapTotal": memory["SwapTotal"], "swapUsed": memory["SwapTotal"] - memory["SwapFree"],
        "diskUsed": disk.used, "diskTotal": disk.total, "diskFree": disk.free,
    }
    time.sleep(max(0, SAMPLE_SECONDS - (time.monotonic() - start["timestamp"])))
    result.update(rates(start, io_sample()))
    return result


def unescape_mount(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def storage():
    rows = []
    for line in read(PROC / "self/mounts").splitlines():
        device, mount, fs = line.split()[:3]
        if mount != "/" and (not device.startswith("/dev/") or fs in {"squashfs", "iso9660"}):
            continue
        mount = unescape_mount(mount)
        try:
            disk = shutil.disk_usage(mount)
        except OSError:
            continue
        rows.append({"device": unescape_mount(device), "mount": mount, "filesystem": fs,
                     "used": disk.used, "total": disk.total, "free": disk.free})
    return rows


def processes():
    # comm contains the executable name only. Never expose arguments or environments.
    result = command(["/usr/bin/ps", "-eo", "pid=,user:32=,pcpu=,rss=,comm=", "--sort=-pcpu,-rss"])
    if result.returncode:
        raise PanelError("Process list unavailable.")
    rows = []
    for line in result.stdout.splitlines()[:50]:
        fields = line.split(None, 4)
        if len(fields) != 5:
            continue
        pid, user, cpu, rss, name = fields
        rows.append({"pid": int(pid), "user": user, "cpuPercent": float(cpu),
                     "memoryBytes": int(rss) * 1024, "name": name})
    return rows


def services():
    result = command([SYSTEMCTL, "--no-pager", "--no-ask-password", "show",
                      "--property=Id,LoadState,ActiveState,UnitFileState",
                      *(name + ".service" for name in SERVICES)])
    rows = {}
    for block in result.stdout.strip().split("\n\n"):
        entry = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        name = entry.get("Id", "").removesuffix(".service")
        if name not in SERVICES or entry.get("LoadState") == "not-found":
            continue
        rows[name] = {"name": name, "status": entry.get("ActiveState", "unknown"),
                      "enabled": entry.get("UnitFileState") in ("enabled", "enabled-runtime"),
                      "restartable": name in RESTARTABLE}
    if result.returncode and not rows and not result.stdout:
        raise PanelError("systemd service information unavailable.")
    return list(rows.values())


def domain_name(value):
    if not isinstance(value, str) or not 3 <= len(value) <= 253 or not value.isascii():
        raise PanelError("Supply a valid ASCII domain name.")
    parts = value.lower().split(".")
    if len(parts) < 2 or parts[-1].isdigit() or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in parts
    ):
        raise PanelError("Invalid domain name.")
    if len("ccpanel-" + value + ".conf.disabled") > 255:
        raise PanelError("Domain is too long for a managed site.")
    return value.lower()


def runtime_token(domain):
    return hashlib.sha256(domain_name(domain).encode("ascii")).hexdigest()[:16]


def fpm_socket(domain, mode, version):
    return RUN_DIR / f"ccp-php-{runtime_token(domain)}-{mode}-{version}.sock"


def app_socket(domain):
    return RUN_DIR / f"ccp-app-{runtime_token(domain)}" / "app.sock"


def validate_mode(mode, version):
    if ((mode in PHP_MODES and version in PHP_VERSIONS) or
            (mode in ("static", *PROXY_MODES) and version == "")):
        return
    raise PanelError("Invalid site runtime or PHP version.")


def site_root(domain, mode):
    return WEB_DIR / domain / ("wordpress" if mode == "wordpress" else "public")


def site_log(domain):
    return SITE_LOGS / (domain + ".access.log")


def logs_ready(domain):
    try:
        trusted_path(SITE_LOGS)
        path = site_log(domain)
        if os.path.lexists(path):
            trusted_path(path, file=True)
    except (OSError, PanelError):
        return False
    return True


def vhost(domain, *, challenge=False, https=False, mode="static", version="", waf=False, logs=False,
          force=False, www=False, ipv6=False, pending_www=False):
    # Keep the original HTTP-only template byte-compatible with earlier installations.
    validate_mode(mode, version)
    if ((force or www) and not https) or (pending_www and www):
        raise PanelError("Inconsistent website TLS options.")
    names = domain + (" www." + domain if www else "")
    http = "listen 80;" + ("\n    listen [::]:80;" if ipv6 else "")
    listeners = "" if force else http
    if https:
        directory = ACME_CONFIG / "live" / domain
        listeners += ("\n    " if listeners else "") + "listen 443 ssl;"
        if ipv6:
            listeners += "\n    listen [::]:443 ssl;"
        listeners += f"""
    ssl_certificate {directory}/fullchain.pem;
    ssl_certificate_key {directory}/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;"""
    acme = ""
    if challenge or https or pending_www:
        acme = f"""
    location ^~ /.well-known/acme-challenge/ {{
        root {ACME_ROOT};
        default_type text/plain;
        try_files $uri =404;
    }}"""
    header = "Static files only" if mode == "static" and not waf else (
        f"Runtime {mode} {version or '-'} {'waf' if waf else 'plain'}")
    include = f"\n    include {WAF_DIR / (domain + '.rules')};" if waf else ""
    if logs:
        include += f"\n    access_log {site_log(domain)} combined;"
    index = "index.php index.html" if mode in PHP_MODES else "index.html"
    locations = r"""    location ~* \.(php[0-9]*|phtml|phar|cgi|pl|py|sh|sql|env|bak|ini|log)(/|$) { deny all; }
    location / { try_files $uri $uri/ =404; }"""
    if mode in PHP_MODES:
        fallback = "/index.php?$args" if mode == "wordpress" else "=404"
        locations = fr"""    location ~* /(?:wp-config\.php|composer\.(?:json|lock)|php\.ini)(?:$|[./~]) {{ deny all; }}
    location ~* ^/(?:wp-content/(?:uploads|cache|upgrade)|uploads)/.*\.(?:php|phtml|phar) {{ deny all; }}
    location ~ \.php$ {{
        try_files $uri =404;
        include /etc/nginx/fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_param HTTP_PROXY "";
        fastcgi_pass unix:{fpm_socket(domain, mode, version)};
    }}
    location ~* \.(php[0-9]*|phtml|phar|cgi|pl|py|sh|sql|env|bak|ini|log)([./~]|$) {{ deny all; }}
    location / {{ try_files $uri $uri/ {fallback}; }}"""
    elif mode in PROXY_MODES:
        locations = f"""    location / {{
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
        proxy_set_header Forwarded "";
        proxy_set_header Connection "";
        proxy_pass http://unix:{app_socket(domain)};
    }}"""
    config = fr"""# Managed by Cloud Core Panel. {header}.
server {{
    {listeners}
    server_name {names};
    root {site_root(domain, mode)};
    index {index};
    disable_symlinks on;
    autoindex off;
    add_header X-Content-Type-Options nosniff always;{include}{acme}
    location ~ /\. {{ deny all; }}
{locations}
}}
"""
    # Redirect only once TLS is ready. Keep the root-controlled webroot reachable
    # without a redirect on HTTP. Do not reflect the client's Host header.
    if force:
        config += f"""server {{
    {http}
    server_name {names};{acme}
    location / {{ return 301 https://{domain}$request_uri; }}
}}
"""
    # During an expansion do not advertise the alias on the old TLS certificate.
    if pending_www:
        config += f"""server {{
    {http}
    server_name www.{domain};{acme}
    location / {{ return 404; }}
}}
"""
    return config


def config_path(domain, enabled):
    suffix = ".conf" if enabled else ".conf.disabled"
    return NGINX_DIR / ("ccpanel-" + domain + suffix)


def site_info(domain, enabled, mode="static"):
    return {"domain": domain, "root": str(site_root(domain, mode)), "enabled": enabled, "mode": mode}


def recognize_config(path, domain):
    # A marker alone never authorizes a write. Regenerate and compare every directive.
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 8192:
        return None
    text = read(path)
    match = re.match(r"^# Managed by Cloud Core Panel\. Runtime ([a-z]+) (-|8\.[1-5]) (waf|plain)\.\n", text)
    mode, version, protection = match.groups() if match else ("static", "-", "plain")
    https = "\n    listen 443 ssl;" in text
    options = {"mode": mode, "version": "" if version == "-" else version, "waf": protection == "waf",
               "logs": f"\n    access_log {site_log(domain)} combined;" in text,
               "https": https, "challenge": not https and "\n    location ^~ /.well-known/" in text,
               "force": "location / { return 301 https://" in text, "ipv6": "\n    listen [::]:80;" in text,
               "www": f"\n    server_name {domain} www.{domain};" in text,
               "pending_www": f"\n    server_name www.{domain};" in text}
    try:
        if text == vhost(domain, **options):
            return options
    except PanelError:
        pass
    return None


def site_configs():
    for path in sorted(NGINX_DIR.glob("ccpanel-*.conf*")):
        match = re.fullmatch(r"ccpanel-(.+)\.conf(\.disabled)?", path.name)
        if not match:
            continue
        try:
            domain = domain_name(match[1])
            config = recognize_config(path, domain)
            if config:
                yield domain, not match[2], config
        except (PanelError, OSError):
            continue

def sites():
    return [site_info(domain, enabled, config["mode"]) for domain, enabled, config in site_configs()]


def trusted_path(path, *, file=False):
    # The web account must not be able to replace privileged code, config or ancestors.
    for part in [*reversed(path.parents), path]:
        info = part.lstat()
        kind = stat.S_ISREG if file and part == path else stat.S_ISDIR
        if info.st_uid != 0 or info.st_mode & 0o022 or not kind(info.st_mode):
            raise PanelError("Expected a root-owned path with restricted write permissions.")


def management_context():
    if os.geteuid() != 0 or Path(__file__).absolute() != INSTALLED or not sys.flags.isolated:
        raise PanelError("Management requires the installed isolated helper.")
    trusted_path(INSTALLED, file=True)
    os.chdir("/")
    os.umask(0o022)


@contextmanager
def management_lock(wait=False):
    import fcntl

    management_context()
    with open("/run/cloud-core-panel.lock", "a", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PanelError("Another management operation is running.") from exc
        yield


def store_operation(payload=None, worker=None):
    management_context()
    path = INSTALLED.parent / "store_jobs.py"
    if not path.is_file() or not Path("/etc/cloud-core-store/enabled").is_file():
        raise PanelError("Install and enable the Ubuntu App Store helper first.")
    trusted_path(path, file=True)
    module = runpy.run_path(str(path))
    try:
        queue = module["linux_queue"](INSTALLED, COMMAND_ENV, trusted_path)
        if worker is not None:
            return queue.work(worker)
        return queue.request(payload)
    except module["QueueError"] as exc:
        raise PanelError(str(exc)) from exc


def check_nginx():
    test = command([NGINX, "-t"])
    if test.returncode or "conflicting server name" in test.stderr:
        raise PanelError("Nginx validation failed. Check the host configuration and duplicate names.")


def run_service(verb, name):
    if name not in RESTARTABLE or verb not in ("restart", "reload"):
        raise PanelError("Service operation not allowed.")
    if name == "nginx":
        check_nginx()
    result = command([SYSTEMCTL, "--no-ask-password", verb, name + ".service"], timeout=12)
    if result.returncode:
        raise PanelError("Service operation failed. Check the systemd journal.")
    return {"name": name, "operation": verb}


def stage_site(domain):
    import pwd

    try:
        account = pwd.getpwnam("ccpanel")
    except KeyError as exc:
        raise PanelError("The dedicated ccpanel account is missing.") from exc
    directory = WEB_DIR / domain
    if os.path.lexists(directory):
        raise PanelError("Site directory already exists. Inspect it on the host.")
    directory.mkdir(mode=0o755)
    public = directory / "public"
    public.mkdir(mode=0o755)
    index = public / "index.html"
    with index.open("x", encoding="utf-8") as stream:
        stream.write(f"<!doctype html><meta charset=utf-8><title>{domain}</title>"
                     f"<h1>{domain}</h1><p>Hosted on Cloud Core Panel.</p>\n")
    # Hand over only the static web content. The parent remains root-owned.
    os.chown(index, account.pw_uid, account.pw_gid)
    os.chown(public, account.pw_uid, account.pw_gid)
    with config_path(domain, False).open("x", encoding="ascii") as stream:
        stream.write(vhost(domain, logs=logs_ready(domain)))


def change_site(action, domain):
    trusted_path(NGINX_DIR)
    trusted_path(WEB_DIR)
    enable = action != "site.disable"
    previous, desired = config_path(domain, not enable), config_path(domain, enable)
    if os.path.lexists(desired):
        raise PanelError("Target configuration already exists.")
    if action == "site.create":
        if os.path.lexists(previous):
            raise PanelError("A disabled config already exists. Enable it instead.")
        stage_site(domain)
    if not os.path.lexists(previous):
        raise PanelError("Managed site was not found.")
    trusted_path(previous, file=True)
    config = recognize_config(previous, domain)
    if not config:
        raise PanelError("This site configuration was changed outside the panel.")
    if enable:
        trusted_path(WEB_DIR / domain)
        check_site_root(domain, config["mode"])
        if config["waf"]:
            trusted_path(WAF_DIR / (domain + ".rules"), file=True)
        if config["logs"] and not logs_ready(domain):
            raise PanelError("Check ownership of the site's access log.")
    activated = start_proxy(domain, config["mode"]) if enable and config["mode"] in PROXY_MODES else None
    try:
        previous.rename(desired)
        run_service("reload", "nginx")
    except Exception as exc:
        # Preserve user content. New sites stay disabled on reload/validation failure.
        if not os.path.lexists(previous):
            desired.rename(previous)
        if activated:
            rollback_proxy(activated)
        if isinstance(exc, PanelError):
            raise PanelError(f"{exc} Previous config restored. Verify running state.") from exc
        raise
    result = site_info(domain, enable, config["mode"])
    if not enable and config["mode"] in PROXY_MODES:
        retire_proxy(domain, config["mode"], result)
    return result


def optional_module(action, payload):
    # The isolated interpreter loads only a fixed, locally installed root-owned file.
    path = INSTALLED.parent / OPTIONAL_MODULES[action]
    if not path.is_file():
        raise PanelError("Install the optional Ubuntu provisioning helper first.")
    trusted_path(path, file=True)
    module = runpy.run_path(str(path))
    try:
        return module["manage"](payload)
    except module["ProvisionError"] as exc:
        raise PanelError(str(exc)) from exc


def tls_requirements():
    for path in (ACME_ROOT, ACME_CONFIG, ACME_WORK, ACME_LOGS):
        trusted_path(path)
    trusted_path(Path(CERTBOT), file=True)
    if not os.access(CERTBOT, os.X_OK):
        raise PanelError("Install the Ubuntu Certbot executable.")


def tls_expiry(domain):
    chain = ACME_CONFIG / "live" / domain / "fullchain.pem"
    if not chain.is_file():
        return None
    result = command(["/usr/bin/openssl", "x509", "-in", str(chain), "-noout", "-enddate"])
    if not result.returncode and result.stdout.startswith("notAfter="):
        try:
            return int(ssl.cert_time_to_seconds(result.stdout.strip().split("=", 1)[1]))
        except ValueError:
            pass
    return None


def tls_row(domain, enabled):
    settings = recognize_config(config_path(domain, enabled), domain)
    https = bool(settings and settings["https"])
    return {"domain": domain, "enabled": enabled, "https": https,
            "www": bool(settings and settings["www"]), "force": bool(settings and settings["force"]),
            "expires": tls_expiry(domain) if https else None}


def replace_config(path, text):
    temp = path.with_name(".ccpanel-" + secrets.token_hex(12))
    with temp.open("x", encoding="ascii") as stream:
        try:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def check_site_root(domain, mode):
    path = site_root(domain, mode)
    if not os.path.lexists(path) or not stat.S_ISDIR(path.lstat().st_mode):
        raise PanelError("Missing or invalid website document root.")


def enabled_config(domain):
    path = config_path(domain, True)
    if not path.is_file() or os.path.lexists(config_path(domain, False)):
        raise PanelError("Enable a unique panel-managed website before continuing.")
    trusted_path(path, file=True)
    trusted_path(WEB_DIR / domain)
    config = recognize_config(path, domain)
    if not config:
        raise PanelError("The Nginx configuration changed outside the panel.")
    check_site_root(domain, config["mode"])
    return path, config


def runtime_user(domain, create=True):
    import grp
    import pwd

    user = "ccs" + runtime_token(domain)
    home = WEB_DIR / domain
    trusted_path(home)
    shell = "/usr/sbin/nologin"
    try:
        account = pwd.getpwnam(user)
    except KeyError as exc:
        if not create:
            raise PanelError("Prepare this website's service account first.") from exc
        binary = "/usr/sbin/useradd"
        trusted_path(Path(binary), file=True)
        result = command([binary, "--system", "--user-group", "--no-create-home",
                          "--home-dir", str(home), "--shell", shell, user], timeout=12)
        if result.returncode:
            raise PanelError("Could not create the isolated website account.")
        account = pwd.getpwnam(user)
    if (account.pw_name != user or account.pw_dir != str(home) or account.pw_shell != shell
            or account.pw_uid < 100 or account.pw_gid < 100
            or pwd.getpwuid(account.pw_uid).pw_name != user
            or grp.getgrgid(account.pw_gid).gr_name != user
            or set(os.getgrouplist(user, account.pw_gid)) != {account.pw_gid}):
        raise PanelError("An existing service account has unexpected identity or access.")
    return account


def fpm_paths(version):
    if version not in PHP_VERSIONS:
        raise PanelError("Select an installed PHP-FPM release.")
    binary = Path("/usr/sbin") / ("php-fpm" + version)
    directory = FPM_CONFIG / version / "fpm"
    trusted_path(binary, file=True)
    trusted_path(directory / "pool.d")
    trusted_path(directory / "php-fpm.conf", file=True)
    if not os.access(binary, os.X_OK):
        raise PanelError("The PHP-FPM executable is unavailable.")
    return binary, directory


def installed_fpm():
    versions = []
    for version in PHP_VERSIONS:
        try:
            fpm_paths(version)
        except (OSError, PanelError):
            continue
        versions.append(version)
    return versions


def pool_spec(domain, mode, version):
    token = runtime_token(domain)
    name = f"ccp-{token}-{mode}"
    temp = WEB_DIR / domain / "runtime-tmp"
    root = site_root(domain, mode)
    path = FPM_CONFIG / version / "fpm" / "pool.d" / (name + ".conf")
    return path, f"""; Managed by Cloud Core Panel for {domain}
[{name}]
user = ccs{token}
group = ccs{token}
listen = {fpm_socket(domain, mode, version)}
listen.owner = www-data
listen.group = www-data
listen.mode = 0660
pm = ondemand
pm.max_children = 5
pm.process_idle_timeout = 15s
pm.max_requests = 500
request_terminate_timeout = 120s
clear_env = yes
security.limit_extensions = .php
chdir = {root}
php_admin_value[open_basedir] = {root}:{temp}:/run/mysqld:/etc/ssl/certs:/usr/share/zoneinfo
php_admin_value[session.save_path] = {temp}
php_admin_value[upload_tmp_dir] = {temp}
php_admin_value[sys_temp_dir] = {temp}
php_admin_flag[display_errors] = off
php_admin_flag[log_errors] = on
php_admin_flag[allow_url_include] = off
php_admin_value[cgi.fix_pathinfo] = 0
"""


def check_pool_path(path, expected):
    if not os.path.lexists(path):
        return False
    trusted_path(path, file=True)
    if path.lstat().st_size > 8192 or read(path) != expected:
        raise PanelError("The existing PHP-FPM pool has local changes. Review the host.")
    return True


def reload_pool(version, *, start=False):
    binary, directory = fpm_paths(version)
    if command([str(binary), "-t", "-y", str(directory / "php-fpm.conf")]).returncode:
        raise PanelError("PHP-FPM validation failed. Check the installed pool settings.")
    service = f"php{version}-fpm"
    if command([SYSTEMCTL, "is-active", "--quiet", service + ".service"]).returncode == 0:
        run_service("reload", service)
    elif start and command([SYSTEMCTL, "--no-ask-password", "start", service + ".service"], timeout=12).returncode:
        raise PanelError("Could not start the requested PHP-FPM service.")


def wait_for_fpm(domain, mode, version):
    import pwd

    path = fpm_socket(domain, mode, version)
    web = pwd.getpwnam("www-data")
    for _ in range(40):
        try:
            info = path.lstat()
        except FileNotFoundError:
            time.sleep(0.1)
            continue
        if (stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o660
                and info.st_uid == web.pw_uid and info.st_gid == web.pw_gid):
            return
        raise PanelError("Unexpected permissions on the website's PHP-FPM socket.")
    raise PanelError("PHP-FPM did not create the expected private socket.")


def verify_wordpress(domain, account):
    directory = site_root(domain, "wordpress")
    config = directory / "wp-config.php"
    index = directory / "index.php"
    if not (config.is_file() and index.is_file()):
        raise PanelError("Complete the WordPress installation before enabling it.")
    info = config.lstat()
    if (not stat.S_ISREG(index.lstat().st_mode) or not stat.S_ISREG(info.st_mode)
            or info.st_uid != account.pw_uid or info.st_mode & 0o077):
        raise PanelError("Verify the WordPress config ownership and permissions.")


def ensure_private_temp(domain, account):
    temp = WEB_DIR / domain / "runtime-tmp"
    if not os.path.lexists(temp):
        temp.mkdir(mode=0o700)
        os.chown(temp, account.pw_uid, account.pw_gid, follow_symlinks=False)
    info = temp.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != account.pw_uid or info.st_mode & 0o077:
        raise PanelError("Invalid private temporary directory for this website.")


def ensure_pool(domain, mode, version):
    if version not in installed_fpm():
        raise PanelError("Install the selected PHP-FPM release on this host first.")
    trusted_path(RUN_DIR)
    account = runtime_user(domain)
    if mode == "wordpress":
        verify_wordpress(domain, account)
    ensure_private_temp(domain, account)
    path, content = pool_spec(domain, mode, version)
    created = not check_pool_path(path, content)
    if created:
        if os.path.lexists(fpm_socket(domain, mode, version)):
            raise PanelError("A socket already exists outside this managed pool.")
        replace_config(path, content)
    try:
        reload_pool(version, start=True)
        wait_for_fpm(domain, mode, version)
    except Exception:
        if created:
            discard_pool(domain, mode, version)
        raise
    return created


def discard_pool(domain, mode, version):
    path, content = pool_spec(domain, mode, version)
    if check_pool_path(path, content):
        path.unlink()
        try:
            reload_pool(version)
        except Exception:
            replace_config(path, content)
            raise PanelError("Check the unused PHP-FPM pool on the host.")


def check_app_socket(domain):
    import pwd

    account = runtime_user(domain, create=False)
    web = pwd.getpwnam("www-data")
    path = app_socket(domain)
    trusted_path(RUN_DIR)
    try:
        directory = path.parent.lstat()
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_mode & 0o022
                or directory.st_uid not in (0, account.pw_uid)):
            raise PanelError("Unexpected application socket directory ownership.")
        info = path.lstat()
    except OSError as exc:
        raise PanelError("Start the managed website application first.") from exc
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid not in (0, account.pw_uid)
            or info.st_gid != web.pw_gid or not info.st_mode & 0o020 or info.st_mode & 0o002):
        raise PanelError("Check the application socket ownership and permissions.")
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(0.2)
        client.connect(str(path))


def proxy_unit(domain, mode):
    # Authorize only the complete unit produced by our installed release helper.
    token = runtime_token(domain)
    path = APP_UNITS / f"ccp-app-{token}.service"
    helper = INSTALLED.parent / OPTIONAL_MODULES["apps"]
    if not path.is_file() or not helper.is_file():
        raise PanelError("Install the matching application release first.")
    trusted_path(path, file=True)
    trusted_path(helper, file=True)
    module = runpy.run_path(str(helper))
    expected = module["unit_content"](domain, token, mode)
    if path.lstat().st_size > 16384 or read(path) != expected:
        raise PanelError("Application release type or service settings do not match this site.")
    show = command([SYSTEMCTL, "show", "--property=FragmentPath,DropInPaths,NeedDaemonReload", path.name])
    props = dict(row.split("=", 1) for row in show.stdout.splitlines() if "=" in row)
    if (show.returncode or props.get("FragmentPath") != str(path) or props.get("DropInPaths")
            or props.get("NeedDaemonReload") != "no"):
        raise PanelError("Review the loaded application unit, overrides and daemon reload state.")
    return path.name


def proxy_control(unit, *args):
    if command([SYSTEMCTL, "--no-ask-password", *args, unit], timeout=15).returncode:
        raise PanelError("Application service change failed. Check the systemd journal.")


def rollback_proxy(previous):
    unit, active, enabled = previous
    if not enabled:
        proxy_control(unit, "disable", *([] if active else ["--now"]))
    elif not active:
        proxy_control(unit, "stop")


def start_proxy(domain, mode):
    unit = proxy_unit(domain, mode)
    active = command([SYSTEMCTL, "is-active", "--quiet", unit]).returncode == 0
    enabled = command([SYSTEMCTL, "is-enabled", "--quiet", unit]).returncode == 0
    previous = unit, active, enabled
    try:
        if not (active and enabled):
            proxy_control(unit, "enable", "--now")
        deadline = time.monotonic() + 8
        while True:
            try:
                check_app_socket(domain)
                return previous
            except (OSError, PanelError) as exc:
                if time.monotonic() >= deadline:
                    raise PanelError("Application socket unavailable. Check the service and its permissions.") from exc
                time.sleep(.15)
    except Exception:
        rollback_proxy(previous)
        raise


def retire_proxy(domain, mode, result):
    try:
        proxy_control(proxy_unit(domain, mode), "disable", "--now")
    except (PanelError, OSError, KeyError):
        result["warning"] = "Nginx updated. The previous application service may still be running. Check systemd."


def switch_runtime(domain, path, old, new):
    if new["waf"]:
        trusted_path(WAF_DIR / (domain + ".rules"), file=True)
    if new["logs"] and not logs_ready(domain):
        raise PanelError("Check ownership of the site's access log.")
    mode, version = new["mode"], new["version"]
    previous = read(path)
    desired = vhost(domain, **new)
    old_pool = (old["mode"], old["version"])
    changed = old_pool != (mode, version)
    check_site_root(domain, mode)
    if not (old["waf"] and not new["waf"]):
        check_nginx()
    created = False
    activated = None
    if mode in PHP_MODES and (changed or old["waf"] == new["waf"]):
        created = ensure_pool(domain, mode, version)
    elif mode in PROXY_MODES and (changed or old["waf"] == new["waf"]):
        activated = start_proxy(domain, mode)
    if desired != previous:
        try:
            replace_config(path, desired)
            run_service("reload", "nginx")
        except Exception:
            try:
                replace_config(path, previous)
                run_service("reload", "nginx")
                if created:
                    discard_pool(domain, mode, version)
                if activated:
                    rollback_proxy(activated)
            except Exception as recovery:
                raise PanelError("Runtime rollback needs manual Nginx and PHP-FPM verification.") from recovery
            raise
    result = dict(domain=domain, enabled=True, **new)
    if old_pool[0] in PROXY_MODES and mode not in PROXY_MODES:
        retire_proxy(domain, old_pool[0], result)
    if changed and old_pool[0] in PHP_MODES:
        try:
            discard_pool(domain, *old_pool)
        except (PanelError, OSError):
            result["warning"] = "Site switched. Review the previous PHP-FPM pool on this host."
    return result


def manage_runtime(payload):
    if payload == {"op": "status"}:
        return {"versions": installed_fpm(), "sites": [
            dict(domain=domain, enabled=enabled, **settings)
            for domain, enabled, settings in site_configs()]}
    action = payload.get("op")
    if action == "apply" and set(payload) == {"op", "domain", "mode", "version"}:
        validate_mode(payload["mode"], payload["version"])
    elif action == "waf" and set(payload) == {"op", "domain", "enabled"} and isinstance(payload["enabled"], bool):
        pass
    elif action != "prepare" or set(payload) != {"op", "domain"}:
        raise PanelError("Unsupported runtime request.")
    domain = domain_name(payload["domain"])
    path, old = enabled_config(domain)
    if action == "prepare":
        account = runtime_user(domain)
        return {"domain": domain, "user": account.pw_name, "uid": account.pw_uid, "gid": account.pw_gid}
    if action == "waf":
        new = dict(old, waf=payload["enabled"])
    else:
        new = dict(old, mode=payload["mode"], version=payload["version"], logs=old["logs"] or logs_ready(domain))
    return switch_runtime(domain, path, old, new)


def public_address(value):
    address = ipaddress.ip_address(value)
    if (not address.is_global or address.is_multicast or address.is_reserved or
            getattr(address, "scope_id", None) or getattr(address, "is_site_local", False)):
        raise ValueError("Expected a public IP address.")
    return address


def server_addresses():
    # No external IP lookup or connections to a user-supplied endpoint. NAT
    # deployments may add public ingress IPs in a root-managed, fixed file.
    result = command([IP, "-j", "address", "show", "scope", "global"])
    try:
        interfaces = json.loads(result.stdout)
        if result.returncode or not isinstance(interfaces, list):
            raise ValueError
        addresses = set()
        for interface in interfaces:
            if "UP" not in interface.get("flags", []):
                continue
            for item in interface.get("addr_info", []):
                try:
                    addresses.add(public_address(item["local"]))
                except ValueError:
                    continue
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise PanelError("Cannot check the server addresses. Verify iproute2.") from exc
    if os.path.lexists(SSL_PUBLIC_IPS):
        trusted_path(SSL_PUBLIC_IPS, file=True)
        if SSL_PUBLIC_IPS.stat().st_size > 8192:
            raise PanelError("The Auto SSL public address file is too large.")
        for line in read(SSL_PUBLIC_IPS).splitlines():
            value = line.partition("#")[0].strip()
            if value:
                try:
                    addresses.add(public_address(value))
                except ValueError as exc:
                    raise PanelError("Use one public IP per line in /etc/cloud-core-panel/ssl-public-ips.") from exc
    if not addresses:
        raise PanelError("No public server IP detected. For NAT, configure /etc/cloud-core-panel/ssl-public-ips.")
    return addresses


def matching_dns(domain, addresses):
    # Query both types explicitly even on a host without locally configured IPv6.
    # Passing a trailing dot avoids local search suffixes. An error is not NODATA.
    answers = set()
    for kind in ("A", "AAAA"):
        result = command([DIG, "-r", "+noall", "+comments", "+answer", "+tries=1", "+time=2",
                          "-q", domain + ".", "-t", kind], timeout=5)
        if result.returncode or "status: NOERROR," not in result.stdout:
            raise PanelError(f"DNS lookup for {domain} failed. Check the {kind} record and resolver.")
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) == 5 and fields[2:4] == ["IN", kind]:
                try:
                    answers.add(public_address(fields[4]))
                except ValueError as exc:
                    raise PanelError(f"DNS for {domain} includes a non-public address.") from exc
    if not answers or not answers.issubset(addresses):
        raise PanelError(f"DNS is not ready. Point every A and AAAA record for {domain} to this server.")
    return answers


def configured_names():
    # Look for exact names in loaded non-panel configurations before staging a
    # new host. Each reload still checks nginx -t, including duplicate warnings.
    result = command([NGINX, "-T"])
    if result.returncode or "conflicting server name" in result.stderr:
        raise PanelError("Nginx validation failed. Check the host configuration and duplicate names.")
    text = re.sub(r"#[^\n]*", "", result.stdout)
    return {entry.strip("'\"").lower().rstrip(".")
            for group in re.findall(r"(?:^|[;{}])\s*server_name\s+([^;]+);", text)
            for entry in group.split()}


def tls_names(domain):
    chain = ACME_CONFIG / "live" / domain / "fullchain.pem"
    if not chain.is_file():
        return set()
    info = command(["/usr/bin/openssl", "x509", "-in", str(chain), "-noout", "-ext", "subjectAltName"])
    names = set(re.findall(r"\bdns:([^,\s]+)", info.stdout.lower()))
    if info.returncode or domain not in names or names - {domain, "www." + domain}:
        raise PanelError("Unexpected names in the existing certificate. Check the Certbot lineage.")
    return names


def auto_tls(domain, email, *, www, force, create):
    tls_requirements()
    if os.path.lexists(config_path(domain, False)):
        raise PanelError("Auto SSL cannot enable a disabled website.")
    existing = os.path.lexists(config_path(domain, True))
    if not existing and not create:
        raise PanelError("Enable a managed Nginx website before requesting Auto SSL.")
    if not existing and domain.startswith("www."):
        parent = domain[4:]
        for enabled in (True, False):
            path = config_path(parent, enabled)
            if os.path.lexists(path):
                trusted_path(path, file=True)
                managed = recognize_config(path, parent)
                if not managed or managed["www"] or managed["pending_www"]:
                    raise PanelError("Check the parent site's www alias before creating a separate site.")
    current = enabled_config(domain)[1] if existing else {}
    addresses = server_addresses()
    matched = matching_dns(domain, addresses)
    use_www = current.get("www", False)
    warning = None
    names = configured_names()
    if not existing and domain in names:
        raise PanelError("Another Nginx site already uses this hostname.")
    if use_www:
        matched.update(matching_dns("www." + domain, addresses))
    elif www and not domain.startswith("www."):
        try:
            alias = domain_name("www." + domain)
            if ((alias in names and not current.get("pending_www")) or
                    any(os.path.lexists(config_path(alias, enabled)) for enabled in (True, False))):
                raise PanelError("The www hostname belongs to another Nginx site.")
            matched.update(matching_dns(alias, addresses))
            use_www = True
        except PanelError as exc:
            warning = "The www alias is pending. " + str(exc)
    if not existing:
        tls_names(domain)  # Reject a foreign lineage before publishing a new placeholder.
        change_site("site.create", domain)
    result = issue_tls(domain, email, automatic=True, www=use_www, force=force,
                       ipv6=any(address.version == 6 for address in matched))
    if warning:
        result["warning"] = warning
    return result


def issue_tls(domain, email, *, automatic=False, www=False, force=None, ipv6=False):
    tls_requirements()
    path, config = enabled_config(domain)
    if config["waf"]:
        trusted_path(WAF_DIR / (domain + ".rules"), file=True)
    original = read(path)
    # Neither manual renewal nor a retry may drop an existing SAN or HTTPS
    # listener. A change to an alias in use requires a separate migration.
    www = bool(config["www"] or www)
    force = config["force"] if force is None else force
    ipv6 = config["ipv6"] or ipv6
    alias = "www." + domain
    required = {domain, alias} if www else {domain}
    present = tls_names(domain)
    expiry = tls_expiry(domain) if present else None
    reuse = automatic and expiry and expiry > time.time() and required.issubset(present)
    if not reuse and present - required:
        raise PanelError("The existing certificate also covers www. Review the alias before requesting a change.")
    final = vhost(domain, **dict(config, challenge=False, https=True, pending_www=False,
                                force=force, www=www, ipv6=ipv6))
    response = {"domain": domain, "enabled": True, "https": True, "www": www, "force": force}
    if reuse and final == original:
        return dict(response, expires=expiry)
    check_nginx()
    try:
        if not reuse:
            # Preserve existing HTTPS, PHP, application, redirect and WAF rules
            # throughout validation. ACME always uses the root-owned webroot.
            interim = vhost(domain, **dict(config, challenge=not config["https"], ipv6=ipv6,
                                          pending_www=www and not config["www"]))
            if original != interim:
                replace_config(path, interim)
                run_service("reload", "nginx")
            policy = "--expand" if www and present == {domain} else "--keep-until-expiring"
            args = [CERTBOT, "certonly", "--non-interactive", "--agree-tos",
                    "--config-dir", str(ACME_CONFIG), "--work-dir", str(ACME_WORK),
                    "--logs-dir", str(ACME_LOGS), "--email", email, policy,
                    "--webroot", "-w", str(ACME_ROOT), "--cert-name", domain, "-d", domain]
            if www:
                args.extend(["-d", alias])
            result = command(args, timeout=105)
            expiry = tls_expiry(domain) if not result.returncode else None
            if not expiry or expiry <= time.time() or not required.issubset(tls_names(domain)):
                raise PanelError("Certificate unavailable. Check public DNS, port 80 and the Certbot log.")
        if original != final:
            replace_config(path, final)
        run_service("reload", "nginx")
    except Exception:
        if original != final:
            try:
                replace_config(path, original)
                run_service("reload", "nginx")
            except Exception as recovery:
                raise PanelError("SSL setup failed and the rollback needs manual Nginx verification.") from recovery
        raise
    return dict(response, expires=expiry)


def manage_tls(payload):
    if payload == {"op": "status"}:
        try:
            tls_requirements()
            ready = True
        except (OSError, PanelError):
            ready = False
        timer = command([SYSTEMCTL, "is-active", "--quiet", RENEW_TIMER]).returncode == 0
        auto_timer = command([SYSTEMCTL, "is-active", "--quiet", AUTO_TIMER]).returncode == 0
        renewal_failed = command([SYSTEMCTL, "is-failed", "--quiet", "cloud-core-renew.service"]).returncode == 0
        return {"ready": ready, "timer": timer, "autoTimer": auto_timer, "renewalFailed": renewal_failed,
                "sites": [tls_row(row["domain"], row["enabled"]) for row in sites()]}
    if payload.get("op") == "auto":
        if (set(payload) != {"op", "domain", "email", "www", "force", "create"} or
                not all(isinstance(payload[key], bool) for key in ("www", "force", "create"))):
            raise PanelError("Invalid Auto SSL options.")
    elif payload.get("op") != "issue" or set(payload) != {"op", "domain", "email"}:
        raise PanelError("Unsupported certificate request.")
    domain = domain_name(payload["domain"])
    email = payload["email"]
    if (not isinstance(email, str) or len(email) > 254 or
            not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", email)):
        raise PanelError("Enter a valid certificate contact email.")
    domain_name(email.split("@")[1])
    if payload["op"] == "auto":
        return auto_tls(domain, email, www=payload["www"], force=payload["force"], create=payload["create"])
    return issue_tls(domain, email)


READERS = {"metrics": metrics, "services": services, "processes": processes,
           "storage": storage, "network": network, "sites": sites}
WRITERS = {"service.restart": "name", "nginx.reload": None,
           **dict.fromkeys(OPTIONAL_MODULES, "payload"),
           "ssl": "payload", "store": "payload", "runtime": "payload",
           "site.create": "domain", "site.enable": "domain", "site.disable": "domain"}


def dispatch(request, manage=False):
    if not isinstance(request, dict) or not isinstance(request.get("action"), str):
        raise PanelError("Expected an action.")
    action = request["action"]
    if not manage:
        if action not in READERS or set(request) != {"action"}:
            raise PanelError("Unsupported read-only request.")
        return READERS[action]()
    if action not in WRITERS:
        raise PanelError("Unsupported management request.")
    field = WRITERS[action]
    expected = {"action", field} if field else {"action"}
    if set(request) != expected:
        raise PanelError("Invalid management parameters.")
    if field == "domain":
        domain = domain_name(request[field])
    if field == "name" and request[field] not in RESTARTABLE:
        raise PanelError("Service restart not allowed.")
    if field == "payload" and not isinstance(request[field], dict):
        raise PanelError("Expected a management payload.")
    if (action not in ("store", "mail", "ftp") and
            os.path.lexists("/etc/cloud-core-panel/private-web-only")):
        raise PanelError("Public web management is paused. Another service owns the web ports or the Nginx configuration needs review.")
    if action == "store":
        # Status and job polling must remain available while the worker holds the host lock.
        return store_operation(payload=request[field])
    with management_lock():
        if action in OPTIONAL_MODULES:
            return optional_module(action, request["payload"])
        if action == "ssl":
            return manage_tls(request["payload"])
        if action == "runtime":
            return manage_runtime(request["payload"])
        if action == "service.restart":
            return run_service("restart", request["name"])
        if action == "nginx.reload":
            return run_service("reload", "nginx")
        return change_site(action, domain)


def handle(raw, args):
    try:
        if len(raw) > MAX_REQUEST or args not in ([], ["--manage"]):
            raise PanelError("Invalid invocation or request too large.")
        request = json.loads(raw.decode("utf-8"))
        if sys.platform != "linux":
            raise PanelError("This helper requires Linux.")
        return {"ok": True, "data": dispatch(request, bool(args))}
    except PanelError as exc:
        return {"ok": False, "error": str(exc)}
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        return {"ok": False, "error": "Invalid JSON request."}
    except (OSError, ValueError, KeyError, IndexError):
        return {"ok": False, "error": "Host operation unavailable. Verify installation and permissions."}


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--store-job" and re.fullmatch("[0-9a-f]{32}", sys.argv[2]):
        with management_lock(wait=True):
            sys.exit(0 if store_operation(worker=sys.argv[2]) else 1)
    response = handle(sys.stdin.buffer.read(MAX_REQUEST + 1), sys.argv[1:])
    print(json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":")))
    sys.exit(0 if response["ok"] else 1)
