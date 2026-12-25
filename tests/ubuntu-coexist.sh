#!/usr/bin/env bash
# Integration fixture for disposable GitHub-hosted Ubuntu runners only.
set -Eeuo pipefail
[[ $EUID == 0 && $0 == /root/ccp-ci/tests/ubuntu-coexist.sh && -d /home/runner/work ]] || exit 2
cd /root/ccp-ci
# GitHub's disposable image grants its runner write access to /opt for build tools.
# Normalize the parent directory in this fixture only. Never weaken the host guard.
[[ -f /imagegeneration/imagedata.json || -d /opt/hostedtoolcache ]] || exit 2
for d in /opt /usr/local /usr/local/lib /var/www /var/backups /etc/sudoers.d /etc/systemd/system /usr/sbin; do
    if [[ -d $d && ! -L $d ]]; then
        stat -c '%n %a %U:%G' "$d"
        chown root:root "$d"
        chmod go-w "$d"
    fi
done
# Ubuntu's visudo -c rejects the runner image's nonstandard file mode.
if [[ -f /etc/sudoers.d/runner && ! -L /etc/sudoers.d/runner ]]; then chmod 0440 /etc/sudoers.d/runner; fi
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
apt-get -qq update
apt-get -y -qq --no-install-recommends install nginx > /root/ccp-ci/apt-fixture.log
test ! -e /etc/nginx/conf.d/ccp-ci.conf
cat > /etc/nginx/conf.d/ccp-ci.conf <<'CONF'
server {
    listen 127.0.0.1:18080;
    server_name existing.invalid;
    location / { return 200 "existing-ok"; }
}
CONF
nginx -t
systemctl start nginx
systemctl reload nginx
check_site() {
    [[ $(curl --noproxy '*' -fsS --retry 3 --retry-connrefused http://127.0.0.1:18080/) == existing-ok ]]
}
check_site
sha256sum /etc/nginx/conf.d/ccp-ci.conf /etc/nginx/nginx.conf > /root/ccp-ci/original.sha256
if [[ -e /etc/nginx/sites-enabled/default ]]; then
    sha256sum /etc/nginx/sites-enabled/default >> /root/ccp-ci/original.sha256
fi

# The runner has Ubuntu MySQL packages but no active service. Use an entirely
# separate test datadir, local socket authentication and no TCP listeners.
mysql_fixture=0
if [[ -x /usr/sbin/mysqld && ! -e /run/mysqld/mysqld.sock ]] && ! systemctl is-active --quiet mysql.service; then
    mysql_fixture=1
    dir=$(mktemp -d /var/lib/mysql/ccp-ci-mysql.XXXXXXXX)
    chown mysql:mysql "$dir"
    if [[ ! -d /run/mysqld ]]; then install -d -m 0755 -o mysql -g mysql /run/mysqld; fi
    mysql_opts=(--no-defaults --user=mysql --datadir="$dir" --log-error="$dir/test.log")
    /usr/sbin/mysqld "${mysql_opts[@]}" --initialize-insecure || { tail -n 10 "$dir/test.log"; exit 1; }
    /usr/sbin/mysqld "${mysql_opts[@]}" --daemonize --skip-networking --mysqlx=OFF \
        --socket=/run/mysqld/mysqld.sock --pid-file="$dir/test.pid" --secure-file-priv=NULL || { tail -n 10 "$dir/test.log"; exit 1; }
    sql=(/usr/bin/mysql --no-defaults --protocol=socket --socket=/run/mysqld/mysqld.sock --user=root -N -B)
    socket_mode=$(stat -c '%a:%u:%g' /run/mysqld)
    "${sql[@]}" -e 'CREATE DATABASE existing_app; CREATE TABLE existing_app.inventory(id INT); INSERT INTO existing_app.inventory VALUES (42);'
fi
# Check the public listener owner on this disposable runner before both plans.
systemctl is-active nginx.service
ss -H -ltnp '( sport = :80 or sport = :443 or sport = :18080 )'
# Run the exact public entry point with stdin reserved for the script.
bash -s -- --dry-run < install.sh | tee /root/ccp-ci/bootstrap-plan
features=(--app-users --apps --store)
bash deploy/install-ubuntu.sh --dry-run "${features[@]}" | tee /root/ccp-ci/plan
grep -F 'Web: reuse' /root/ccp-ci/plan
grep -F 'Web: reuse' /root/ccp-ci/bootstrap-plan
test ! -e /etc/cloud-core-panel
umask 077
{ printf 'ciadmin\n'; openssl rand -hex 8; } > /root/ccp-ci/test-admin
if ! bash deploy/install-ubuntu.sh --install "${features[@]}" --admin-file /root/ccp-ci/test-admin; then
    if (( mysql_fixture )); then
        namei -l /run/mysqld/mysqld.sock
        "${sql[@]}" -e "SELECT user,host,plugin,account_locked FROM mysql.user WHERE User='ccp_service'"
        journalctl -u cloud-core-web.service -u cloud-core-panel.service -n 10 --no-pager
    fi
    exit 1
fi

if (( mysql_fixture )); then
    [[ $(stat -c '%a:%u:%g' /run/mysqld) == "$socket_mode" ]]
    [[ $("${sql[@]}" -e 'SELECT id FROM existing_app.inventory') == 42 ]]
    [[ $("${sql[@]}" -e "SELECT COUNT(*) FROM mysql.user WHERE User='ccp_service' AND Host='localhost' AND Create_user_priv='N'") == 1 ]]
    echo 'Reused MySQL over local socket, kept application data and restricted grants.'
fi
sha256sum -c /root/ccp-ci/original.sha256
check_site
systemctl is-active nginx.service cloud-core-web.service cloud-core-panel.service
test ! -e /etc/cloud-core-panel/private-web-only
test ! -e /etc/phpmyadmin/conf.d/99-cloud-core.php
if bash deploy/install-ubuntu.sh --dry-run; then exit 1; fi
check_site
printf '%s\n' 'Existing website and panel verified.'
