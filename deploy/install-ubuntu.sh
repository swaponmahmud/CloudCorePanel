#!/usr/bin/env bash
# Fresh Ubuntu hosts only. The default action validates and prints a plan.
set +x
set -Eeuo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin LC_ALL=C
unset CDPATH ENV BASH_ENV
unset username password again login db_secret
usage() {
    cat <<'USAGE'
Cloud Core Panel • Ubuntu Server 22.04 / 24.04
  sudo bash deploy/install-ubuntu.sh [--dry-run | --install] [--app-users] [--store] [--apps] [--admin-file PATH]
  --dry-run    Check the host and list proposed changes. This is the default.
  --install    Install on a fresh host and create a panel administrator.
  --app-users  Permit application-user creation for MySQL and WordPress.
  --store      Enable signed Ubuntu packages through the panel App Store.
  --apps       Include the distribution's Node.js, Gunicorn and Python venv packages.
  --admin-file Use a root-only absolute file containing username and password on separate lines.
USAGE
}
fail() { printf 'Cloud Core Panel — %s\n' "$1" >&2; exit 1; }
say() { printf '%s\n' "$1"; }
action= users=0 store=0 apps=0 credentials=
while (($#)); do
    case "$1" in
        --install|--dry-run) [[ -z "$action" ]] || fail 'Choose one installation mode.'; action=$1 ;;
        --app-users) users=1 ;;
        --store) store=1 ;;
        --apps) apps=1 ;;
        --admin-file)
            (($# > 1)) && [[ "$2" == /* && -z "$credentials" ]] || fail 'Supply one absolute credential-file path.'
            credentials=$2
            shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail 'Unknown argument. See --help.' ;;
    esac
    shift
done
action=${action:---dry-run}
[[ $EUID == 0 ]] || fail 'Use sudo for the complete host checks.'
[[ $(uname -s) == Linux && -f /etc/os-release && -d /run/systemd/system ]] || fail 'Use Ubuntu Server with a running systemd.'
# shellcheck disable=SC1091
. /etc/os-release
case "$ID:$VERSION_ID" in
    ubuntu:22.04) php=8.1 ;;
    ubuntu:24.04) php=8.3 ;;
    *) fail 'Only Ubuntu Server 22.04 and 24.04 are supported.' ;;
esac

source_dir=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
panel=/opt/cloud-core-panel
helpers=/usr/local/lib/cloud-core-panel
data=/var/lib/cloud-core-panel
config=/etc/cloud-core-panel
units=/etc/systemd/system
policy=/usr/sbin/policy-rc.d
socket=/run/mysqld/mysqld.sock
phpdir=/etc/php/$php/fpm/pool.d
for tool in apt-get dpkg-query systemctl ss python3 openssl runuser getent stat install flock debconf-set-selections; do
    command -v "$tool" >/dev/null || fail "Missing prerequisite: $tool"
done
[[ -x /usr/bin/python3 ]] || fail 'Install the Ubuntu python3 package.'
# The agent and its parent directories must be protected against replacement.
trusted() {
    local p=$1 mode
    while :; do
        [[ ! -L $p ]] || fail "Symbolic link in a privileged path: $p"
        if [[ -e $p ]]; then
            mode=$(stat -c '%a' -- "$p")
            [[ $(stat -c '%u' -- "$p") == 0 && $mode =~ [0145][0145]$ ]] || fail "Expected root ownership and no group or other writes at $p"
        fi
        [[ $p == / ]] && break
        p=$(dirname -- "$p")
    done
}
unused() {
    local p
    for p in "$@"; do
        [[ ! -e $p && ! -L $p ]] || fail "Existing path detected. Inspect the host instead of installing over $p"
    done
}
trusted "$source_dir"
for path in "$panel" "$helpers" "$data" "$config" "$units" /etc/sudoers.d /var/www /var/backups /usr/sbin; do trusted "$path"; done
cd -- "$source_dir"
required=(index.php backup-worker.php auto-ssl-worker.php modules/core.php modules/api.php modules/mysql.php modules/ssl.php modules/auto_ssl.php assets/start.js assets/base.css
          agent/panel_agent.py agent/ccp_wordpress.py agent/ccp_apps.py agent/ccp_protection.py
          agent/ccp_store.py agent/store_jobs.py agent/ccp_live_backup.py
          deploy/renew-nginx deploy/cloud-core-{autossl,renew,live-backup}.{service,timer})
