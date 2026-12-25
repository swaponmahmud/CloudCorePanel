"""Virtual FTPS accounts. Called only under the panel agent's management lock."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess


STATE = Path("/var/lib/cloud-core-ftps")
HOMES = Path("/srv/cloud-core-ftps")
UNIT = Path("/etc/systemd/system/cloud-core-ftps.service")
CERT = Path("/etc/ssl/private/cloud-core-ftps.pem")
START = ("/usr/sbin/pure-ftpd -S 2121 -p 42000:42049 -g /run/cloud-core-ftps.pid "
         "-l puredb:/var/lib/cloud-core-ftps/users.pdb -2 /etc/ssl/private/cloud-core-ftps.pem "
         "-Y 3 -E -A -H -R -U 177:077 -u 100 -C 5 -c 24")
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "LANG": "C"}
MAX_USERS = 2000


class ProvisionError(Exception):
    """Only fixed diagnostic messages are exposed to the panel."""


def valid_login(name):
    if not isinstance(name, str) or len(name) > 127 or ".." in name:
        return False
    user, sep, domain = name.partition("@")
    return bool(sep and re.fullmatch(r"[a-z0-9][a-z0-9_.+-]{0,63}", user)
                and not user.endswith(".") and "." in domain
                and not domain.split(".")[-1].isdigit()
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", x)
                        for x in domain.split(".")))


def validate(payload):
    if not isinstance(payload, dict):
        raise ProvisionError("Invalid FTPS request.")
    op = payload.get("op")
    fields = {"op"} if op == "list" else {"op", "name"}
    if op in ("create", "reset"):
        fields.add("password")
        password = payload.get("password")
        if not isinstance(password, str) or not re.fullmatch(r"[!-~]{12,72}", password):
            raise ProvisionError("Use 12-72 printable ASCII characters without spaces.")
    if op not in ("list", "create", "reset", "suspend", "resume") or set(payload) != fields:
        raise ProvisionError("Unsupported FTPS operation.")
    if op != "list" and not valid_login(payload["name"]):
        raise ProvisionError("Use a valid FTPS login up to 127 characters.")


def trusted(path, *, file=False, private=False):
    # Every ancestor must be root-owned and free of symlinks and shared writes.
    for part in [*reversed(path.parents), path]:
        info = part.lstat()
        mode = info.st_mode
        is_file = file and part == path
        kind = stat.S_ISREG(mode) and info.st_nlink == 1 if is_file else stat.S_ISDIR(mode)
        mask = 0o077 if private and part == path else 0o022
        if not kind or info.st_uid != 0 or mode & mask:
            raise ProvisionError("Inspect FTPS directory ownership and permissions. See FTP.md.")


def run(args, secret=None):
    # Never place passwords in command arguments, files, logs or returned errors.
    try:
        result = subprocess.run(
            args, input=((secret + "\n") * 2).encode("ascii") if secret else b"",
            capture_output=True, timeout=12, cwd="/", env=ENV, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ProvisionError("FTPS command unavailable or timed out. Check the host.") from None
    if result.returncode:
        raise ProvisionError("FTPS command failed. Verify Pure-FTPd and the dedicated service.")
    return result.stdout.decode("ascii", "replace") if secret is None else ""


def host():
    import pwd
    if os.geteuid() != 0:
        raise ProvisionError("FTPS requires the installed Ubuntu management helper.")
    trusted(STATE, private=True)
    trusted(HOMES)
    trusted(UNIT, file=True)
    trusted(CERT, file=True, private=True)
    trusted(Path("/usr/sbin/pure-ftpd"), file=True)
    pw = next((Path(p) for p in ("/usr/bin/pure-pw", "/usr/sbin/pure-pw") if Path(p).exists()), None)
    if not pw:
        raise ProvisionError("Install the Pure-FTPd virtual account utility.")
    trusted(pw, file=True)
    details = run(["/usr/bin/systemctl", "--no-pager", "--no-ask-password", "show",
                   "--property=ActiveState,FragmentPath,DropInPaths,NeedDaemonReload,ExecStart", UNIT.name])
    status = dict(line.split("=", 1) for line in details.splitlines() if "=" in line)
    if (status.get("ActiveState") != "active" or status.get("FragmentPath") != str(UNIT)
            or status.get("NeedDaemonReload") != "no" or status.get("DropInPaths")
            or ("argv[]=" + START + " ;") not in status.get("ExecStart", "")
            or "ExecStart=" + START not in UNIT.read_text(encoding="ascii").splitlines()):
        raise ProvisionError("Start the supplied cloud-core-ftps.service with explicit TLS. See FTP.md.")
    account = pwd.getpwnam("ccpftp")
    if account.pw_uid < 100 or not account.pw_gid or account.pw_shell not in ("/usr/sbin/nologin", "/bin/false"):
        raise ProvisionError("Configure the dedicated ccpftp account without shell access.")
    return str(pw), account.pw_uid, account.pw_gid


def digest(path):
    if not os.path.lexists(path):
        return None
    trusted(path, file=True, private=True)
    if not 0 < path.stat().st_size <= 8388608:
        raise ProvisionError("Unexpected FTPS database size. Inspect the host.")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_row(name, row, uid, gid):
    if (not valid_login(name) or not isinstance(row, dict) or type(row.get("enabled")) is not bool
            or not isinstance(row.get("entry"), str) or len(row["entry"]) > 1024
            or not re.fullmatch(r"[ -~]+", row["entry"])):
        raise ProvisionError("Invalid FTPS account data.")
    parts = row["entry"].split(":", 5)
    if (len(parts) < 6 or parts[0] != name or parts[2:4] != [str(uid), str(gid)]
            or parts[5].rstrip(":") != (HOMES / name).as_posix() + "/./"
            or not re.fullmatch(r"\$(?:argon2i[d]?|7|2[aby])\$[^: ]{20,}", parts[1])):
        raise ProvisionError("Unexpected virtual account, password format or home directory.")


def read_state(uid, gid):
    manifest = STATE / "accounts.json"
    version = digest(STATE / "users.pdb")
    if not os.path.lexists(manifest) and version is None:
        return {"version": None, "users": {}}
    trusted(manifest, file=True, private=True)
    if manifest.stat().st_size > 8388608:
        raise ProvisionError("FTPS manifest exceeds its size limit.")
    states = json.loads(manifest.read_text(encoding="ascii"))
    if not isinstance(states, list) or not 1 <= len(states) <= 2:
        raise ProvisionError("Invalid FTPS manifest.")
    for current in states:
        if isinstance(current, dict) and current.get("version") == version:
            users = current["users"]
            if not isinstance(users, dict) or len(users) > MAX_USERS or (version is None and users):
                raise ProvisionError("Invalid FTPS account list.")
            for name, row in users.items():
                check_row(name, row, uid, gid)
            return current
    raise ProvisionError("FTPS files differ from the managed version. Restore the matching pair.")


def write_manifest(stage, states):
    path = stage / "accounts.json"
    with path.open("x", encoding="ascii") as stream:
        json.dump(states, stream, ensure_ascii=True, separators=(",", ":"))
        stream.flush()
        os.fsync(stream.fileno())
    path.chmod(0o600)
    path.replace(STATE / "accounts.json")


def publish(stage, pw, prior, users):
    source, compiled = stage / "enabled.passwd", stage / "users.pdb"
    with source.open("x", encoding="ascii", newline="\n") as stream:
        for row in users.values():
            if row["enabled"]:
                stream.write(row["entry"] + "\n")
    run([pw, "mkdb", str(compiled), "-f", str(source)])
    compiled.chmod(0o600)
    updated = {"version": digest(compiled), "users": users}
    if not updated["version"] or updated["version"] == prior["version"]:
        raise ProvisionError("PureDB returned no FTPS update. Check the host.")
    # A crash between the two replacements leaves the matching state readable.
    write_manifest(stage, [updated, prior])
    compiled.replace(STATE / "users.pdb")
    try:
        write_manifest(stage, [updated])
    except OSError:
        pass  # The new state is live. The next publish will compact the journal.


def check_home(path, uid, gid):
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_gid != gid
            or info.st_mode & 0o077):
        raise ProvisionError("Inspect the private FTPS home on the host.")


def change(payload, prior, pw, uid, gid):
    op, name = payload["op"], payload["name"]
    home = HOMES / name
    users = copy.deepcopy(prior["users"])
    if op == "create":
        if name in users or os.path.lexists(home):
            raise ProvisionError("FTPS login or home already exists. Refresh or inspect the host.")
        if len(users) >= MAX_USERS:
            raise ProvisionError("This FTPS host has reached its account limit.")
    else:
        if name not in users or users[name]["enabled"] != (op != "resume"):
            raise ProvisionError("The FTPS login status changed. Refresh and try again.")
        # Suspension must still work if the home has been moved or is unavailable.
        if op != "suspend":
            check_home(home, uid, gid)

    stage = STATE / (".stage-" + secrets.token_hex(12))
    stage.mkdir(mode=0o700)
    created = False
    try:
        if op in ("create", "reset"):
            new_row = stage / "one.passwd"
            run([pw, "useradd", name, "-f", str(new_row), "-u", str(uid), "-g", str(gid),
                 "-d", home.as_posix()], payload["password"])
            entry = new_row.read_text(encoding="ascii").rstrip("\r\n")
            users[name] = {"entry": entry, "enabled": True}
            check_row(name, users[name], uid, gid)
        else:
            users[name]["enabled"] = op == "resume"
        if op == "create":
            home.mkdir(mode=0o700)
            created = True
            os.chown(home, uid, gid)
            check_home(home, uid, gid)
        publish(stage, pw, prior, users)
        created = False
    finally:
        if created:
            try:
                home.rmdir()  # Only this request's new, empty directory.
            except OSError:
                pass
        try:
            # Only regular intermediates under the new private staging directory.
            for child in stage.iterdir():
                if stat.S_ISREG(child.lstat().st_mode):
                    child.unlink()
            stage.rmdir()
        except OSError:
            pass
    return {"name": name, "enabled": users[name]["enabled"]}


def manage(payload):
    validate(payload)
    try:
        pw, uid, gid = host()
        current = read_state(uid, gid)
        if payload["op"] == "list":
            return {"accounts": [{"name": name, "enabled": row["enabled"]}
                                  for name, row in sorted(current["users"].items())]}
        return change(payload, current, pw, uid, gid)
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        raise ProvisionError("Verify the FTPS service, private data and permissions. See FTP.md.") from None
