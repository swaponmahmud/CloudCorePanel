"""Optional Ubuntu virtual mailboxes. Called only by the locked panel agent."""
import os
import re
import secrets
import stat
import subprocess
from pathlib import Path

ACCOUNTS = Path("/etc/cloud-core-mail/accounts")
HOME = Path("/srv/ccp-vmail")
HEADER = "# Cloud Core Panel mail v1\n"
DOVEADM = "/usr/bin/doveadm"
DOVECONF = "/usr/bin/doveconf"
POSTCONF = "/usr/sbin/postconf"
MAX_USERS = 5000
MAX_BYTES = 4 * 1024 * 1024
HASH = re.compile(r"\$argon2id\$v=19\$m=65536,t=4,p=1\$[A-Za-z0-9+/]{22}\$[A-Za-z0-9+/]{43}")


class ProvisionError(Exception):
    """Sanitized errors for the administrator."""


def _command(*argv):
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
                                cwd="/", timeout=3)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ProvisionError("Mail server tools unavailable. Check Postfix and Dovecot.") from exc
    if result.returncode:
        raise ProvisionError("Check the Postfix and Dovecot services and configuration.")
    return result.stdout.decode("utf-8", "replace").strip()


def _valid_domain(name):
    labels = name.split(".")
    return (len(labels) > 1 and len(name) <= 252 and not labels[-1].isdigit() and
            all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p) for p in labels))