for path in "${required[@]}"; do [[ -f $path ]] || fail "Incomplete release, missing $path"; done
shopt -s nullglob
release=(index.php backup-worker.php auto-ssl-worker.php modules/*.php assets/*.{js,css,svg,woff2,txt} agent/*.py)
for path in "${release[@]}" deploy/renew-nginx deploy/cloud-core-{autossl,renew,live-backup}.{service,timer}; do
    [[ -f $path ]] || fail "Invalid release file $path"
    trusted "$source_dir/$path"
done
if [[ -n $credentials ]]; then
    trusted "$credentials"
    [[ -f $credentials && $(stat -c '%a' -- "$credentials") =~ ^(400|600)$ && $(stat -c '%s' -- "$credentials") -le 256 ]] ||
        fail 'The administrator file must be a small regular root-owned file with mode 0400 or 0600.'
fi
unused "$panel" "$helpers" "$data" "$config" "$policy" /etc/sudoers.d/cloud-core-panel /var/www/cloud-core-panel \
    /etc/nginx /etc/apache2 /etc/phpmyadmin /var/lib/phpmyadmin /var/lib/mysql /run/mysqld /etc/mysql/mariadb.conf.d \
    /etc/cloud-core-certs /var/lib/cloud-core-{acme,certbot,store,pma,site-logs,certbot-logs} /var/log/cloud-core-{certbot,sites} /etc/cloud-core-store \
    /var/backups/cloud-core-panel /etc/logrotate.d/cloud-core-sites \
    "$units"/cloud-core-* /etc/php/*/fpm /run/cloud-core-panel-fpm \
    /www/server/{panel,nginx,mysql,php,apache} /usr/local/{cpanel,psa,CyberCP,lsws,hestia,directadmin,ispconfig}
for name in ccpanel ccpma; do
    if getent passwd "$name" >/dev/null || getent group "$name" >/dev/null; then fail "The account $name is reserved for a new installation."; fi
done
for package in nginx apache2 mysql-server mariadb-server phpmyadmin php-fpm; do
    if [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || :) == installed ]]; then
        fail "Found existing package $package. Use a clean host."
    fi
done
listeners=$(ss -H -ltn)
if grep -Eq ':(80|443|2087|2088|3306)[[:space:]]' <<<"$listeners"; then fail 'A required TCP port is in use.'; fi
packages=(nginx mariadb-server mariadb-client phpmyadmin certbot bind9-dnsutils iproute2 sudo logrotate ca-certificates openssl curl git util-linux
          "php$php"-{cli,fpm,sqlite3,mysql,curl,gd,intl,mbstring,xml,zip})
if ((store)); then packages+=(python3-apt); fi
if ((apps)); then packages+=(nodejs gunicorn python3-venv); fi
say "Fresh Ubuntu $VERSION_ID · PHP $php · $panel"
say "Packages from configured repositories: ${packages[*]}"
say "Private endpoints 127.0.0.1:2087 and localhost:2088. Website listeners 80/443. MariaDB Unix socket only."
say "Local accounts ccpanel and ccpma, restricted sudo helper, Auto SSL queue, renewal and backup timers."
say "App users=$users   App Store=$store   Application runtimes=$apps"
if [[ $action == --dry-run ]]; then
    say 'Host checks passed. No changes made. Package availability is checked after APT refresh during installation.'
    exit 0
fi

