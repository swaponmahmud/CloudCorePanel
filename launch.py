"""Start the local, loopback-only control panel. Closing this console stops the server."""
import html
import http.client
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import webbrowser

ROOT = Path(__file__).resolve().parent
HOST = '127.0.0.1'


def runtime(env):
    php = env.get('CCP_PHP') or shutil.which('php')
    if not php:
        herd = Path.home() / '.config/herd-lite/bin/php.exe'
        if herd.is_file():
            php = str(herd)
    if not php:
        raise RuntimeError('Set CCP_PHP to the path of a configured PHP executable.')
    check = 'exit(PHP_VERSION_ID>=80200 && extension_loaded("pdo_sqlite") && extension_loaded("zip") && function_exists("proc_open") ? 0 : 1);'
    if subprocess.run([php, '-r', check], env=env, cwd=ROOT, timeout=12).returncode:
        raise RuntimeError('Use PHP 8.2+ with PDO SQLite, ZipArchive and proc_open enabled.')
    return php


def verify(port):
    client = http.client.HTTPConnection(HOST, port, timeout=2)
    try:
        client.request('GET', '/')
        res = client.getresponse()
        page = html.unescape(res.read(32768).decode('utf-8',errors='replace'))
        if res.status != 200 or 'assets/mark.svg' not in page or 'data-boot=' not in page:
            raise RuntimeError('The web server could not load the panel. Check CCP_DATA and choose a free port.')
    finally:
        client.close()


def main():
    env = dict(os.environ, CCP_PYTHON=sys.executable)
    if not env.get('CCP_DATA'):
        env['CCP_DATA'] = str(Path(os.environ.get('LOCALAPPDATA', Path.home()/'.local/share')) / 'CloudCorePanel')
    php = runtime(env)
    port = int(env.get('CCP_PORT','2087'))
    if not 1024 <= port <= 65535:
        raise RuntimeError('Choose a port between 1024 and 65535.')
    url = f'http://{HOST}:{port}/'
    print('Cloud Core Panel\nPrivate data directory:',env['CCP_DATA'],flush=True)
    args=[php,'-d','upload_max_filesize=8M','-d','post_max_size=10M','-d','memory_limit=192M',
          '-d','display_errors=0','-S',f'{HOST}:{port}',str(ROOT/'router.php')]
    with socket.socket() as probe:
        try:
            probe.bind((HOST, port))
        except OSError:
            raise RuntimeError(f'Port {port} is in use or blocked. Stop the earlier instance or change CCP_PORT.')
    process=subprocess.Popen(args,cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(40):
            if process.poll() is not None:
                raise RuntimeError('The PHP server could not start. Check the selected PHP binary and port.')
            try:
                verify(port)
                break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError('PHP did not start listening in time.')
        print('Ready at', url,flush=True)
        if '--check' in sys.argv:
            return
        print('Keep this window open. Press Ctrl+C to stop.',flush=True)
        if '--no-browser' not in sys.argv:
            webbrowser.open(url)
        process.wait()
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Stopped.')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print('Cloud Core Panel:',exc,file=sys.stderr)
        sys.exit(1)
