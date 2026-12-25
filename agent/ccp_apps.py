"""Deploy a finite application bundle to an isolated, per-site systemd service."""
import hashlib
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import time
import zipfile
from pathlib import Path

WEB = Path('/var/www/cloud-core-panel')
UNITS = Path('/etc/systemd/system')
DATA = Path('/var/lib/cloud-core-panel')
ENTRIES = {'node':'server.js', 'python':'wsgi.py', 'go':'app'}
MAX_ARCHIVE = 32 * 1024 * 1024
MAX_UNPACKED = 96 * 1024 * 1024


class ProvisionError(Exception):
    pass


def validate(data):
    if (not isinstance(data, dict) or set(data) != {'op','domain','mode','token'} or
            data['op'] != 'install' or not all(isinstance(x, str) for x in data.values()) or
            not re.fullmatch('[a-f0-9]{32}', data['token']) or data['mode'] not in ENTRIES):
        raise ProvisionError('Invalid release request.')
    domain = data['domain']
    if (len(domain) > 180 or '.' not in domain or domain.split('.')[-1].isdigit() or
            not all(re.fullmatch('[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', p) for p in domain.split('.'))):
        raise ProvisionError('Invalid host name.')
    return domain, data['mode'], hashlib.sha256(domain.encode('ascii')).hexdigest()[:16]


def trusted(path, file=False):
    for part in [*reversed(path.parents), path]:
        info = part.lstat()
        kind = stat.S_ISREG if file and part == path else stat.S_ISDIR
        if not kind(info.st_mode) or info.st_uid or info.st_mode & 0o022:
            raise ProvisionError('Check ownership of the application service paths.')


