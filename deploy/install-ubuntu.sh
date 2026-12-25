#!/usr/bin/env bash
# Detect compatible Ubuntu services and protect panel-owned files. The default action validates and prints a plan.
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
  --install    Install alongside compatible packages and create an administrator.
  --shared-app-users   With --app-users, explicitly allow global CREATE USER on a reused DB.
  --app-users  Permit application-user creation for MySQL and WordPress.
  --store      Enable signed Ubuntu packages through the panel App Store.
  --apps       Include the distribution's Node.js, Gunicorn and Python venv packages.
  --admin-file Use a root-only absolute file containing username and password on separate lines.
USAGE
}
fail() { printf 'Cloud Core Panel — %s\n' "$1" >&2; exit 1; }
say() { printf '%s\n' "$1"; }
action= users=0 shared_users=0 store=0 apps=0 credentials=
while (($#)); do
    case "$1" in
        --install|--dry-run) [[ -z "$action" ]] || fail 'Choose one installation mode.'; action=$1 ;;
        --app-users) users=1 ;;
        --shared-app-users) shared_users=1 ;;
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
visudo -c -q || fail 'Existing sudoers validation failed. Check sudo visudo -c before installation.'
# Reserve only panel-owned files and identities. Never adopt an old panel install.
unused "$panel" "$helpers" "$data" "$config" "$policy" /etc/sudoers.d/cloud-core-panel /var/www/cloud-core-panel \
    /etc/cloud-core-certs /var/lib/cloud-core-{acme,certbot,store,pma,site-logs,certbot-logs} /var/log/cloud-core-{certbot,sites} /etc/cloud-core-store \
    /var/backups/cloud-core-panel /etc/logrotate.d/cloud-core-sites "$units"/cloud-core-* /run/cloud-core-panel-fpm /run/cloud-core-web \
    /etc/nginx/conf.d/{00-cloud-core,ccpanel-*}.conf /www/server/panel /usr/local/{cpanel,psa,CyberCP,hestia,directadmin,ispconfig}
for name in ccpanel ccpma ccpweb; do
    if getent passwd "$name" >/dev/null || getent group "$name" >/dev/null; then fail "The account $name already exists. Check for a previous panel installation."; fi
done

installed() {
    [[ $(dpkg-query -W -f='${db:Status-Status}' "$1" 2>/dev/null || :) == installed ]]
}
has_data() {
    [[ -d $1 ]] && [[ -n $(find "$1" -mindepth 1 -maxdepth 1 -print -quit) ]]
}
listeners=$(ss -H -ltnp)
if grep -Eq ':(2087|2088)[[:space:]]' <<<"$listeners"; then
    fail 'TCP 2087 or 2088 is occupied. The existing process was left running.'
fi

# One distro Nginx binary, separate loopback master. Keep every old vhost as-is.
web=new
if installed nginx || installed nginx-common || [[ -e /usr/sbin/nginx || -f /etc/nginx/nginx.conf ]] ||
   has_data /etc/nginx/sites-enabled || has_data /etc/nginx/conf.d; then
    web=reuse
fi
if grep -E ':(80|443)[[:space:]]' <<<"$listeners" | grep -v '"nginx"' >/dev/null; then
    web=private
elif [[ $web == reuse ]] && ! systemctl is-active --quiet nginx.service; then
    # Do not publish an intentionally disabled server's sites.
    web=private
fi
if [[ -x /usr/sbin/nginx ]] && ! installed nginx-common; then
    fail 'Unmanaged /usr/sbin/nginx. APT cannot safely adopt an unowned server binary.'
fi
if [[ $web == new ]] && { installed apache2 || installed caddy || installed lighttpd; }; then
    web=private
fi
had_nginx=0
if installed nginx-common || [[ -f /etc/nginx/nginx.conf ]]; then had_nginx=1; fi
had_default=0
if [[ -e /etc/nginx/sites-enabled/default || -L /etc/nginx/sites-enabled/default ]]; then had_default=1; fi
had_fpm=0
if installed "php$php-fpm" || [[ -e /etc/php/$php/fpm/php-fpm.conf ]]; then had_fpm=1; fi
had_pma=0
if installed phpmyadmin || [[ -e /etc/phpmyadmin/config.inc.php ]]; then had_pma=1; fi

