# Cloud Core Panel on Ubuntu Server

The installer supports **Ubuntu Server 22.04 and 24.04 with systemd**, including hosts with compatible Ubuntu packages. It performs a first Cloud Core Panel installation. It will not overwrite an earlier panel, take over a competing hosting panel or reset database credentials. Take a VM snapshot and independent site and database backups first. Plan a maintenance window for package updates.

### Single-command installation

Use an interactive SSH session with sudo, curl and Ubuntu Universe. Start with a non-installing check on a shared host.

```bash
curl -fsSL https://raw.githubusercontent.com/swaponmahmud/CloudCorePanel/main/install.sh | sudo bash -s -- --dry-run
```

Check the reported web and database modes, then install using the same public link.

```bash
curl -fsSL https://raw.githubusercontent.com/swaponmahmud/CloudCorePanel/main/install.sh | sudo bash
```

The [bootstrap](install.sh) checks a pinned commit and the SHA-256 of the installer before running it. The default flags are `--app-users --store --apps`. Shared database servers receive limited permissions by default. Enter the administrator name and a unique 16-character password at the terminal prompts. No GitHub credentials are needed.

To inspect the script first, open [install.sh](install.sh). To verify just the download on a machine with Git and CA certificates, replace `sudo bash` with `bash -s -- --verify`. For host checks only, replace it with `sudo bash -s -- --dry-run`. Dry run requires the prerequisite tools and does not install packages.

