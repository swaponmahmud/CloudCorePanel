"""Local Git snapshots and an optional, read-only Docker inventory."""
import json
import subprocess
import re
import sys
import os
from pathlib import Path


def run(argv, cwd, env, allow_empty=False):
    result = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=5, check=False)
    if result.returncode != 0 and not allow_empty:
        raise ValueError('Local tool unavailable or insufficient permissions.')
    return result.stdout if not result.returncode else b''


def docker():
    cli = os.getenv('CCP_DOCKER') or (r'C:\Program Files\Docker\Docker\resources\bin\docker.exe'
                                    if os.name == 'nt' else '/usr/bin/docker')
    if not Path(cli).is_file():
        return {'available': False, 'items': [], 'message': 'Docker CLI is not installed on this host.'}
    endpoint = 'npipe:////./pipe/docker_engine' if os.name == 'nt' else 'unix:///var/run/docker.sock'
    try:
        env = {k: v for k, v in os.environ.items() if not k.startswith('DOCKER_')}
        raw = run([cli, '--host', endpoint, 'ps', '-a', '--format', '{{json .}}'],
                  Path(cli).parent, env)
        fields = ['ID', 'Names', 'Image', 'Status', 'Ports', 'State']
        rows = [json.loads(row) for row in raw.splitlines()[:500]]
        return {'available': True, 'items': [{k: str(r.get(k, ''))[:380] for k in fields} for r in rows]}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {'available': False, 'items': [], 'message': 'Local Docker engine is offline or inaccessible.'}


def git(data):
    cli = os.getenv('CCP_GIT') or (r'C:\Program Files\Git\cmd\git.exe' if os.name == 'nt' else '/usr/bin/git')
    if not Path(cli).is_file():
        raise ValueError('Install Git or set CCP_GIT to the absolute Git executable path.')
    key = str(data['site'])
    if not re.fullmatch('[1-9][0-9]{0,18}',key):
        raise ValueError('Unknown website.')
    base = Path(data['storage']).resolve()
    repo = base / 'repositories' / key
    if any(p.is_symlink() or p.resolve() != p for p in (repo.parent, repo, repo/'.git', repo/'index.html')):
        raise ValueError('Private Git storage unavailable.')
    env = {k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0')
    cmd = [cli, '-c', 'core.autocrlf=false','-c','core.hooksPath=/dev/null',
           '-c', 'user.name=Cloud Core Panel', '-c', 'user.email=panel@localhost']
    def call(*params):
        return run([*cmd,*params], repo, env)
    if data['action']=='git.commit':
        payload = data['content'].encode('utf-8')
        if len(payload)>524288:
            raise ValueError('The index page exceeds the snapshot limit.')
        repo.mkdir(parents=True, exist_ok=True, mode=0o755)
        if not (repo/'.git').exists():
            call('init','--initial-branch=main','--template=','.')
        (repo/'index.html').write_bytes(payload)
        call('add','--','index.html')
        if not call('diff','--cached','--name-only'):
            raise ValueError('No changes since the last commit.')
        call('commit','-m',data['message'],'--','index.html')
    if not (repo/'.git').is_dir():
        return {'commits':[]}
    log=call('log','-60','--format=%H%x09%ct%x09%s','--','index.html').decode('utf-8')
    rows=[]
    for line in log.splitlines():
        sha, ts, message=line.split('\t',2)
        rows.append({'sha':sha,'ts':int(ts),'message':message})
    if data['action']=='git.read':
        if data['sha'] not in {r['sha'] for r in rows}:
            raise ValueError('Select a revision from the current history.')
        return {'content': call('show', data['sha']+':index.html').decode('utf-8')}
    return {'commits': rows}


if __name__=='__main__':
    try:
        data=json.load(sys.stdin)
        result=docker() if data['action']=='docker.list' else git(data)
        print(json.dumps({'ok':True,'data':result},ensure_ascii=True))
    except (KeyError,OSError,subprocess.SubprocessError,ValueError,TypeError) as exc:
        print(json.dumps({'ok':False,'error':str(exc) if type(exc)==ValueError else 'Local tool unavailable.'}))