def _address(email):
    if isinstance(email, str) and len(email) <= 254:
        local, _, domain = email.partition("@")
        if (_valid_domain(domain) and ".." not in local and not local.endswith(".")
                and re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", local)):
            return local, domain
    raise ProvisionError("Use a lowercase mailbox name without plus tags or consecutive dots.")


def _preflight():
    import grp
    import pwd

    for path in (Path("/"), Path("/etc"), ACCOUNTS.parent, HOME.parent):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ProvisionError("Mail configuration needs trusted root-owned directories.")
    owner = pwd.getpwnam("ccpvmail")
    readers = grp.getgrnam("dovecot").gr_gid
    maildir = HOME.lstat()
    if (owner.pw_uid < 1000 or owner.pw_gid < 1000 or owner.pw_shell not in
            ("/usr/sbin/nologin", "/sbin/nologin", "/bin/false") or
            not stat.S_ISDIR(maildir.st_mode) or maildir.st_uid != owner.pw_uid or
            maildir.st_gid != owner.pw_gid or stat.S_IMODE(maildir.st_mode) != 0o700):
        raise ProvisionError("Check the dedicated ccpvmail user and private mail directory.")
    directory = ACCOUNTS.parent.lstat()
    info = ACCOUNTS.lstat()
    if (stat.S_IMODE(directory.st_mode) != 0o750 or directory.st_gid != readers or
            stat.S_IMODE(info.st_mode) != 0o640 or info.st_uid != 0 or info.st_gid != readers
            or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES):
        raise ProvisionError("Check ownership, permissions and size of the mail account file.")
    for service in ("postfix.service", "dovecot.service"):
        _command("/usr/bin/systemctl", "is-active", "--quiet", service)
    if not _command("/usr/sbin/dovecot", "--version").startswith("2.3."):
        raise ProvisionError("The mailbox adapter requires Dovecot 2.3.")
    conf = _command(DOVECONF, "-n")
    for db in ("userdb", "passdb"):
        blocks = re.findall(r"(?ms)^ *" + db + r" *\{(.*?)^ *\}", conf)
        if (len(blocks) != 1 or not re.search(r"(?m)^\s*driver = passwd-file\s*$", blocks[0])
                or not re.search(r"(?m)^\s*args = (?:username_format=%u )?" +
                                 re.escape(str(ACCOUNTS)) + r"\s*$", blocks[0])):
            raise ProvisionError("Use only the dedicated userdb and passdb from MAIL.md.")
    if (_command(DOVECONF, "-h", "ssl") != "required"
            or not re.fullmatch(r"0(?: ?B)?", _command(DOVECONF, "-h", "auth_cache_size"))
            or "ARGON2ID" not in _command(DOVEADM, "pw", "-l").split()):
        raise ProvisionError("Require TLS, disable Dovecot auth caching and enable Argon2id.")
    domains = sorted(set(re.split(r"[,\s]+", _command(POSTCONF, "-h", "virtual_mailbox_domains").lower())))
    if len(domains) > 500 or not all(_valid_domain(d) for d in domains):
        raise ProvisionError("List 1–500 literal virtual mailbox domains in Postfix.")
    if (_command(POSTCONF, "-h", "virtual_transport") != "lmtp:unix:private/dovecot-lmtp"
            or "reject_unverified_recipient" not in re.split(
                r"[,\s]+", _command(POSTCONF, "-h", "smtpd_recipient_restrictions"))):
        raise ProvisionError("Configure Postfix for Dovecot LMTP and recipient verification.")
    return owner.pw_uid, owner.pw_gid, readers, domains


def _line(email, digest, uid, gid):
    local, domain = _address(email)
    password = "{ARGON2ID}" + digest if digest is not None else "*"
    flag = "" if digest is not None else "nologin=y"
    return f"{email}:{password}:{uid}:{gid}::{HOME}/{domain}/{local}::{flag}\n"


def _parse(raw, uid, gid):
    error = ProvisionError("Unrecognized mail account file. Check its format and ownership.")
    if not raw.startswith(HEADER):
        raise error
    users = {}
    for line in raw[len(HEADER):].splitlines(keepends=True):
        fields = line.split(":")
        if len(fields) != 8 or len(users) >= MAX_USERS or fields[0] in users:
            raise error
        email, secret = fields[:2]
        digest = None if secret == "*" else secret.removeprefix("{ARGON2ID}")
        if (digest is not None and not HASH.fullmatch(digest)) or line != _line(email, digest, uid, gid):
            raise error
        users[email] = digest
    return users


def _save(raw, data, readers):
    # Exclusive creation on the same filesystem. Only root can edit this directory.
    staged = ACCOUNTS.with_name(".new-" + secrets.token_hex(16))
    fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
            os.fchown(fp.fileno(), 0, readers)
            os.fchmod(fp.fileno(), 0o640)
            # Passwd-file readers may compare modification times at second granularity.
            previous = int(ACCOUNTS.stat().st_mtime)
            if int(staged.stat().st_mtime) <= previous:
                os.utime(staged, (previous + 1, previous + 1))
            os.fsync(fp.fileno())
        if ACCOUNTS.read_bytes() != raw:
            raise ProvisionError("Mail accounts changed during the update. Refresh and try again.")
        os.replace(staged, ACCOUNTS)
    finally:
        staged.unlink(missing_ok=True)


def _dispatch(payload):
    op = payload.get("op") if isinstance(payload, dict) else None
    if op not in ("status", "create", "suspend", "resume", "reset"):
        raise ProvisionError("Unknown mail operation.")
    fields = {"op"} if op == "status" else {"op", "email"}
    if op in ("create", "reset", "resume"):
        fields.add("digest")
        if not isinstance(payload.get("digest"), str) or not HASH.fullmatch(payload["digest"]):
            raise ProvisionError("Invalid mailbox password hash.")
    if set(payload) != fields:
        raise ProvisionError("Invalid mail operation parameters.")
    if op != "status":
        email = payload["email"]
        _, domain = _address(email)
    uid, gid, readers, domains = _preflight()
    raw = ACCOUNTS.read_bytes()
    users = _parse(raw.decode("ascii"), uid, gid)
    if op == "status":
        return {"domains": domains, "accounts": [
            {"email": name, "enabled": users[name] is not None} for name in sorted(users)
        ]}
    if op != "suspend" and domain not in domains:
        raise ProvisionError("This domain is not enabled in Postfix.")
    if op == "create":
        if email in users:
            raise ProvisionError("This mailbox already exists.")
        if len(users) >= MAX_USERS:
            raise ProvisionError("The mailbox limit has been reached.")
    elif email not in users or ((users[email] is None) != (op == "resume")):
        raise ProvisionError("Mailbox state changed. Refresh and try again.")
    users[email] = payload.get("digest")
    data = (HEADER + "".join(_line(name, value, uid, gid) for name, value in users.items())).encode("ascii")
    if len(data) > MAX_BYTES:
        raise ProvisionError("The mailbox file has reached its size limit.")
    _save(raw, data, readers)
    warning = ""
    if op in ("suspend", "reset"):
        try:
            _command(DOVEADM, "kick", email)
        except ProvisionError:
            warning = "Saved. Check active Dovecot sessions on the host. Disconnect was not confirmed."
    return {"email": email, "enabled": users[email] is not None, "warning": warning}


def manage(payload):
    try:
        return _dispatch(payload)
    except (KeyError, UnicodeError, OSError) as exc:
        raise ProvisionError("Check the dedicated mail account file and system user in MAIL.md.") from exc