On success, **skip steps 1 and 2** and continue with [the SSH tunnel](#3-connect-from-your-computer). After a partial installation, inspect the error and restore your pre-install snapshot before retrying.

## Existing services

- **Package selection.** The installer lists installed and missing packages. It simulates targeted installation using configured APT sources with removals disabled. It requests updates for the named packages and installs missing dependencies while keeping local conffiles on conflicts. It does not run a full system upgrade. Held packages, unavailable candidates and unsafe transactions may block setup. Updated binaries in existing services may need a later maintenance restart.
- **Configuration backup.** Existing nginx, apache2, mysql, php and phpmyadmin configuration directories are archived with a package list in a root-only `/var/backups/ccp-preinstall.*` directory. Protect these archives. Back up site content and database data separately.
- **Web: reuse.** An active compatible Ubuntu Nginx continues to serve its existing vhosts. The installer preserves existing sites, pools and the default symlink. The same Nginx binary runs a separate `cloud-core-web.service` with its own configuration, PID, system user and loopback sockets. The panel and phpMyAdmin use their own PHP pools and private phpMyAdmin configuration. Existing content is not automatically imported.
- **Web: new.** If no existing web server is detected, the installer provisions Nginx with a reject-only default for unassigned hostnames.
- **Web: private.** If another service handles 80/443, or public Nginx is inactive or incompatible, the panel remains available through SSH. Public deployments and Auto SSL are paused. Check `/etc/cloud-core-panel/private-web-only` and resolve the public server arrangement before enabling website management. Existing stopped PHP pools are not automatically started.
- **Database.** A new installation uses MariaDB with networking disabled. With an existing distro MySQL or MariaDB, the installer leaves TCP and authentication settings alone. It checks the local root socket at `/run/mysqld/mysqld.sock`, write access, and the absence of conflicting `ccp_service` users and `ccp_` schemas. It provisions a restricted service identity only when these checks pass. If the service is inaccessible, foreign, read-only or has a namespace collision, the panel starts with SQLite and leaves the old data alone. No previous database is imported.
- **Blocking conflicts.** Keep ports 2087 and 2088 free. Previous Cloud Core installations, other panel managers, unsafe privileged paths, an existing package startup policy or incompatible APT transactions require separate review. Do not delete production files to pass these checks.

## 1. Prepare the release

Use the complete trusted release. Extract it as root under `/root/CloudCorePanel` without symlinks. The release and all its parent directories must be root-owned with no group or other write access. Keep Ubuntu's signed repositories including Universe available. The installer uses the configured APT sources, adds no keys or repositories and expects the normal Server utilities including `python3`, `openssl`, `iproute2` and `debconf`. Verify the repositories, signing keys and hooks before proceeding.

The initial host check performs no package refresh or installation. From a root shell on the VM, run

```sh
cd /root/CloudCorePanel
bash -n deploy/install-ubuntu.sh
bash deploy/install-ubuntu.sh --dry-run --app-users --store --apps
```

Check the proposed changes. The panel and phpMyAdmin bind exclusively to IPv4 loopback. SSH and firewall rules are unchanged. Review inbound rules for any domains you plan to publish.

## 2. Install

Run this in the same root shell to enable all three optional features.

```sh
bash deploy/install-ubuntu.sh --install --app-users --store --apps
```

Choose a new administrator username and enter a unique password twice. The installer uses the existing 6–16 character panel rule. Choose all 16 characters and enable two-factor authentication after login. The administrator is registered before Nginx starts. For unattended deployment, `--admin-file /root/ccp-admin` accepts a regular, root-owned file with mode 0400 or 0600 containing exactly two lines, username first and password second. Place it under a protected root-owned directory. The installer leaves that file in your custody. Do not pass credentials on the command line.

| Option | Effect |
| --- | --- |
| `--install` | Reuses matching Ubuntu packages, installs missing components, creates the panel administrator and connects to a compatible database when possible. |
| `--app-users` | Allow local application users on a newly provisioned database. This grants global `CREATE USER` plus rights with grant authority inside the `ccp_` namespace. Without it the service receives only `CREATE` and `SELECT` in that namespace. |
| `--shared-app-users` | Manual installation only. Add alongside `--app-users` to explicitly grant the global account-management privilege on a reused database. Avoid this on shared servers. WordPress provisioning requires app users. |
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

The installer checks PHP syntax, the private Nginx and PHP-FPM services, selected timers and local HTTP responses. When database administration is available it also tests the service identity over PDO. Check the relevant services for your web and database modes.

```sh
sudo nginx -t -c /etc/cloud-core-panel/private-nginx.conf
sudo systemctl status cloud-core-panel.service cloud-core-web.service
sudo systemctl list-timers 'cloud-core-*'
sudo ss -ltn
sudo journalctl -u cloud-core-panel.service -u cloud-core-autossl.service -u cloud-core-renew.service -u cloud-core-live-backup.service
```

When database provisioning is available, run **Databases → MySQL → Sync all**. Verify a test database using an authorized application login. Do not use the panel admin password for phpMyAdmin.

### Enable Auto SSL for new websites

These steps require public Nginx management. In private web mode the SSL timers remain off.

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
| `cloud-core-live-backup.timer` | Daily backups of panel-managed sites and databases around 03:40 server time in `/var/backups/cloud-core-panel`. Other databases and sites need their own backups. |

Keep separate protected off-host copies, including host configuration and certificates. Check storage capacity and perform a restore rehearsal before placing the server in service.

If installation fails, review the specific error and system journal, then restore your pre-install snapshot before retrying. The script temporarily prevents stock package services from auto-starting. If interrupted by power loss, inspect `/usr/sbin/policy-rc.d` and compare it with `/etc/cloud-core-panel/no-start` before further package operations. Existing package policies are preserved by the initial refusal to install over them.

## Offline verification

Run `python3 -I -B tests/test_installer.py` with PHP CLI available. This checks the installer contract, worker and timer settings, PHP 8.1 upload fallback and administrator bootstrap in an isolated database. On POSIX it also checks Bash syntax, argument handling and reload recovery with simulated service commands. Ubuntu service startup, distribution package changes and ACME requests require separate VM testing.

Reference documentation covers [Ubuntu PHP packages](https://packages.ubuntu.com/php-fpm), [Ubuntu phpMyAdmin packages](https://packages.ubuntu.com/phpmyadmin), [PHP-FPM settings](https://www.php.net/manual/en/install.fpm.configuration.php), [Nginx FastCGI](https://nginx.org/en/docs/http/ngx_http_fastcgi_module.html), [MariaDB grants](https://mariadb.com/docs/server/reference/sql-statements/account-management-sql-statements/grant) and [phpMyAdmin server configuration](https://docs.phpmyadmin.net/en/latest/config.html).
