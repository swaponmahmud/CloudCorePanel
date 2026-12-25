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
features=(--app-users --apps --store)
bash deploy/install-ubuntu.sh --dry-run "${features[@]}" | tee /root/ccp-ci/plan
grep -F 'Web: reuse' /root/ccp-ci/plan
test ! -e /etc/cloud-core-panel
umask 077
{ printf 'ciadmin\n'; openssl rand -hex 8; } > /root/ccp-ci/test-admin
bash deploy/install-ubuntu.sh --install "${features[@]}" --admin-file /root/ccp-ci/test-admin
sha256sum -c /root/ccp-ci/original.sha256
check_site
systemctl is-active nginx.service cloud-core-web.service cloud-core-panel.service
test ! -e /etc/cloud-core-panel/private-web-only
test ! -e /etc/phpmyadmin/conf.d/99-cloud-core.php
if bash deploy/install-ubuntu.sh --dry-run; then exit 1; fi
check_site
printf '%s\n' 'Existing website and panel verified.'
