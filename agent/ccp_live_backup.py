"""Scheduled, host-only recovery copies for managed web roots and local MariaDB."""
import datetime
from contextlib import closing
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile

OUTPUT=Path('/var/backups/cloud-core-panel')
WEB=Path('/var/www/cloud-core-panel')
SQL=Path('/var/lib/cloud-core-panel/panel.sqlite')
ENV={'PATH':'/usr/bin:/bin','LANG':'C','HOME':'/nonexistent'}
STAMP=r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}'
DB=r'ccp_[a-z][a-z0-9_]{0,59}'
MAX_ITEMS=2000


def inventory():
    # Invoked as the unprivileged panel owner. Never open a service-controlled SQLite file as root.
    with closing(sqlite3.connect(SQL.as_uri()+'?mode=ro',uri=True,timeout=4)) as conn:
        conn.execute('PRAGMA trusted_schema=OFF')
        conn.execute('PRAGMA query_only=ON')
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosting_items'").fetchone():
            return []
        return conn.execute("SELECT kind,name,db_token FROM hosting_items WHERE kind IN ('websites','mysql_databases') LIMIT 2001").fetchall()


def checked(records):
    if not isinstance(records,list) or len(records)>MAX_ITEMS:
        raise ValueError('Unexpected inventory size.')
    sites,schemas=[],{}
    for kind,name,token in records:
        if (kind=='websites' and len(name)<=180 and '.' in name and not name.split('.')[-1].isdigit() and
                all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',p) for p in name.split('.'))):
            sites.append(name)
        elif kind=='mysql_databases' and re.fullmatch(DB,name) and re.fullmatch(r'[0-9a-f]{32}',token):
            schemas[name]='_ccp_owner_'+token
        else:
            raise ValueError('Review the hosting inventory.')
    return sorted(set(sites)),schemas


def safe_directory(path):
    for item in [*reversed(path.parents),path]:
        detail=item.lstat()
        if not stat.S_ISDIR(detail.st_mode) or detail.st_uid or detail.st_mode & 0o022:
            raise ValueError('Expected a root-owned directory.')


def web_archive(root,target):
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError('Unsafe web root.')
    with tarfile.open(target,'x:gz',compresslevel=3) as dest:
        for current,folders,files,fd in os.fwalk(root,follow_symlinks=False):
            relative=Path(current).relative_to(root)
            for child in folders:
                if not stat.S_ISDIR(os.stat(child,dir_fd=fd,follow_symlinks=False).st_mode):
                    raise ValueError('Site backups cannot follow symbolic links.')
                info=tarfile.TarInfo((relative/child).as_posix())
                info.type=tarfile.DIRTYPE
                info.mode=0o750
                dest.addfile(info)
            for file in files:
                before=os.stat(file,dir_fd=fd,follow_symlinks=False)
                if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1:
                    raise ValueError('Cannot back up links, devices or sockets.')
                with os.fdopen(os.open(file,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd),'rb') as src:
                    meta=os.fstat(src.fileno())
                    if not os.path.samestat(meta,before) or meta.st_nlink!=1:
                        raise ValueError('File changed during backup.')
                    info=tarfile.TarInfo((relative/file).as_posix())
                    info.size=meta.st_size
                    info.mode=meta.st_mode & 0o777
                    info.mtime=int(meta.st_mtime)
                    dest.addfile(info,src)


def dump_database(schema,marker,target):
    if not re.fullmatch(DB,schema) or not re.fullmatch('_ccp_owner_[a-f0-9]{32}',marker):
        raise ValueError('Invalid database.')
    options=['--no-defaults','--protocol=socket','--socket=/run/mysqld/mysqld.sock','--user=root']
    query=("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_TYPE='BASE TABLE' AND "
           f"TABLE_SCHEMA='{schema}' AND TABLE_NAME='{marker}'")
    mysql = not Path('/usr/bin/mariadb').is_file()
    client = '/usr/bin/mysql' if mysql else '/usr/bin/mariadb'
    dump = ['/usr/bin/mysqldump', *options, '--set-gtid-purged=OFF'] if mysql else ['/usr/bin/mariadb-dump', *options]
    result=subprocess.run([client,*options,'-N','-B','-e',query],env=ENV,
                          stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=15)
    if result.stdout.strip()!=b'1':
        raise ValueError('No matching database marker.')
    with target.open('xb') as f:
        subprocess.run([*dump,'--single-transaction','--quick','--hex-blob',
                        '--routines','--events','--triggers','--databases',schema],
                       stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.DEVNULL,env=ENV,check=True,timeout=1800)
        if f.tell()<100:
            raise ValueError('Empty database dump.')


def copies():
    return sorted((f for f in OUTPUT.iterdir() if re.fullmatch(STAMP,f.name)
                  and not f.is_symlink() and f.is_dir() and (f/'manifest.json').is_file()),reverse=True)


def main():
    import pwd
    os.umask(0o077)
    panel=pwd.getpwnam('ccpanel')
    if os.geteuid()!=0 or panel.pw_uid<100 or not sys.flags.isolated:
        raise ValueError('Use the installed timer.')
    safe_directory(OUTPUT.parent)
    OUTPUT.mkdir(exist_ok=True,mode=0o700)
    safe_directory(OUTPUT)
    if OUTPUT.lstat().st_mode & 0o077:
        raise ValueError('Backup destination must be private.')
    result=subprocess.run(['/usr/bin/python3','-I','-B',__file__,'--inventory'],env=ENV,
                          user=panel.pw_uid,group=panel.pw_gid,extra_groups=[],cwd='/',
                          stdin=subprocess.DEVNULL,capture_output=True,timeout=20,check=True)
    sites,schemas=checked(json.loads(result.stdout))
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ-')+secrets.token_hex(4)
    stage=OUTPUT/('.tmp-'+stamp)
    stage.mkdir(mode=0o700)
    try:
        names=[]
        for domain in sites:
            home=WEB/domain
            if not os.path.lexists(home):
                continue
            safe_directory(home)
            for name in ('public','wordpress','application'):
                if os.path.lexists(home/name):
                    filename=domain+'-'+name+'.tar.gz'
                    web_archive(home/name,stage/filename)
                    names.append(filename)
        for schema,marker in schemas.items():
            filename=schema+'.sql'
            dump_database(schema,marker,stage/filename)
            names.append(filename)
        if not names:
            print('No managed live data to back up.')
            return
        (stage/'manifest.json').write_text(json.dumps({'snapshot':stamp,'files':names},indent=2),encoding='utf-8')
        stage.rename(OUTPUT/stamp)
        for old in copies()[7:]:
            safe_directory(old)
            shutil.rmtree(old)
        print('Completed',stamp,len(names),'files.')
    finally:
        if stage.exists():
            shutil.rmtree(stage)


if __name__=='__main__':
    if sys.argv[1:]==['--inventory'] and os.geteuid()!=0:
        print(json.dumps(inventory()))
    elif sys.argv[1:]==[]:
        main()
    else:
        raise SystemExit(2)
