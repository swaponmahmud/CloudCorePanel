# Cloud Core Panel on a fresh Ubuntu server

The installer targets **Ubuntu Server 22.04 or 24.04 with systemd**. Use a fresh, dedicated virtual machine. Capture a VM snapshot first and keep SSH and console access available. Existing hosting stacks, panel directories, database files, active listeners or conflicting service accounts stop the installer. Use the manual guides for an existing server. This script is a first installation, with no upgrade or uninstall mode.

### Single-command installation

Use a **fresh Ubuntu Server 24.04 LTS VM** with systemd, Ubuntu Universe, curl and sudo. Take a snapshot and open an interactive SSH terminal. The same installer supports Ubuntu 22.04. Keep existing aaPanel or production servers separate.

```bash
curl -fsSL https://raw.githubusercontent.com/swaponmahmud/CloudCorePanel/main/install.sh | sudo bash
```

The [bootstrap](install.sh) fetches the public v0.6.0 release at [5a76e51](https://github.com/swaponmahmud/CloudCorePanel/commit/5a76e51628294826803e40311a4d144b9e54dce9), checks the commit and installer SHA-256, then performs the host checks and full installation with `--app-users --store --apps`. This includes the global MariaDB `CREATE USER` permission described below. Missing bootstrap tools can be installed from the configured APT sources. The release needs no GitHub token. Enter the panel username and password at the terminal prompts. Use a unique 16-character password.

To inspect the script first, open [install.sh](install.sh). To verify just the download on a machine with Git and CA certificates, replace `sudo bash` with `bash -s -- --verify`. For host checks only, replace it with `sudo bash -s -- --dry-run`. Dry run requires the prerequisite tools and does not install packages.

On success, **skip steps 1 and 2** and continue with [the SSH tunnel](#3-connect-from-your-computer). The server panel stays on loopback port 2087 and phpMyAdmin on 2088. Authorize Auto SSL in SSL Certificates after login. After a partial installation, inspect the error and restore the pre-install snapshot before retrying.

## 1. Prepare the release

Use the complete trusted release. Extract it as root under `/root/CloudCorePanel` without symlinks. The release and all its parent directories must be root-owned with no group or other write access. Keep Ubuntu's signed repositories including Universe available. The installer uses the configured APT sources, adds no keys or repositories and expects the normal Server utilities including `python3`, `openssl`, `iproute2` and `debconf`. Verify the repositories, signing keys and hooks before proceeding.

The initial host check performs no package refresh or installation. From a root shell on the VM, run

```sh
cd /root/CloudCorePanel
bash -n deploy/install-ubuntu.sh
bash deploy/install-ubuntu.sh --dry-run --app-users --store --apps
```

Check the proposed changes. Ports 80 and 443 will serve hosted sites. The panel and phpMyAdmin bind exclusively to IPv4 loopback. MariaDB uses a local Unix socket. The installer leaves SSH and firewall rules unchanged. Review inbound rules for your own domains and administrative network.

## 2. Install

Run this in the same root shell to enable all three optional features.

```sh
bash deploy/install-ubuntu.sh --install --app-users --store --apps
```

Choose a new administrator username and enter a unique password twice. The installer uses the existing 6–16 character panel rule. Choose all 16 characters and enable two-factor authentication after login. The administrator is registered before Nginx starts. For unattended deployment, `--admin-file /root/ccp-admin` accepts a regular, root-owned file with mode 0400 or 0600 containing exactly two lines, username first and password second. Place it under a protected root-owned directory. The installer leaves that file in your custody. Do not pass credentials on the command line.

| Option | Effect |
| --- | --- |
| `--install` | Installs Nginx, PHP-FPM, CLI, PHP modules, MariaDB, phpMyAdmin, Git, Certbot, DNS tools and timers. Creates the panel administrator and sets up a private database connection. |
| `--app-users` | Allows the panel to create local database users for applications and WordPress. Grants the service user global `CREATE USER`, plus `CREATE`, `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `ALTER`, `INDEX` and `DROP` with grant authority inside the literal `ccp_` namespace. Reserve this option for a dedicated server. Without it the service receives only `CREATE` and `SELECT` inside that namespace. |
| `--store` | Enables the [Ubuntu App Store](STORE-UBUNTU.md), including package installation, upgrades and removal subject to the store safeguards. |
| `--apps` | Installs Ubuntu's Node.js, Gunicorn and Python venv packages. Check their versions against your applications. Deploy Go services as compiled Linux executables. |

Ubuntu 22.04 uses the distribution PHP 8.1 packages. Ubuntu 24.04 uses PHP 8.3. Verify PHP and WordPress support requirements before selecting a deployment target. The installer configures only the distribution's native version. The WAF option on Ubuntu 24.04 also requires the optional Ubuntu packages `libnginx-mod-http-modsecurity` and `modsecurity-crs`. Review those separately before enabling enforcement. Mail, FTPS, public DNS and hosted-site certificates require their own setup.

## 3. Connect from your computer

From a trusted workstation replace `user@server` with the account and address you normally use for SSH. Use both local forwards in one session.

```sh
ssh -N -L 127.0.0.1:2087:127.0.0.1:2087 -L 127.0.0.1:2088:127.0.0.1:2088 user@server
```

- Open [Cloud Core Panel](http://127.0.0.1:2087/) using exactly `127.0.0.1`. If port 2087 is in use on your workstation, change the first local port to 12087 and visit `http://127.0.0.1:12087/`.
- Open [phpMyAdmin](http://localhost:2088/) using exactly `localhost` and a local database account. Ensure localhost resolves to IPv4 loopback. Cookie authentication requires a separate database login. Root, the service account and passwordless login are blocked in this configuration.
- The two host names separate browser cookies. Keep both ports off public interfaces. The SSH tunnel protects traffic between your workstation and the server.

## 4. Verify and operate

The installer checks PHP syntax, the MariaDB service identity through PDO, Nginx and PHP-FPM configurations, the backup and Auto SSL workers, timer states and local HTTP responses. A read-only status request verifies that the panel user can reach the installed certificate helper through its restricted sudo rule. Verify the end-to-end behavior in a staging VM before using production data.

```sh
sudo nginx -t
sudo systemctl status cloud-core-panel.service nginx.service mariadb.service
sudo systemctl list-timers 'cloud-core-*'
sudo ss -ltn
sudo journalctl -u cloud-core-panel.service -u cloud-core-autossl.service -u cloud-core-renew.service -u cloud-core-live-backup.service
```

In **Databases → MySQL** run **Sync all**, then create a test database and verify it via phpMyAdmin.

### Enable Auto SSL for new websites

1. Point the domain's public A and any AAAA records to this server. Do the same for the optional `www` alias. Allow HTTP on port 80 for certificate validation and HTTPS on port 443 for every published address. The installer adds IPv6 default listeners when IPv6 is enabled. The panel and phpMyAdmin remain on IPv4 loopback.
2. The helper checks DNS through the server's resolver with `dig` from `bind9-dnsutils` and inspects network interfaces with `ip` from `iproute2`. For a server behind NAT, have the host administrator create `/etc/cloud-core-panel/ssl-public-ips` as a regular file owned by root with mode 0600. Enter one public IP per line. Lines starting with `#` are comments. List only addresses that forward ports 80 and 443 to this host. Check each forwarding rule from outside the network.
3. In **SSL Certificates**, enter your contact email, review the Let's Encrypt subscriber agreement, authorize automatic deployment for domains you control and choose your `www` and HTTPS redirect defaults. Installation leaves this decision to the administrator.
4. In **Websites**, add a test domain with Auto SSL enabled. Check the job in **SSL Certificates**. Verify each requested hostname from an external client and confirm that the desired redirect works. Configure the site's PHP runtime as needed.

[SSL.md](SSL.md) covers issuance and renewal checks. Use `/var/lib/cloud-core-certbot-logs` as the Certbot log directory with this installer. The renewal service returns a failure if Certbot fails. A successful renewal triggers a validated Nginx reload. If the reload fails, a marker in `/var/lib/cloud-core-certbot` keeps the reload pending. The service retries it after Certbot succeeds and reports a failure if it still cannot reload. Inspect the service journal, correct the cause and verify the certificate actually served.

| Location or unit | Purpose |
| --- | --- |
| `/opt/cloud-core-panel` | Root-owned application code |
| `/var/lib/cloud-core-panel` | Private panel storage owned by `ccpanel` with mode 0700 |
| `/etc/cloud-core-panel/panel-fpm.conf` | Root-only configuration with service credentials. Keep its contents private. The management pool uses a separate PHP-FPM master. |
| `/usr/local/lib/cloud-core-panel` | Root-owned helpers. The exact sudo rule grants only the isolated management dispatcher. |
| `/var/www/cloud-core-panel` | Published sites, separate from private drafts |
| `/var/lib/cloud-core-site-logs` | Per-domain Nginx logs with rotation and restricted panel access |
| `cloud-core-autossl.timer` | Starts the `ccpanel` worker after boot and about a minute after each completed run. The worker processes due jobs, including retries. |
| `cloud-core-renew.timer` | Checks existing certificate lineages twice a day with randomized delay |
| `cloud-core-panel-backup.timer` | Runs the [private ZIP worker](BACKUPS.md) every 15 minutes. Choose the daily schedule in **Backups**. |
| `cloud-core-live-backup.timer` | Daily live website and MariaDB backup at approximately 03:40 server time, stored in `/var/backups/cloud-core-panel`. Check the journal and test recovery. |

Keep separate protected off-host copies, including host configuration and certificates. Check storage capacity and perform a restore rehearsal before placing the server in service.

If installation fails, review the specific error and system journal, then restore your pre-install snapshot before retrying. The script temporarily prevents stock package services from auto-starting. If interrupted by power loss, inspect `/usr/sbin/policy-rc.d` and compare it with `/etc/cloud-core-panel/no-start` before further package operations. Existing package policies are preserved by the initial refusal to install over them.

## Offline verification

Run `python3 -I -B tests/test_installer.py` with PHP CLI available. This checks the installer contract, worker and timer settings, PHP 8.1 upload fallback and administrator bootstrap in an isolated database. On POSIX it also checks Bash syntax, argument handling and reload recovery with simulated service commands. Ubuntu service startup, distribution package changes and ACME requests require separate VM testing.

Reference documentation covers [Ubuntu PHP packages](https://packages.ubuntu.com/php-fpm), [Ubuntu phpMyAdmin packages](https://packages.ubuntu.com/phpmyadmin), [PHP-FPM settings](https://www.php.net/manual/en/install.fpm.configuration.php), [Nginx FastCGI](https://nginx.org/en/docs/http/ngx_http_fastcgi_module.html), [MariaDB grants](https://mariadb.com/docs/server/reference/sql-statements/account-management-sql-statements/grant) and [phpMyAdmin server configuration](https://docs.phpmyadmin.net/en/latest/config.html).