def unpack(stream, dest, mode, group):
    """The destination is a fresh root-owned directory inaccessible to application writers."""
    total = 0
    with zipfile.ZipFile(stream) as archive:
        if len(archive.infolist()) > 5000:
            raise ProvisionError('A release can contain at most 5,000 entries.')
        for member in archive.infolist():
            name = member.filename
            parts = name.rstrip('/').split('/')
            filetype = stat.S_IFMT(member.external_attr >> 16)
            if (member.flag_bits & 1 or len(parts) > 32 or len(name) > 512 or
                    name != member.orig_filename or any(p in ('','.','..') or
                    not re.fullmatch(r'[A-Za-z0-9_@+.,() $~-]{1,155}', p) for p in parts) or
                    filetype not in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG) or
                    member.compress_type not in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)):
                raise ProvisionError('Unsafe or unsupported ZIP entry.')
            target = dest.joinpath(*parts)
            total += member.file_size
            if total > MAX_UNPACKED:
                raise ProvisionError('Expanded application limit is 96 MiB.')
            if member.is_dir():
                target.mkdir(exist_ok=True,parents=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as src, target.open('xb') as dst:
                shutil.copyfileobj(src,dst,65536)
            if target.stat().st_size != member.file_size:
                raise ProvisionError('Incomplete ZIP entry.')
            os.chmod(target,0o750 if mode=='go' and name=='app' else 0o640)
            os.chown(target,0,group)
    for folder, _, _ in os.walk(dest,topdown=False):
        os.chown(folder,0,group)
        os.chmod(folder,0o750)
    entry = dest/ENTRIES[mode]
    if not entry.is_file() or not entry.stat().st_size:
        raise ProvisionError('Include '+ENTRIES[mode]+' at the ZIP root.')
    if mode=='go':
        with entry.open('rb') as f:
            if f.read(4)!=b'\x7fELF':
                raise ProvisionError('Build app as a Linux executable first.')


def unit_content(domain, key, mode):
    user = 'ccs'+key
    root = (WEB/domain/'application').as_posix()
    sock = '/run/ccp-app-'+key+'/app.sock'
    launch = {'node':'/usr/bin/node server.js',
              'python':'/usr/bin/gunicorn --workers 2 --umask 7 --bind unix:'+sock+' wsgi:application',
              'go':root+'/app'}[mode]
    return f"""# Cloud Core application {domain} {mode}
[Unit]
Description=Cloud Core website {domain}
After=network.target

[Service]
Type=simple
User={user}
Group=www-data
SupplementaryGroups={user}
WorkingDirectory={root}
RuntimeDirectory=ccp-app-{key}
RuntimeDirectoryMode=0750
Environment=CCP_SOCKET={sock}
Environment=NODE_ENV=production PYTHONDONTWRITEBYTECODE=1
ExecStart={launch}
UMask=0007
Restart=on-failure
RestartSec=4
TimeoutStopSec=6
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictNamespaces=yes
LockPersonality=yes
CapabilityBoundingSet=
InaccessiblePaths=-/var/lib/cloud-core-panel -/etc/cloud-core-certs -/etc/cloud-core-panel -/var/backups/cloud-core-panel
TemporaryFileSystem=/var/www:ro /run:ro
BindReadOnlyPaths={root}
BindReadOnlyPaths=-/run/systemd/resolve/stub-resolv.conf -/run/systemd/resolve/resolv.conf
BindPaths=/run/ccp-app-{key}
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
TasksMax=128
MemoryMax=512M

[Install]
WantedBy=multi-user.target
"""


def ctl(*args):
    p = subprocess.run(['/usr/bin/systemctl','--no-ask-password',*args],env={'PATH':'/usr/bin:/bin','LANG':'C'},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,timeout=12)
    if p.returncode:
        raise ProvisionError('Service change failed. Inspect the application journal on the host.')


def write_unit(path, text):
    tmp=UNITS/('.ccp-'+secrets.token_hex(16))
    try:
        with tmp.open('x',encoding='ascii') as f:
            f.write(text)
        os.chmod(tmp,0o644)
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def healthy(key, uid, gid):
    path=Path('/run/ccp-app-'+key+'/app.sock')
    for _ in range(50):
        try:
            info=path.lstat()
            if (stat.S_ISSOCK(info.st_mode) and info.st_uid==uid and info.st_gid==gid
                    and info.st_mode & 0o020 and not info.st_mode & 0o002):
                with socket.socket(socket.AF_UNIX) as s:
                    s.settimeout(.3)
                    s.connect(str(path))
                    return
        except OSError:
            pass
        time.sleep(.15)
    raise ProvisionError('Application did not open CCP_SOCKET. Review the service journal.')


def install(data):
    import grp
    import pwd
    domain, mode, key = validate(data)
    home = WEB/domain
    trusted(home)
    trusted(UNITS)
    trusted(DATA.parent)
    trusted(Path('/usr/bin/systemctl'), True)
    if mode!='go':
        trusted(Path('/usr/bin/node' if mode=='node' else '/usr/bin/gunicorn'),True)
    user = pwd.getpwnam('ccs'+key)
    if (user.pw_dir!=str(home) or user.pw_shell!='/usr/sbin/nologin' or min(user.pw_uid,user.pw_gid)<100
            or grp.getgrgid(user.pw_gid).gr_name != user.pw_name):
        raise ProvisionError('Prepare the dedicated website account first.')
    web=pwd.getpwnam('www-data')
    panel=pwd.getpwnam('ccpanel')
    if not stat.S_ISDIR(DATA.lstat().st_mode) or DATA.lstat().st_uid!=panel.pw_uid or DATA.lstat().st_mode & 0o077:
        raise ProvisionError('Unexpected panel data directory.')
    service='ccp-app-'+key+'.service'
    unit=UNITS/service
    current=home/'application'
    old=None
    if os.path.lexists(unit):
        trusted(unit,True)
        old=unit.read_text(encoding='ascii')
        if old not in [unit_content(domain,key,m) for m in ENTRIES]:
            raise ProvisionError('Service changed outside the panel.')
        trusted(current)
    elif os.path.lexists(current):
        raise ProvisionError('An unmanaged release exists. Inspect the site first.')
    stage=home/('.release-'+secrets.token_hex(12))
    stage.mkdir(mode=0o700)
    previous=home/('.previous-'+secrets.token_hex(12))
    try:
        path=DATA/('release-'+data['token']+'.zip')
        with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
            meta=os.fstat(stream.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid!=panel.pw_uid or meta.st_nlink!=1 or
                    meta.st_mode & 0o077 or not 0<meta.st_size<=MAX_ARCHIVE):
                raise ProvisionError('Invalid release archive.')
            unpack(stream,stage,mode,user.pw_gid)
        if old is not None:
            current.rename(previous)
        try:
            stage.rename(current)
            write_unit(unit,unit_content(domain,key,mode))
            ctl('daemon-reload')
            ctl('restart',service)
            healthy(key,user.pw_uid,web.pw_gid)
            ctl('enable',service)
        except Exception as exc:
            try:
                if not stage.exists():
                    current.rename(stage)
                if old is not None:
                    previous.rename(current)
                    write_unit(unit,old)
                    ctl('daemon-reload')
                    ctl('restart',service)
                else:
                    if unit.exists():
                        ctl('disable','--now',service)
                        unit.unlink()
                        ctl('daemon-reload')
            except Exception as rollback:
                raise ProvisionError('Review the release directory and service. Rollback needs attention.') from rollback
            raise ProvisionError('Release failed. Previous files restored. Check the entry point, dependencies and CCP_SOCKET.') from exc
        if old is not None:
            shutil.rmtree(previous)
        return {'domain':domain,'service':service,'mode':mode}
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def manage(payload):
    try:
        return install(payload)
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError,zipfile.BadZipFile) as exc:
        raise ProvisionError('Check the release ZIP, systemd and application dependencies on Ubuntu.') from exc