# Match the existing server family. Client libraries alone do not identify a server.
db=new
db_unit=mariadb.service
db_bin=/usr/bin/mariadb
db_packages=(mariadb-server mariadb-client)
if installed mysql-server || installed mysql-server-8.0 || installed mysql-community-server; then
    db=mysql
    db_bin=/usr/bin/mysql
    db_unit=mysql.service
    db_packages=()
    for package in mysql-server mysql-server-8.0 mysql-client mysql-client-8.0; do
        if installed "$package"; then db_packages+=("$package"); fi
    done
    if ! installed mysql-community-server && ! installed mysql-client; then db_packages+=(mysql-client); fi
elif installed mariadb-server || installed mariadb-server-10.6; then
    db=mariadb
elif [[ -e $socket || -e /usr/sbin/mysqld || -e /usr/sbin/mariadbd ]] ||
     has_data /var/lib/mysql || grep -Eq ':3306[[:space:]]' <<<"$listeners"; then
    # A foreign service or orphaned datadir must never receive a new server package.
    db=external
    db_packages=()
fi
db_cli=("$db_bin" --no-defaults --protocol=socket --socket="$socket" --user=root --connect-timeout=4 --batch --skip-column-names)
db_ready=0
probe_db() {
    local information engine who readonly_flag accounts schemas
    db_ready=0
    [[ -x $db_bin && -S $socket ]] || return 0
    information=$("${db_cli[@]}" -e "SELECT IF(VERSION() LIKE '%MariaDB%', 'mariadb', 'mysql'), CURRENT_USER(), @@read_only, (SELECT COUNT(*) FROM mysql.user WHERE LOWER(User)='ccp_service'), (SELECT COUNT(*) FROM information_schema.schemata WHERE LEFT(LOWER(schema_name),4)='ccp_')" 2>/dev/null) || return 0
    IFS=$'\t' read -r engine who readonly_flag accounts schemas <<<"$information"
    [[ $who == root@localhost && $readonly_flag == 0 && $accounts == 0 && $schemas == 0 ]] || return 0
    [[ $engine == "$db" || ( $db == new && $engine == mariadb ) ]] || return 0
    if [[ $engine == mysql ]]; then
        [[ $("${db_cli[@]}" -e 'SELECT @@global.partial_revokes' 2>/dev/null) == 0 ]] || return 0
    fi
    db_ready=1
}
if [[ $db != new ]]; then
    if [[ $db != external ]]; then probe_db; fi
    if (( users && !shared_users )); then
        say 'Shared database: keeping global CREATE USER off. Existing users and databases stay outside panel management.'
        users=0
    fi
fi

packages=(nginx "${db_packages[@]}" phpmyadmin certbot bind9-dnsutils iproute2 sudo logrotate ca-certificates openssl curl git util-linux
          "php$php"-{cli,fpm,sqlite3,mysql,curl,gd,intl,mbstring,xml,zip})
if ((store)); then packages+=(python3-apt); fi
if ((apps)); then packages+=(nodejs gunicorn python3-venv); fi
keep=()
add=()
for package in "${packages[@]}"; do
    if installed "$package"; then keep+=("$package"); else add+=("$package"); fi
done
say "Ubuntu $VERSION_ID | PHP $php | Web: $web | Database: $db"
say "Reuse / update from configured APT sources: ${keep[*]:-none}"
say "Install missing packages: ${add[*]:-none}"
say "Panel and phpMyAdmin: 127.0.0.1:2087 and 127.0.0.1:2088. Existing public sites and database listeners are preserved."
if [[ $db != new && $db_ready == 0 ]]; then
    say 'No safe administrative socket or reserved ccp_ namespace available. SQLite will work without taking over the database.'
fi
if [[ $web == private ]]; then say 'Public web ports have another owner or Nginx is disabled. Installing private panel endpoints only.'; fi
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

# A MySQL package post-install hook can narrow /run/mysqld to 0700 when
# upgrading a running daemon. Preserve the original access on that directory
# only. Never follow a symlink, change owners or open up a restricted host.
socket_parent=''
if [[ ( $db == mysql || $db == mariadb ) && -S $socket &&
      -d /run/mysqld && ! -L /run/mysqld ]]; then
    socket_parent=$(stat -c '%d:%i:%u:%g:%a' /run/mysqld)