# Read first-run credentials before making any host changes. No secrets in arguments.
if [[ -n $credentials ]]; then
    mapfile -t login < "$credentials"
    (( ${#login[@]} == 2 )) || fail 'The administrator file needs exactly two lines.'
    username=${login[0]}
    password=${login[1]}
    unset login
else
    [[ -t 0 ]] || fail 'An interactive terminal or --admin-file is required.'
    read -r -p 'Panel administrator username: ' username
    IFS= read -rs -p 'Panel password (6–16 characters): ' password
    printf '\n'
    IFS= read -rs -p 'Repeat password: ' again
    printf '\n'
    [[ $password == "$again" ]] || fail 'Passwords differ.'
    unset again
fi
[[ $username =~ ^[a-zA-Z0-9_.-]{3,32}$ ]] || fail 'Choose a 3–32 character username using letters, digits, dot, dash or underscore.'
printf '%s' "$password" | /usr/bin/python3 -I -c '
import sys
value = sys.stdin.buffer.read().decode("utf-8")
sys.exit(0 if 6 <= len(value) <= 16 and "\r" not in value and "\n" not in value else 1)
' || fail 'The administrator password must contain 6–16 UTF-8 characters.'

policy_ours=0
restore_policy() {
    if ((policy_ours)) && [[ -f $policy && ! -L $policy ]] && cmp -s "$policy" "$config/no-start"; then
        rm -- "$policy"
        policy_ours=0
    fi
}
cleanup() {
    local code=$?
    restore_policy
    if ((code)); then
        printf 'Install incomplete. Review the failed step and restore the pre-install snapshot before retrying.\n' >&2
    fi
}
exec 9>/run/cloud-core-installer.lock
flock -n 9 || fail 'An installation is already in progress.'
unused "$config" "$policy"
trap cleanup EXIT
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get update -o APT::Update::Error-Mode=any
plan=$(apt-get -s --no-install-recommends --no-remove install "${packages[@]}")
if grep -Eq '^(Remv |Inst (apache2|mysql-server|mysql-community-server|lighttpd|caddy)([ :]|$))' <<<"$plan"; then
    fail 'The proposed APT transaction would replace software or install a conflicting stack.'
fi
install -d -o root -g root -m 0700 "$config"
# Prevent package post-install hooks from opening stock network listeners.
printf '#!/bin/sh\n# Cloud Core Panel fresh setup\nexit 101\n' > "$config/no-start"
chmod 0755 "$config/no-start"
unused "$policy"
install -o root -g root -m 0755 "$config/no-start" "$policy"
policy_ours=1
debconf-set-selections <<'DEBCONF'
phpmyadmin phpmyadmin/dbconfig-install boolean false
phpmyadmin phpmyadmin/reconfigure-webserver multiselect
DEBCONF
(umask 022; apt-get -y --no-install-recommends --no-remove install "${packages[@]}")
restore_policy
unused "$policy"
[[ -f /usr/share/phpmyadmin/index.php && -d /etc/phpmyadmin/conf.d && -d /etc/nginx/conf.d && -d $phpdir ]] ||
    fail 'Unexpected package layout. Check the Ubuntu repositories.'
for path in /etc/nginx/conf.d /etc/sudoers.d "$phpdir" /etc/mysql/mariadb.conf.d /usr/bin/certbot; do trusted "$path"; done
[[ -x /usr/bin/dig && -x /usr/sbin/ip ]] || fail 'Auto SSL requires dig and ip from the Ubuntu packages.'
for name in ccpanel ccpma; do
    adduser --system --group --no-create-home --home /nonexistent --shell /usr/sbin/nologin "$name"
done
install -d -o root -g root -m 0755 "$panel" "$panel"/{assets,modules,agent} "$helpers" /var/www/cloud-core-panel
install -d -o ccpanel -g ccpanel -m 0700 "$data"
install -d -o ccpma -g ccpma -m 0700 /var/lib/cloud-core-pma
for path in "${release[@]}"; do
    install -o root -g root -m 0644 "$path" "$panel/$path"
done
install -o root -g root -m 0644 agent/panel_agent.py agent/ccp_*.py agent/store_jobs.py "$helpers/"
install -o root -g root -m 0755 deploy/renew-nginx "$helpers/renew-nginx"
install -d -o root -g root -m 0755 /var/lib/cloud-core-acme{,/.well-known,/.well-known/acme-challenge}
runuser -u www-data -- test -x /var/lib/cloud-core-acme/.well-known/acme-challenge
install -d -o root -g root -m 0700 /var/backups/cloud-core-panel
install -d -o root -g root -m 0700 /etc/cloud-core-certs /var/lib/cloud-core-certbot /var/lib/cloud-core-certbot-logs
install -o root -g root -m 0644 deploy/cloud-core-{autossl,renew,live-backup}.{service,timer} "$units/"
sed -i "s|^ExecStart=/usr/bin/php |ExecStart=/usr/bin/php$php |" "$units/cloud-core-autossl.service"
grep -Fqx "ExecStart=/usr/bin/php$php $panel/auto-ssl-worker.php --due" "$units/cloud-core-autossl.service" || fail 'Review the Auto SSL worker path.'
# The existing manual installation guide uses /var/log. Avoid requiring a write-protected
# /var/log parent on Ubuntu installations where that directory belongs to the syslog group.
sed -i 's|--logs-dir /var/log/cloud-core-certbot |--logs-dir /var/lib/cloud-core-certbot-logs |' "$units/cloud-core-renew.service"
grep -Fq -- '--logs-dir /var/lib/cloud-core-certbot-logs ' "$units/cloud-core-renew.service" || fail 'Review the renewal service log path.'
if ((store)); then
    /usr/bin/python3 -I -c 'import apt, apt_pkg'
    install -d -o root -g root -m 0755 /etc/cloud-core-store
    install -d -o root -g root -m 0700 /var/lib/cloud-core-store
    printf 'enabled\n' > /etc/cloud-core-store/enabled
    chmod 0644 /etc/cloud-core-store/enabled
fi
for path in "$panel"/{index.php,backup-worker.php,auto-ssl-worker.php,modules/*.php}; do "/usr/bin/php$php" -l "$path" >/dev/null; done
"/usr/bin/php$php" -r 'foreach (["pdo_mysql","pdo_sqlite","zip","curl","mbstring","mysqli"] as $ext) if (!extension_loaded($ext)) exit(1);'
/usr/bin/python3 -I -m compileall -q "$helpers" "$panel/agent"
printf '%s\n%s\n' "$username" "$password" | runuser -u ccpanel -- env -i CCP_DATA="$data" "/usr/bin/php$php" -r '
require "/opt/cloud-core-panel/modules/core.php";
$_SERVER["REMOTE_ADDR"]="127.0.0.1";
$_SERVER["HTTP_HOST"]="127.0.0.1:2087";
$_SERVER["SCRIPT_NAME"]="/index.php";
panel_session();
if (panel_admin()) exit(1);
panel_auth("setup", ["username"=>rtrim(fgets(STDIN),"\r\n"), "password"=>rtrim(fgets(STDIN),"\r\n")]);
session_destroy();
'
unset password
printf '%s\n' 'ccpanel ALL=(root) NOPASSWD: /usr/bin/python3 -I /usr/local/lib/cloud-core-panel/panel_agent.py --manage' > "$config/sudoers"
chmod 0440 "$config/sudoers"
visudo -cf "$config/sudoers"
install -o root -g root -m 0440 "$config/sudoers" /etc/sudoers.d/cloud-core-panel
visudo -c

# Local socket only. Never supply root credentials to the web process.
unused /etc/mysql/mariadb.conf.d/99-cloud-core.cnf
cat > /etc/mysql/mariadb.conf.d/99-cloud-core.cnf <<'MYSQL'
[mysqld]
skip-networking
local-infile=0
MYSQL
chmod 0644 /etc/mysql/mariadb.conf.d/99-cloud-core.cnf
systemctl enable --now mariadb.service
db_secret=$(openssl rand -hex 32)
db_cli=(/usr/bin/mariadb --no-defaults --protocol=socket --socket="$socket" --user=root --batch --skip-column-names)
[[ $("${db_cli[@]}" -e 'SELECT @@skip_networking') == 1 ]] || fail 'MariaDB is not isolated to the local socket.'
# A quoted heredoc preserves the backslash escaping the literal underscore.
printf "CREATE USER 'ccp_service'@'localhost' IDENTIFIED BY '%s';\n" "$db_secret" | "${db_cli[@]}"
if ((users)); then
    "${db_cli[@]}" <<'SQL'
GRANT CREATE USER ON *.* TO 'ccp_service'@'localhost';
GRANT CREATE,SELECT,INSERT,UPDATE,DELETE,ALTER,INDEX,DROP ON `ccp\_%`.* TO 'ccp_service'@'localhost' WITH GRANT OPTION;
SQL
else
    "${db_cli[@]}" <<'SQL'
GRANT CREATE,SELECT ON `ccp\_%`.* TO 'ccp_service'@'localhost';
SQL
fi
# Check the very same Unix socket, identity and PHP PDO driver the panel will use.
printf '%s\n' "$db_secret" | runuser -u ccpanel -- env -i "/usr/bin/php$php" -r '
require "/opt/cloud-core-panel/modules/mysql.php";
putenv("CCP_MYSQL_DSN=mysql:unix_socket=/run/mysqld/mysqld.sock;charset=utf8mb4");
putenv("CCP_MYSQL_USER=ccp_service");
putenv("CCP_MYSQL_PASSWORD=".trim(fgets(STDIN)));
if (ccp_mysql_connect()->query("SELECT CURRENT_USER()")->fetchColumn() !== "ccp_service@localhost") exit(1);
'

# Keep the management master separate from the PHP-FPM service it manages.
install -d -o root -g ccpanel -m 2750 /var/lib/cloud-core-site-logs
unused /etc/logrotate.d/cloud-core-sites
cat > /etc/logrotate.d/cloud-core-sites <<'ROTATE'
/var/lib/cloud-core-site-logs/*.access.log {
    daily
    missingok
    rotate 7
    compress
    delaycompress
    notifempty
    create 0640 root ccpanel
    sharedscripts
    postrotate
        /usr/sbin/nginx -s reopen
    endscript
}
ROTATE
cat > "$config/panel-fpm.conf" <<FPM
[global]
pid = /run/cloud-core-panel-fpm/panel.pid
error_log = syslog
daemonize = no
[ccpanel]
user = ccpanel
group = ccpanel
listen = /run/cloud-core-panel-fpm/ccpanel.sock
listen.owner = www-data
listen.group = www-data
listen.mode = 0600
pm = ondemand
pm.max_children = 8
pm.process_idle_timeout = 20s
pm.max_requests = 500
clear_env = yes
security.limit_extensions = .php
request_terminate_timeout = 390s
php_admin_value[upload_max_filesize] = 32M
php_admin_value[post_max_size] = 34M
php_admin_value[memory_limit] = 256M
php_admin_value[max_execution_time] = 360
php_admin_flag[display_errors] = off
php_admin_flag[log_errors] = on
env[PATH] = /usr/sbin:/usr/bin:/sbin:/bin
env[CCP_DATA] = $data
env[CCP_PYTHON] = /usr/bin/python3
env[CCP_MANAGE] = 1
env[CCP_STORE] = $store
env[CCP_SITE_LOGS] = /var/lib/cloud-core-site-logs
env[CCP_MYSQL_DSN] = "mysql:unix_socket=$socket;charset=utf8mb4"
env[CCP_MYSQL_USER] = ccp_service
env[CCP_MYSQL_PASSWORD] = "$db_secret"
env[CCP_MYSQL_APP_USERS] = $users
env[CCP_PHPMYADMIN_URL] = "http://localhost:2088/"
FPM
unset db_secret
cat > "$units/cloud-core-panel.service" <<UNIT
[Unit]
Description=Cloud Core Panel isolated PHP-FPM master
After=network.target mariadb.service
Wants=mariadb.service
[Service]
Type=simple
RuntimeDirectory=cloud-core-panel-fpm
ExecStartPre=/usr/sbin/php-fpm$php -t -y $config/panel-fpm.conf
ExecStart=/usr/sbin/php-fpm$php -F -y $config/panel-fpm.conf
ExecReload=/bin/kill -USR2 \$MAINPID
Restart=on-failure
[Install]
WantedBy=multi-user.target
UNIT
cat > "$units/cloud-core-panel-backup.service" <<UNIT
[Unit]
Description=Check the Cloud Core Panel daily ZIP schedule
ConditionPathExists=$data/panel.sqlite
[Service]
Type=oneshot
User=ccpanel
Group=ccpanel
UMask=0077
Environment=CCP_DATA=$data
ExecStart=/usr/bin/php$php $panel/backup-worker.php --due
UNIT
cat > "$units/cloud-core-panel-backup.timer" <<'TIMER'
[Unit]
Description=Check panel ZIP backups every 15 minutes
[Timer]
OnCalendar=*-*-* *:00/15:00
Persistent=true
[Install]
WantedBy=timers.target
TIMER
chmod 0644 "$units/cloud-core-panel.service" "$units"/cloud-core-panel-backup.{service,timer}

# phpMyAdmin has a different Unix identity, PHP pool, browser origin and login.
unused "$phpdir/ccpma.conf" /etc/phpmyadmin/conf.d/99-cloud-core.php
cat > "$phpdir/ccpma.conf" <<'PMAFPM'
[ccpma]
user = ccpma
group = ccpma
listen = /run/php/ccpma.sock
listen.owner = www-data
listen.mode = 0600
pm = ondemand
pm.max_children = 4
clear_env = yes
security.limit_extensions = .php
php_admin_value[session.save_path] = /var/lib/cloud-core-pma
php_admin_flag[display_errors] = off
php_admin_flag[session.cookie_httponly] = on
php_admin_flag[opcache.validate_permission] = on
PMAFPM
# Let the separate pool load only the distro configuration and this local override.
for path in /etc/phpmyadmin /etc/phpmyadmin/conf.d /etc/phpmyadmin/config.inc.php; do
    [[ ! -L $path ]] || fail 'Unexpected phpMyAdmin configuration link.'
    if ! runuser -u ccpma -- test -r "$path" || { [[ -d $path ]] && ! runuser -u ccpma -- test -x "$path"; }; then
        chgrp ccpma "$path"
        if [[ -d $path ]]; then chmod 0750 "$path"; else chmod 0640 "$path"; fi
    fi
done
grep -q 'conf.d' /etc/phpmyadmin/config.inc.php || fail 'This phpMyAdmin build needs a manual configuration review.'
{
    printf '%s\n' '<?php' "\$cfg['blowfish_secret'] = '$(openssl rand -hex 16)';"
    cat <<'PMA'
$cfg['Servers'] = [1 => [
    'host' => 'localhost',
    'socket' => '/run/mysqld/mysqld.sock',
    'auth_type' => 'cookie',
    'AllowRoot' => false,
    'AllowNoPassword' => false,
    'AllowDeny' => ['order' => 'allow,deny', 'rules' => ['allow % from all', 'deny ccp_service from all']]
]];
$cfg['ServerDefault'] = 1;
$cfg['AllowArbitraryServer'] = false;
$cfg['TempDir'] = '/var/lib/cloud-core-pma';
$cfg['VersionCheck'] = false;
PMA
} > /etc/phpmyadmin/conf.d/99-cloud-core.php
chgrp ccpma /etc/phpmyadmin/conf.d/99-cloud-core.php
chmod 0640 /etc/phpmyadmin/conf.d/99-cloud-core.php
runuser -u ccpma -- "/usr/bin/php$php" -l /etc/phpmyadmin/conf.d/99-cloud-core.php >/dev/null
"/usr/sbin/php-fpm$php" -t
"/usr/sbin/php-fpm$php" -t -y "$config/panel-fpm.conf"

# Disable the stock welcome-page symlink created by this transaction.
if [[ -L /etc/nginx/sites-enabled/default && $(readlink -f /etc/nginx/sites-enabled/default) == /etc/nginx/sites-available/default ]]; then
    unlink /etc/nginx/sites-enabled/default
fi
unused /etc/nginx/sites-enabled/* /etc/nginx/conf.d/*.conf
# Ubuntu 22.04's Nginx predates ssl_reject_handshake. Unknown SNI gets a local dummy certificate.
openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=unassigned.invalid \
    -keyout "$config/reject.key" -out "$config/reject.crt" 2>/dev/null
cat > /etc/nginx/conf.d/00-cloud-core.conf <<'NGINX'
server {
    listen 80 default_server;
    listen 443 ssl default_server;
    listen [::]:80 default_server;
    listen [::]:443 ssl default_server;
    server_name _;
    ssl_certificate /etc/cloud-core-panel/reject.crt;
    ssl_certificate_key /etc/cloud-core-panel/reject.key;
    ssl_protocols TLSv1.2 TLSv1.3;
    return 444;
}
server {
    listen 127.0.0.1:2087 default_server;
    server_name 127.0.0.1;
    if ($host != 127.0.0.1) { return 444; }
    root /opt/cloud-core-panel;
    client_max_body_size 34m;
    autoindex off;
    location = / { rewrite ^ /index.php last; }
    location = /index.php {
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME /opt/cloud-core-panel/index.php;
        fastcgi_read_timeout 390s;
        fastcgi_pass unix:/run/cloud-core-panel-fpm/ccpanel.sock;
    }
    location ~ ^/assets/[a-zA-Z0-9_.-]+\.(js|css|woff2|svg|txt)$ {
        try_files $uri =404;
        add_header X-Content-Type-Options nosniff always;
    }
    location / { return 404; }
}
server {
    listen 127.0.0.1:2088 default_server;
    server_name localhost;
    if ($host != localhost) { return 444; }
    root /usr/share/phpmyadmin;
    client_max_body_size 8m;
    autoindex off;
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options SAMEORIGIN always;
    location = / { rewrite ^ /index.php last; }
    location ~ ^/(index|url)\.php$ {
        try_files $uri =404;
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_pass unix:/run/php/ccpma.sock;
    }
    location = /favicon.ico { try_files $uri =404; }
    location ~ ^/(js|themes)/[a-zA-Z0-9_./@-]+\.(js|css|jpg|gif|png|svg|ico|woff2?|ttf|map)$ { try_files $uri =404; }
    location / { return 404; }
}
NGINX
if ! grep -q . /proc/net/if_inet6 2>/dev/null || ! grep -qx 0 /proc/sys/net/ipv6/conf/all/disable_ipv6 2>/dev/null; then
    sed -i '/^    listen \[::\]:/d' /etc/nginx/conf.d/00-cloud-core.conf
fi
nginx -t
systemctl daemon-reload
systemctl enable --now "php$php-fpm.service" cloud-core-panel.service nginx.service
# Check the same PHP -> sudo -> managed agent path used by the worker. Status does
# not request certificates. Run before the renewal timer can take the agent lock.
runuser -u ccpanel -- env -i CCP_DATA="$data" CCP_MANAGE=1 CCP_PYTHON=/usr/bin/python3 "/usr/bin/php$php" -r '
require "/opt/cloud-core-panel/modules/core.php";
$status = panel_agent("ssl", ["payload"=>["op"=>"status"]]);
if (($status["ready"] ?? false) !== true) exit(1);
' || fail 'The Auto SSL worker cannot reach a ready Certbot helper.'
systemctl enable --now cloud-core-autossl.timer cloud-core-renew.timer cloud-core-panel-backup.timer cloud-core-live-backup.timer
for unit in mariadb.service nginx.service "php$php-fpm.service" cloud-core-panel.service \
    cloud-core-autossl.timer cloud-core-renew.timer cloud-core-panel-backup.timer cloud-core-live-backup.timer; do
    systemctl is-active --quiet "$unit" || fail "Inactive unit: $unit"
done
systemctl start cloud-core-autossl.service
systemctl start cloud-core-panel-backup.service
curl --noproxy '*' -fsS --retry 3 --retry-connrefused --max-time 15 http://127.0.0.1:2087/ |
    grep -F 'data-boot=' >/dev/null || fail 'The panel HTTP check failed.'
curl --noproxy '*' -fsS --retry 3 --retry-connrefused --max-time 15 -H 'Host: localhost:2088' http://127.0.0.1:2088/ |
    grep -i 'phpmyadmin' >/dev/null || fail 'The phpMyAdmin HTTP check failed.'
say 'Cloud Core Panel installed. Keep the listeners private and tunnel both ports from your workstation.'
say 'ssh -N -L 127.0.0.1:2087:127.0.0.1:2087 -L 127.0.0.1:2088:127.0.0.1:2088 user@server'
say 'Panel http://127.0.0.1:2087/ • phpMyAdmin http://localhost:2088/ (separate database login)'
say 'Enable two-factor authentication and choose your panel ZIP schedule under Backups.'
say 'Open SSL Certificates to review the agreement and authorize Auto SSL for new websites.'
