"""Offline checks only. No packages, OS users, systemd units or DB servers are touched."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'deploy' / 'install-ubuntu.sh'
TEXT = SCRIPT.read_text(encoding='utf-8')


def block(tag):
    match = re.search(r"<<'?" + tag + r"'?\n(.*?)\n" + tag + r"\n", TEXT, re.S)
    if not match:
        raise AssertionError('No installer block ' + tag)
    return match.group(1)


def php(code, stdin='', data=None, args=()):
    env = {k: v for k, v in os.environ.items() if not k.startswith('CCP_')}
    if data:
        env['CCP_DATA'] = str(data)
    return subprocess.run(['php', *args, '-r', code], input=stdin, capture_output=True, check=True,
                          timeout=15, cwd=ROOT, env=env, text=True, encoding='utf-8').stdout


class Installer(unittest.TestCase):
    @unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'Bash requires a POSIX test host')
    def test_bash(self):
        for args in (['-n', str(SCRIPT)], [str(SCRIPT), '--help']):
            subprocess.run(['bash', *args], capture_output=True, check=True, timeout=10)
        for args in (['--dry-run', '--install'], ['--admin-file', 'relative'], ['--unknown']):
            result = subprocess.run(['bash', str(SCRIPT), *args], capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)

    def test_database_permissions(self):
        mode=TEXT.index("chmod 0644 /etc/mysql/mariadb.conf.d/99-cloud-core.cnf")
        self.assertLess(mode,TEXT.index("systemctl enable --now mariadb.service"))
        self.assertIn('install -d -o root -g root -m 0700 /var/backups/cloud-core-panel',TEXT)
        self.assertIn('umask 022; apt-get -y',TEXT)

    def test_preflight(self):
        dry = TEXT.index('if [[ $action == --dry-run ]]')
        for guard in ('ubuntu:22.04', 'ubuntu:24.04', 'trusted "$source_dir"', 'unused "$panel"',
                      'getent passwd', '/www/server/', 'ss -H -ltn', 'stat -c', '400|600'):
            self.assertIn(guard, TEXT[:dry])
        first_write = TEXT.index('exec 9>/run/cloud-core-installer.lock')
        self.assertLess(dry, first_write)
        self.assertIn('exit 0', TEXT[dry:first_write])
        self.assertIn('trap cleanup EXIT', TEXT)
        self.assertIn('apt-get -s --no-install-recommends --no-remove', TEXT)
        self.assertNotIn('--allow-unauthenticated', TEXT)
        self.assertIn('visudo -cf', TEXT)
        self.assertIn('printf \'%s\\n\' \'ccpanel ALL=(root) NOPASSWD: /usr/bin/python3 -I /usr/local/lib/cloud-core-panel/panel_agent.py --manage\'', TEXT)
        self.assertEqual(TEXT.count('NOPASSWD'), 1)
        self.assertLess(TEXT.index('panel_auth("setup"'), TEXT.index('systemctl enable --now "php'))
        self.assertLess(TEXT.index('nginx -t'), TEXT.index('systemctl enable --now "php'))
        self.assertIn('install -d -o ccpanel -g ccpanel -m 0700 "$data"', TEXT)

    def test_loopback(self):
        nginx = block('NGINX')
        self.assertEqual(re.findall(r'listen (.*?208[78]) ', nginx), ['127.0.0.1:2087', '127.0.0.1:2088'])
        self.assertIn('if ($host != 127.0.0.1)', nginx)
        self.assertIn('if ($host != localhost)', nginx)
        self.assertIn('SCRIPT_FILENAME /opt/cloud-core-panel/index.php;', nginx)
        self.assertEqual(nginx.count('location / { return 404; }'), 2)
        self.assertIn('index|url', nginx)
        self.assertIn('client_max_body_size 34m;', nginx)
        self.assertIn('fastcgi_read_timeout 390s;', nginx)
        for tag, user in (('FPM', 'ccpanel'), ('PMAFPM', 'ccpma')):
            fpm = block(tag)
            self.assertIn('user = ' + user, fpm)
            self.assertIn('listen.owner = ccpweb', fpm)
            self.assertIn('listen.mode = 0600', fpm)
            self.assertIn('fastcgi_pass unix:' + re.search('listen = (.*)', fpm)[1], nginx)
        self.assertNotIn('CCP_MYSQL', block('PMAFPM'))
        self.assertIn('env[CCP_PHPMYADMIN_URL] = "http://localhost:2088/"', block('FPM'))

    def test_coexistence(self):
        self.assertNotIn('unused /etc/nginx/sites-enabled/*', TEXT)
        self.assertNotIn('listen 80 ', block('NGINX'))
        self.assertNotIn('listen 443 ', block('NGINX'))
        self.assertIn('!had_default && !had_nginx', TEXT)
        self.assertIn('BindReadOnlyPaths=$config/pma:/etc/phpmyadmin', TEXT)
        self.assertNotIn('> /etc/phpmyadmin/', TEXT)
        self.assertNotIn('> "$phpdir/', TEXT)
        self.assertIn('Dpkg::Options::=--force-confold', TEXT)
        self.assertIn('db_unit=mysql.service', TEXT)
        self.assertIn('if [[ $db == new ]]; then', TEXT)
        self.assertIn('@@global.partial_revokes', TEXT)
        self.assertIn('if (( users && !shared_users ));', TEXT)
        self.assertIn('if (( db_ready )); then', TEXT)
        self.assertIn('Existing data left alone.', TEXT)
        self.assertNotIn('DROP USER', TEXT)

    @unittest.skipUnless(os.name == 'posix' and shutil.which('bash'), 'Needs Bash')
    def test_existing_host_matrix(self):
        # Exercise the same read-only planner with synthetic package and listener data.
        planner = TEXT[TEXT.index('listeners=$(ss -H -ltnp)'):TEXT.index('if [[ $action == --dry-run ]]')]
        planner = planner.replace('/etc/', '/fixture-no-paths/etc/').replace('/usr/sbin/', '/fixture-no-paths/usr/sbin/')
        planner = planner.replace('/run/mysqld/mysqld.sock', '/fixture-no-paths/db.sock')
        setup = '''
set -eu -o pipefail
VERSION_ID=24.04 php=8.3 users=1 shared_users=0 store=1 apps=1 socket=/fixture-no-paths/db.sock
say() { echo "$*"; }
fail() { echo "$*" >&2; exit 1; }
installed() { [[ " $pkgs " == *" $1 "* ]]; }
has_data() { return 1; }
systemctl() { [[ $active == yes ]]; }
ss() { printf '%s\\n' "$ports"; }
'''
        def detect(packages, ports='', active='yes'):
            env = dict(os.environ, pkgs=packages, ports=ports, active=active)
            return subprocess.run(['bash', '-c', setup+planner], env=env, capture_output=True, text=True, timeout=5)
        for pkgs, ports, active, expected in [
            ('', '', 'no', 'Web: new | Database: new'),
            ('nginx nginx-common mysql-server', '0.0.0.0:80 users:(("nginx",pid=1))\n127.0.0.1:3306 mysql', 'yes', 'Web: reuse | Database: mysql'),
            ('nginx nginx-common phpmyadmin mariadb-server', ':::443 users:(("nginx",pid=1))', 'yes', 'Web: reuse | Database: mariadb'),
            ('nginx nginx-common', '', 'no', 'Web: private | Database: new'),
            ('apache2', '0.0.0.0:80 users:(("apache2",pid=1))', 'yes', 'Web: private | Database: new'),
            ('', '127.0.0.1:3306 some-service', 'yes', 'Web: new | Database: external')
        ]:
            with self.subTest(expected=expected):
                result = detect(pkgs, ports, active)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
                if 'Database: mysql' in expected or 'Database: external' in expected:
                    self.assertNotIn('mariadb-server', result.stdout)
                    self.assertIn('App users=0', result.stdout)
        occupied = detect('nginx', '127.0.0.1:2087 something')
        self.assertNotEqual(occupied.returncode, 0)
        self.assertIn('occupied', occupied.stderr)

    def test_database(self):
        self.assertIn('skip-networking', block('MYSQL'))
        self.assertIn('mysql:unix_socket=$socket;charset=utf8mb4', block('FPM'))
        self.assertIn('socket=/run/mysqld/mysqld.sock', TEXT)
        grants = [line for line in TEXT.splitlines() if line.startswith('GRANT ')]
        self.assertEqual(len(grants), 3)
        self.assertEqual(grants[0], "GRANT CREATE USER ON *.* TO 'ccp_service'@'localhost';")
        for line in grants[1:]:
            self.assertIn(r" ON `ccp\_%`.* TO 'ccp_service'@'localhost'", line)
        self.assertIn('WITH GRANT OPTION', grants[1])
        self.assertNotIn('WITH GRANT OPTION', grants[2])
        cfg = json.loads(php(block('PMA') + '\necho json_encode($cfg);'))
        self.assertFalse(cfg['AllowArbitraryServer'])
        self.assertFalse(cfg['Servers']['1']['AllowRoot'])
        self.assertFalse(cfg['Servers']['1']['AllowNoPassword'])
        self.assertEqual(cfg['Servers']['1']['auth_type'], 'cookie')

    def test_renewal_backup(self):
        for kind in ('live-backup', 'renew', 'autossl'):
            for suffix in ('timer', 'service'):
                self.assertTrue((ROOT / 'deploy' / f'cloud-core-{kind}.{suffix}').is_file())
            self.assertIn('cloud-core-' + kind + '.timer', TEXT[TEXT.index('timers=('):])
        self.assertIn('systemctl enable --now "${timers[@]}"', TEXT)
        self.assertIn('cloud-core-web.service "${timers[@]}"', TEXT)
        self.assertIn('/var/lib/cloud-core-certbot-logs', TEXT)
        self.assertIn('/var/lib/cloud-core-site-logs', TEXT)
        self.assertIn('cloud-core-panel-backup.timer', TEXT)
        self.assertIn('OnCalendar=*-*-* *:00/15:00', block('TIMER'))
        self.assertIn('$panel/backup-worker.php --due', TEXT)

    def test_autossl_worker(self):
        def unit(name):
            return (ROOT / 'deploy' / ('cloud-core-autossl.' + name)).read_text(encoding='utf-8')
        service, timer = unit('service'), unit('timer')
        self.assertTrue((ROOT / 'auto-ssl-worker.php').is_file())
        for word in ('required=', 'release=', 'for path in "$panel"/{index.php'):
            self.assertIn('auto-ssl-worker.php', TEXT[TEXT.index(word):].splitlines()[0])
        for word in ('User=ccpanel', 'Group=ccpanel', 'UMask=0077', 'TimeoutStartSec=15min',
                     'ConditionPathExists=/var/lib/cloud-core-panel/panel.sqlite',
                     'Environment=CCP_DATA=/var/lib/cloud-core-panel', 'Environment=CCP_MANAGE=1',
                     'Environment=CCP_PYTHON=/usr/bin/python3', 'Type=oneshot',
                     'ExecStart=/usr/bin/php /opt/cloud-core-panel/auto-ssl-worker.php --due'):
            self.assertIn(word, service.splitlines())
        self.assertNotIn('CCP_MYSQL', service)
        self.assertNotIn('NoNewPrivileges=true', service)
        self.assertIn('ExecStart=/usr/bin/php$php $panel/auto-ssl-worker.php --due', TEXT)
        for word in ('OnBootSec=45s', 'OnUnitInactiveSec=60s', 'AccuracySec=5s',
                     'Unit=cloud-core-autossl.service', 'WantedBy=timers.target'):
            self.assertIn(word, timer.splitlines())
        self.assertEqual(TEXT.count('deploy/cloud-core-{autossl,renew,live-backup}.{service,timer}'), 3)
        self.assertIn('runuser -u ccpanel -- env -i CCP_DATA="$data" CCP_MANAGE=1', TEXT)
        self.assertIn('panel_agent("ssl", ["payload"=>["op"=>"status"]])', TEXT)
        # Avoid caching a spurious missing timer alert during initial health checks.
        self.assertLess(TEXT.index('systemctl enable --now "${timers[@]}"'),
                        TEXT.index('systemctl start cloud-core-autossl.service'))
        self.assertNotIn('--agree-tos', TEXT + service + timer)

    def test_autossl_dependencies(self):
        self.assertIn('certbot bind9-dnsutils iproute2', TEXT)
        self.assertIn('-x /usr/bin/dig && -x /usr/sbin/ip', TEXT)
        self.assertIn('install -d -o root -g root -m 0755 /var/lib/cloud-core-acme', TEXT)
        self.assertIn('runuser -u www-data -- test -x /var/lib/cloud-core-acme/.well-known/acme-challenge', TEXT)
        self.assertIn('listen [::]:80 default_server;', block('PUBLIC'))
        self.assertIn('listen [::]:443 ssl default_server;', block('PUBLIC'))
        self.assertIn('/proc/sys/net/ipv6/conf/all/disable_ipv6', TEXT)
        self.assertIn(r"sed -i '/^    listen \[::\]:/d'", TEXT)

    def test_renewal_status(self):
        unit = (ROOT / 'deploy' / 'cloud-core-renew.service').read_text(encoding='utf-8')
        hook = (ROOT / 'deploy' / 'renew-nginx').read_text(encoding='utf-8')
        lock = '/usr/bin/flock -w 180 /run/cloud-core-panel.lock '
        self.assertIn('ExecStart=' + lock + '/usr/bin/certbot renew', unit)
        self.assertIn('ExecStartPost=' + lock + '/usr/local/lib/cloud-core-panel/renew-nginx --pending', unit)
        self.assertIn('--deploy-hook /usr/local/lib/cloud-core-panel/renew-nginx', unit)
        self.assertIn('--pending) [ -e "$pending" ] || exit 0', hook)
        self.assertLess(hook.index('/usr/sbin/nginx -t'), hook.index('reload nginx.service'))
        self.assertLess(hook.index('reload nginx.service'), hook.index('rm -f -- "$pending"'))

    @unittest.skipUnless(os.name == 'posix' and shutil.which('sh'), 'Shell hook needs a POSIX test host')
    def test_renewal_reload_retry(self):
        hook = (ROOT / 'deploy' / 'renew-nginx').read_text(encoding='utf-8')
        hook = (hook.replace('/var/lib/cloud-core-certbot/', './')
                .replace('/usr/sbin/nginx -t', 'echo validate; test "$FAIL" != validate')
                .replace('/usr/bin/systemctl --no-ask-password reload nginx.service',
                         'echo reload; test "$FAIL" != reload'))
        for forbidden in ('/usr/sbin/nginx', 'systemctl', '/var/lib/'):
            self.assertNotIn(forbidden, hook)
        with tempfile.TemporaryDirectory() as temp:
            def run(*args, fail=''):
                reply = subprocess.run(['sh', '-c', hook, 'renew-nginx', *args], cwd=temp, timeout=5,
                                       env={'FAIL': fail}, capture_output=True, text=True)
                self.assertEqual(reply.returncode == 0, not fail, reply.stderr)
                return reply.stdout.splitlines()
            self.assertEqual(run('--pending'), [])
            self.assertEqual(run(fail='validate'), ['validate'])
            self.assertEqual(run('--pending', fail='reload'), ['validate', 'reload'])
            self.assertEqual(run('--pending'), ['validate', 'reload'])
            self.assertEqual(run('--pending'), [])
            self.assertEqual(run(), ['validate', 'reload'])
            self.assertEqual(run('--pending'), [])

    def test_admin_bootstrap(self):
        command = re.search(r'CCP_DATA="\$data" "/usr/bin/php\$php" -r \'\n(.*?)\n\'', TEXT, re.S)[1]
        command = command.replace('/opt/cloud-core-panel/modules/core.php', 'modules/core.php')
        self.assertIn('panel_auth("setup"', command)
        password = secrets.token_hex(8)
        # On Windows, a chmod(0700) directory can exclude the restricted test token.
        folder = Path(tempfile.gettempdir()).resolve() / ('ccp-install-' + secrets.token_hex(12))
        folder.mkdir(mode=0o755 if os.name == 'nt' else 0o700)
        try:
            php(command, 'fixtureadmin\n' + password + '\n', folder)
            output = php('require "modules/core.php"; $a=panel_admin(); '
                         'echo json_encode([$a["username"],password_verify(trim(fgets(STDIN)),$a["password"])]);',
                         password + '\n', folder)
            self.assertEqual(json.loads(output), ['fixtureadmin', True])
            with self.assertRaises(subprocess.CalledProcessError):
                php(command, 'replacement\n' + password + '\n', folder)
        finally:
            if folder.resolve() == folder and folder.parent == Path(tempfile.gettempdir()).resolve():
                shutil.rmtree(folder)

    def test_php81_upload_limit(self):
        code = ('require "modules/files.php"; $method=new ReflectionMethod("PanelFiles","uploadLimit"); '
                'echo $method->invoke(null);')
        args = ['-d', 'disable_functions=ini_parse_quantity', '-d', 'upload_max_filesize=3M',
                '-d', 'post_max_size=34M', '-d', 'file_uploads=1']
        self.assertEqual(php(code, args=args), str(3 * 1024 * 1024))


if __name__ == '__main__':
    unittest.main()