fi
restore_socket_parent() {
    [[ -n $socket_parent && -d /run/mysqld ]] || return 0
    /usr/bin/python3 -I - "$socket_parent" <<'PY'
import os, stat, sys
dev, ino, uid, gid, mode = sys.argv[1].split(':')
fd = os.open('/run/mysqld', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    st = os.fstat(fd)
    if ((st.st_dev, st.st_ino, st.st_uid, st.st_gid) == tuple(map(int, (dev, ino, uid, gid)))
            and stat.S_IMODE(st.st_mode) == 0o700 and mode in ('755', '751', '750', '711', '710')
            and 'system.posix_acl_access' not in os.listxattr(fd)):
        os.fchmod(fd, int(mode, 8))
        print('Restored the original MySQL socket directory mode after package setup.')
finally:
    os.close(fd)
PY
    socket_parent=''
}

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
    restore_socket_parent
    if ((code)); then
        printf 'Install incomplete. Review the failed step and restore the pre-install snapshot before retrying.\n' >&2
    fi
}
exec 9>/run/cloud-core-installer.lock
flock -n 9 || fail 'An installation is already in progress.'
unused "$config" "$policy"
trap cleanup EXIT
trap 'printf "Installer failed at line %s. Check the preceding error.\n" "$LINENO" >&2' ERR
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
# Snapshot configuration only. This does not replace an external database backup.
save_paths=()
for path in nginx apache2 mysql php phpmyadmin; do
    if [[ -e /etc/$path || -L /etc/$path ]]; then save_paths+=("$path"); fi
done
if (( ${#save_paths[@]} )); then
    snapshot=$(mktemp -d /var/backups/ccp-preinstall.XXXXXXXXXXXX)
    tar -C /etc -czf "$snapshot/etc.tar.gz" -- "${save_paths[@]}"
    dpkg-query -W > "$snapshot/packages.tsv"
    say "Root-only configuration backup: $snapshot"
fi
apt-get update -o APT::Update::Error-Mode=any
plan=$(apt-get -s --no-install-recommends --no-remove install "${packages[@]}")
if grep -Eq '^Remv ' <<<"$plan"; then fail 'APT requested a removal. Check the package sources.'; fi
if [[ $db != mysql ]] && grep -Eq '^Inst mysql-(community-)?server([ :.-]|$)' <<<"$plan"; then
    fail 'APT selected an unexpected MySQL server.'
fi
if [[ $db != new && $db != mariadb ]] && grep -Eq '^Inst mariadb-server([ :.-]|$)' <<<"$plan"; then
    fail 'APT selected an unexpected MariaDB server.'
fi
for package in apache2 lighttpd caddy; do
    if ! installed "$package" && grep -Eq "^Inst $package([ :]|$)" <<<"$plan"; then
        fail "APT would introduce a second web stack ($package)."
    fi
done
install -d -o root -g root -m 0700 "$config"
# Prevent package post-install hooks from opening stock network listeners.
printf '#!/bin/sh\n# Cloud Core Panel package setup\nexit 101\n' > "$config/no-start"
chmod 0755 "$config/no-start"
unused "$policy"
install -o root -g root -m 0755 "$config/no-start" "$policy"
policy_ours=1
if (( !had_pma )); then
debconf-set-selections <<'DEBCONF'
phpmyadmin phpmyadmin/dbconfig-install boolean false
phpmyadmin phpmyadmin/reconfigure-webserver multiselect
DEBCONF
fi
(umask 022; apt-get -y -o Dpkg::Options::=--force-confold --no-install-recommends --no-remove install "${packages[@]}")
restore_policy
restore_socket_parent
unused "$policy"
[[ -f /usr/share/phpmyadmin/index.php && -d /etc/phpmyadmin && ! -L /etc/phpmyadmin && -d /etc/nginx/conf.d && -d $phpdir ]] ||
    fail 'Unexpected package layout. Check the Ubuntu repositories.'
for path in /etc/nginx/conf.d /etc/sudoers.d "$phpdir" /usr/bin/certbot; do trusted "$path"; done
[[ -x /usr/bin/dig && -x /usr/sbin/ip ]] || fail 'Auto SSL requires dig and ip from the Ubuntu packages.'
for name in ccpanel ccpma ccpweb; do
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

# Reuse the local DB server in place without changing root authentication, grants
# of old users, TCP bindings or an existing application's connection policy.
if [[ $db == new ]]; then
    trusted /etc/mysql/mariadb.conf.d
    unused /etc/mysql/mariadb.conf.d/99-cloud-core.cnf
    cat > /etc/mysql/mariadb.conf.d/99-cloud-core.cnf <<'MYSQL'
[mysqld]
skip-networking
local-infile=0
MYSQL
    chmod 0644 /etc/mysql/mariadb.conf.d/99-cloud-core.cnf
    systemctl enable --now mariadb.service
    [[ $("${db_cli[@]}" -e 'SELECT @@skip_networking') == 1 ]] || fail 'MariaDB is not isolated to the local socket.'
    probe_db
    (( db_ready )) || fail 'Could not initialize the new MariaDB socket.'
elif [[ $db != external ]]; then
    probe_db
    if (( db_ready )) && ! runuser -u ccpanel -- test -w "$socket"; then
        say "The database socket is restricted to its current users. Keeping its permissions intact."
        db_ready=0
    fi
fi
if (( db_ready )); then
    db_secret="Aa7!$(openssl rand -hex 30)"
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
try {
    if (ccp_mysql_connect()->query("SELECT CURRENT_USER()")->fetchColumn() !== "ccp_service@localhost") exit(1);
} catch (RuntimeException $e) {
    try {
        new PDO(getenv("CCP_MYSQL_DSN"), getenv("CCP_MYSQL_USER"), getenv("CCP_MYSQL_PASSWORD"));
    } catch (PDOException $dbError) {
        fprintf(STDERR, "Panel socket test failed (driver code %d, socket writable: %s).\n",
            $dbError->errorInfo[1] ?? 0, is_writable("/run/mysqld/mysqld.sock") ? "yes" : "no");
    }
    exit(1);
}
'
else
    say 'Database provisioning skipped: existing socket, root access or ccp_ namespace not available. Existing data left alone.'
    db_secret=''
    users=0
fi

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
listen.owner = ccpweb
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
if (( !db_ready )); then
    sed -i '/^env\[CCP_MYSQL/d' "$config/panel-fpm.conf"
fi
db_after=''
if (( db_ready )); then
    db_after=$db_unit
    sed -i "s/^After=mariadb.service$/After=$db_unit/" "$units/cloud-core-live-backup.service"
else
    sed -i '/^After=mariadb.service$/d' "$units/cloud-core-live-backup.service"
fi
cat > "$units/cloud-core-panel.service" <<UNIT
[Unit]
Description=Cloud Core Panel isolated PHP-FPM master
After=network.target $db_after
[Service]
Type=simple
RuntimeDirectory=cloud-core-panel-fpm
BindReadOnlyPaths=$config/pma:/etc/phpmyadmin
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

# The private phpMyAdmin pool shares the isolated master only. Its mount
# namespace sees our private config, never a server-wide conf.d override.
cat >> "$config/panel-fpm.conf" <<'PMAFPM'
[ccpma]
user = ccpma
group = ccpma
listen = /run/cloud-core-panel-fpm/ccpma.sock
listen.owner = ccpweb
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
install -d -o root -g ccpma -m 0750 "$config/pma"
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
} > "$config/pma/config.inc.php"
chgrp ccpma "$config/pma/config.inc.php"
chmod 0640 "$config/pma/config.inc.php"
"/usr/bin/php$php" -l "$config/pma/config.inc.php" >/dev/null
"/usr/sbin/php-fpm$php" -t -y "$config/panel-fpm.conf"

# Only disable the distro sample symlink if APT just created it. Never
# replace a previously configured public default, including on port 443.
if (( !had_default && !had_nginx )) && [[ -L /etc/nginx/sites-enabled/default &&
     $(readlink -f /etc/nginx/sites-enabled/default) == /etc/nginx/sites-available/default ]]; then
    unlink /etc/nginx/sites-enabled/default
fi
if [[ $web == new ]]; then
    # A reject-only public default belongs on a newly provisioned Nginx only.
    openssl req -x509 -newkey rsa:2048 -nodes -days 365 -subj /CN=unassigned.invalid \
        -keyout "$config/reject.key" -out "$config/reject.crt" 2>/dev/null
    unused /etc/nginx/conf.d/00-cloud-core.conf
    cat > /etc/nginx/conf.d/00-cloud-core.conf <<'PUBLIC'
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
PUBLIC
    if ! grep -q . /proc/net/if_inet6 2>/dev/null || ! grep -qx 0 /proc/sys/net/ipv6/conf/all/disable_ipv6 2>/dev/null; then
        sed -i '/^    listen \[::\]:/d' /etc/nginx/conf.d/00-cloud-core.conf
    fi
fi

# A separate master uses the installed binary, private PID, sockets and temp
# paths. No shared www-data worker can connect directly to the admin pool.
cat > "$config/private-fastcgi" <<'FASTCGI'
fastcgi_param QUERY_STRING $query_string;
fastcgi_param REQUEST_METHOD $request_method;
fastcgi_param CONTENT_TYPE $content_type;
fastcgi_param CONTENT_LENGTH $content_length;
fastcgi_param SCRIPT_NAME $fastcgi_script_name;
fastcgi_param REQUEST_URI $request_uri;
fastcgi_param DOCUMENT_URI $document_uri;
fastcgi_param DOCUMENT_ROOT $document_root;
fastcgi_param SERVER_PROTOCOL $server_protocol;
fastcgi_param REQUEST_SCHEME $scheme;
fastcgi_param GATEWAY_INTERFACE CGI/1.1;
fastcgi_param SERVER_SOFTWARE nginx;
fastcgi_param REMOTE_ADDR $remote_addr;
fastcgi_param REMOTE_PORT $remote_port;
fastcgi_param SERVER_ADDR $server_addr;
fastcgi_param SERVER_PORT $server_port;
fastcgi_param SERVER_NAME $server_name;
fastcgi_param REDIRECT_STATUS 200;
fastcgi_param HTTP_PROXY "";
FASTCGI
cat > "$config/private-nginx.conf" <<'NGINX'
user ccpweb;
pid /run/cloud-core-web/nginx.pid;
error_log stderr;
worker_processes 1;
events { worker_connections 512; }
http {
    types {
        text/css css;
        application/javascript js;
        image/svg+xml svg;
        image/png png;
        image/gif gif;
        image/jpeg jpg jpeg;
        image/x-icon ico;
        font/woff woff;
        font/woff2 woff2;
        font/ttf ttf;
        application/json map;
        text/plain txt;
    }
    default_type application/octet-stream;
    access_log off;
    server_tokens off;
    client_body_temp_path /run/cloud-core-web/body;
    fastcgi_temp_path /run/cloud-core-web/fastcgi;
    proxy_temp_path /run/cloud-core-web/proxy;
    uwsgi_temp_path /run/cloud-core-web/uwsgi;
    scgi_temp_path /run/cloud-core-web/scgi;
server {
    listen 127.0.0.1:2087 default_server;
    server_name 127.0.0.1;
    if ($host != 127.0.0.1) { return 444; }
    root /opt/cloud-core-panel;
    client_max_body_size 34m;
    autoindex off;
    location = / { rewrite ^ /index.php last; }
    location = /index.php {
        include /etc/cloud-core-panel/private-fastcgi;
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
        include /etc/cloud-core-panel/private-fastcgi;
        fastcgi_param SCRIPT_FILENAME $document_root$fastcgi_script_name;
        fastcgi_pass unix:/run/cloud-core-panel-fpm/ccpma.sock;
    }
    location = /favicon.ico { try_files $uri =404; }
    location ~ ^/(js|themes)/[a-zA-Z0-9_./@-]+\.(js|css|jpg|gif|png|svg|ico|woff2?|ttf|map)$ { try_files $uri =404; }
    location / { return 404; }
}
}
NGINX
cat > "$units/cloud-core-web.service" <<'PRIVATEWEB'
[Unit]
Description=Cloud Core Panel private Nginx listeners
After=network.target cloud-core-panel.service
Wants=cloud-core-panel.service
[Service]
Type=simple
RuntimeDirectory=cloud-core-web
ExecStartPre=/usr/sbin/nginx -t -c /etc/cloud-core-panel/private-nginx.conf
ExecStart=/usr/sbin/nginx -c /etc/cloud-core-panel/private-nginx.conf -g "daemon off;"
ExecReload=/bin/kill -HUP $MAINPID
KillSignal=SIGQUIT
Restart=on-failure
[Install]
WantedBy=multi-user.target
PRIVATEWEB
chmod 0644 "$units/cloud-core-web.service"
systemctl daemon-reload
if [[ $web != private ]]; then
    if ! nginx -t || ! nginx -T 2>/dev/null | awk '
        /^# configuration file / { main=($4=="/etc/nginx/nginx.conf:") }
        main && /^[ \t]*include[ \t]+\/etc\/nginx\/conf\.d\/\*\.conf[ \t]*;/ { configs=1 }
        main && /^[ \t]*user[ \t]+www-data([ \t]|;)/ { owner=1 }
        END { exit !(configs && owner) }'; then
        web=private
        say 'Public Nginx configuration is non-standard or failed validation. Keeping the existing server untouched.'
    elif [[ $web == new ]]; then
        systemctl enable --now nginx.service
    elif ! systemctl is-active --quiet nginx.service; then
        web=private
    fi
fi
if [[ $web == private ]]; then
    if (( !had_nginx )); then systemctl disable nginx.service; fi
    # Do not let the management helper write sites or reload someone else's server.
    touch "$config/private-web-only"
    say 'Private mode: panel and phpMyAdmin only. Public site deployment and Auto SSL are paused.'
fi
if (( !had_fpm )); then
    systemctl enable --now "php$php-fpm.service"
elif ! systemctl is-active --quiet "php$php-fpm.service"; then
    say "The existing php$php-fpm service remains inactive. Enable a compatible pool before deploying PHP sites."
fi
systemctl enable --now cloud-core-panel.service cloud-core-web.service
timers=(cloud-core-panel-backup.timer cloud-core-live-backup.timer)
if [[ $web != private ]]; then
# Check the same PHP -> sudo -> managed agent path used by the worker. Status does
# not request certificates. Run before the renewal timer can take the agent lock.
runuser -u ccpanel -- env -i CCP_DATA="$data" CCP_MANAGE=1 CCP_PYTHON=/usr/bin/python3 "/usr/bin/php$php" -r '
require "/opt/cloud-core-panel/modules/core.php";
$status = panel_agent("ssl", ["payload"=>["op"=>"status"]]);
if (($status["ready"] ?? false) !== true) exit(1);
' || fail 'The Auto SSL worker cannot reach a ready Certbot helper.'
    timers+=(cloud-core-autossl.timer cloud-core-renew.timer)
fi
systemctl enable --now "${timers[@]}"
for unit in cloud-core-panel.service cloud-core-web.service "${timers[@]}"; do
    systemctl is-active --quiet "$unit" || fail "Inactive unit: $unit"
done
if [[ $web != private ]]; then systemctl start cloud-core-autossl.service; fi
systemctl start cloud-core-panel-backup.service
curl --noproxy '*' -fsS --retry 3 --retry-connrefused --max-time 15 http://127.0.0.1:2087/ |
    grep -F 'data-boot=' >/dev/null || fail 'The panel HTTP check failed.'
curl --noproxy '*' -fsS --retry 3 --retry-connrefused --max-time 15 -H 'Host: localhost:2088' http://127.0.0.1:2088/ |
    grep -i 'phpmyadmin' >/dev/null || fail 'The phpMyAdmin HTTP check failed.'
say 'Cloud Core Panel installed. Keep the listeners private and tunnel both ports from your workstation.'
say 'ssh -N -L 127.0.0.1:2087:127.0.0.1:2087 -L 127.0.0.1:2088:127.0.0.1:2088 user@server'
say 'Panel http://127.0.0.1:2087/ • phpMyAdmin http://localhost:2088/ (separate database login)'
say 'Enable two-factor authentication and choose your panel ZIP schedule under Backups.'
if [[ $web == private ]]; then
    say 'Private web mode: existing public web server preserved. Public deployments and Auto SSL inactive.'
else
    say 'Open SSL Certificates to review the agreement and authorize Auto SSL for new websites.'
fi
if (( !db_ready )); then say 'SQLite only: existing database was left unmanaged.'; fi
