# Cloud Core Panel

A hosting workspace and host monitor with one administrator and restricted reseller logins. Version 0.6.0 runs on Windows or on a local Ubuntu host. The PHP app uses SQLite. The optional Ubuntu App Store uses the system `python3-apt` package. No npm or Composer install is needed. See [the Bangla introduction](START-HERE-BN.md).

## Ubuntu deployment

Ubuntu Server 22.04 and 24.04 are supported. Back up your sites and databases, take a VM snapshot, and use an interactive SSH session with systemd, Universe, curl and sudo.

```bash
curl -fsSL https://raw.githubusercontent.com/swaponmahmud/CloudCorePanel/main/install.sh | sudo bash
```

[Review the script](install.sh) or [check the options](INSTALL-UBUNTU.md#single-command-installation) before starting. Compatible Ubuntu packages are reused and updated through APT. Missing packages are installed. No GitHub credentials are needed. The panel uses a private Nginx master and PHP pools on loopback ports 2087 and 2088. [Connect through SSH](INSTALL-UBUNTU.md#3-connect-from-your-computer) after setup.

Use `sudo bash -s -- --dry-run` instead of `sudo bash` to preview the detected services. Existing sites and databases are not imported. On shared database hosts, application-user creation needs explicit opt-in. An incompatible public web stack keeps its ports and the installer starts the private panel without public deployments or Auto SSL. See [coexistence and limits](INSTALL-UBUNTU.md#existing-services) and [deployments](DEPLOYMENTS.md).

## Windows quick start

1. Double-click **Start-Panel.cmd**. Keep the console open while using the panel. By default the dashboard opens at [http://127.0.0.1:2087/](http://127.0.0.1:2087/).
2. Select **Set up admin**. Use a unique 3–32 character username and a password of 6–16 characters. The same range applies when changing the administrator password in Settings. Existing logins keep working. On a fresh installation, anyone with local access can see the initial monitor and register the first administrator. Complete setup promptly on a trusted machine.
3. In **Settings**, enable two-factor authentication. Add the manual time-based key to an authenticator app and verify a code. Store the setup key securely. There is no email recovery flow.
4. Open **Websites**, select **Add site**, enter a domain, keep **Create index.html** selected and confirm. Select the domain to preview your draft. Use the folder icon to edit `index.html`. Saving a file does not publish it.
5. Stop the server with Ctrl+C. Running the launcher again uses the same private data directory, `%LOCALAPPDATA%\CloudCorePanel`. Test files from development are excluded from the distribution.

The launcher expects Python 3.10+ and PHP CLI 8.2+ with PDO SQLite, ZipArchive and `proc_open`. Git and Docker are optional. If port 2087 is already occupied, choose another free local port with `CCP_PORT`. Run `Start-Panel.cmd --check` to test startup and shutdown without opening Chrome. The launcher uses PHP's built-in development server on loopback only. Keep it off public interfaces.

### What works

| Area | Scope |
| --- | --- |
| Dashboard | Local CPU, memory, system volume, uptime, network traffic, disk I/O, service summary and activity log. Live pages sample about every 3 seconds while visible. The database retains up to 24 hours of samples. Gaps mean the panel was inactive or data was unavailable. |
| App Store | [Browse 37 public software packages](APP-CATALOG.md), view official sources, pin apps and manage supported packages. See [App Store setup and limits](APP-STORE.md) before using package operations. |
| Website Statistics | Open an Apache or Nginx access log of up to 20 MiB directly in the browser. This feature is built into the panel. |
| Files | Private workspace, folders, upload and download up to 8 MiB subject to PHP limits, UTF-8 editor up to 512 KiB, rename, trash and restore. No direct access to arbitrary OS paths. |
| [Websites](SITES.md) | Sort, search and filter projects, create up to 50 domains at once, edit categories, preview a draft, download or restore per-site ZIPs and view activity. Project types, PHP versions and expiration dates are tracking fields. Open Deployments to apply server changes. | 
| [Deployments](DEPLOYMENTS.md) | Manage Nginx, switch installed PHP-FPM versions per website, install WordPress, serve applications, control host protections and request live backups. |
| [Databases](MYSQL.md) | Manage private SQLite databases and optional local MySQL or MariaDB schemas. Create tables, sync managed inventory, export standard tables and archive or restore registrations. Import a trusted SQLite backup under a new name. Optional application users have local, database-specific grants. Other engine tabs show availability. |
| DNS | Draft and validate records, then export BIND zones. Add a zone-root NS record before exporting. DNS changes require import into the authoritative service. |
| Git Manager | Local snapshots of each site's `index.html`. Inspect the latest 60 commits. Repositories are private and contain no configured remote. |
| Reseller Access | Provision a partner from the directory, set a website allowance, reset a password or suspend access. Each partner gets a separate website, HTML and DNS workspace. |
| Mail Server | [Postfix and Dovecot 2.3](MAIL.md) virtual mailbox provisioning on a configured Ubuntu host. Manage login suspension, reset and restoration. |
| FTPS Server | [Pure-FTPd](FTP.md) virtual users with explicit TLS and separate home directories on a configured Ubuntu host. |
| SSL Certificates | [Auto SSL on Ubuntu](SSL.md) supports automatic Nginx setup for new sites, DNS checks, optional www coverage, HTTPS redirects, retry, renewal and in-panel alerts. An administrator opts in once under **SSL Certificates → Set up Auto SSL**. |
| Users | Operating-system users remain directory entries. The panel does not grant shell access. |
| Backups | Verified ZIP snapshots of panel data, site drafts and hosted SQLite databases. Daily scheduling requires a separate worker. See [BACKUPS.md](BACKUPS.md) for retention, exclusions and recovery. |
| Server tools | Read-only diagnostic commands, process and service lists, PHP runtime and extensions, local Docker inventory when already accessible, network interfaces and mounted volumes. |
| Cloudflare | [API integration](CLOUDFLARE.md) for one account and zone. Browse DNS and tunnels, add or edit DNS records, create tunnels and optionally route a new hostname. Install the connector on the website host separately. |

After signing in, use the network chart to select an interface or the aggregate and switch between bytes per second and Mbps (1,000,000 bits per second). Interface history covers the last 15 minutes of available samples. Windows aggregate rates prefer active physical interfaces, with virtual-adapter totals as a fallback. Disk counters require support from Windows and the volume driver. Dashboard capacity is for the system volume. The uptime ring represents progress through the current 24-hour uptime cycle. This app does not install an always-on monitoring service.

## Upgrading and granting access

Back up the current private data and code before an upgrade. Replace the complete application together, then restart the panel and reload the browser. Existing administrator credentials, inventory and settings use the same private storage. New reseller tables are initialized as needed. Old inventory records grant no new rights automatically. Reinstall a matching version of the optional root-owned helper on managed hosts. The Windows launcher does not provision Linux services.

1. In **Resellers**, add a directory entry. In **Reseller Access**, select **Grant access** and choose a unique login, password and an allowance of 1–500 active websites. Share the credentials privately. The reseller signs in through the same panel URL. Use a dedicated protected HTTPS endpoint for authorized remote access.
2. Partners can register new domains, edit the latest private HTML draft up to 128 KiB, manage up to 100 draft DNS records per site and export BIND zones. They can change their own passwords. They cannot open the administrator file manager, services, API integrations, backups or other partner accounts. The administrator can also see and edit partner DNS drafts. Verify control of the domain and review all content before publishing.
3. **Reseller Access → Review HTML** shows the source. Import creates a new workspace `index.html`. If a file already exists, review the changes and merge the desired source manually in **File Manager**. Publication, live DNS changes and granting additional services are separate administrator actions.
4. Suspension and password reset invalidate previous reseller sessions. Archiving a reseller suspends login. Restore the entry and use **Resume** to permit access again. Suspension does not take down published websites or remove data. Archiving a mail or FTP entry also leaves live credentials in place. Suspend them in the respective server module first.

## Configuration

Provide overrides as environment variables before starting the app. Never put secrets or application data in a publicly served directory.

| Variable | Purpose |
| --- | --- |
| `CCP_DATA` | Absolute, private, writable directory outside all web roots. Web server and backup worker must use the same location. |
| `CCP_PORT` | Launcher port, default 2087. |
| `CCP_PHP` | Absolute PHP CLI executable if it is unavailable on PATH. |
| `CCP_PYTHON` | Python executable for the launcher or PHP-FPM. The launcher passes its interpreter to PHP. |
| `CCP_GIT` and `CCP_DOCKER` | Optional absolute paths to installed command-line tools. Avoid granting the web account Docker administrator privileges. |
| `CCP_HOST` | Exact approved HTTPS host, including a non-default port if present. Remote access otherwise remains disabled. |
| `CCP_MANAGE` | Leave unset for monitoring. Set to `1` only after installing and verifying the isolated Ubuntu helper. |
| `CCP_STORE` | Ubuntu requires `1` and [separate root setup](STORE-UBUNTU.md). On Windows, set `0` to disable portable operations on localhost. The catalog and public download links remain available. |
| `CCP_CF_ACCOUNT_ID`, `CCP_CF_ZONE_ID`, `CCP_CF_API_TOKEN` | Optional Cloudflare credentials for one zone. Configure the PHP process environment and enable PHP cURL. |
| `CCP_CF_WRITE` | A value of `1` permits confirmed API changes if the token has the required permissions. Defaults to read-only. |

## Ubuntu staging

Use an isolated test host and a dedicated non-root account. The installer uses the native Ubuntu PHP 8.1 or 8.3 packages. The Windows launcher requires PHP 8.2 or newer. The application expects `/usr/bin/python3` for the Linux agent. Give the panel account a private data directory with mode 0700 outside your web roots. Keep the application code read-only to the service user.

To test without changing existing Nginx, Apache or PHP-FPM configuration, run from a private project checkout as the panel user.

```sh
export CCP_DATA="$HOME/.local/share/cloud-core-panel"
python3 -I launch.py --no-browser
```

For first setup on another machine, forward the loopback port over SSH from your workstation, replacing `operator@server` with your own login. Open the forwarded address using `127.0.0.1`.

```sh
ssh -N -L 2087:127.0.0.1:2087 operator@server
```

For ongoing service use a dedicated PHP-FPM pool and HTTPS, preferably limited to an administrative network. Only expose the entry point `/index.php`, the root route and the bundled static assets. Deny all other paths. Use trusted server parameters for HTTPS and client IP, and do not expose any first-run loopback route via a proxy. The [example Nginx configuration](deploy/panel-nginx.conf.example) requires edits for your hostname, paths, certificates and pool socket. No configuration is installed automatically.

Read [agent/README.md](agent/README.md) for optional Nginx provisioning, the additional mail and FTPS helpers and allowlisted service restarts. Enabling management gives the dedicated panel account authority over the configured services and managed hosts. Test on staging and back up existing configuration before enabling it. HTML publishing serves static content. Use Deployments for server runtimes. Follow [SSL.md](SSL.md) to add HTTPS to a managed website.

## Tests

Run the following commands in the project folder. The HTTP suite starts its own disposable loopback instance. Agent tests use fixtures and mocked service calls. No test changes a running website or performs an actual service restart.

```text
python -I -B tests/panel.py
php tests/backups.php
php tests/mysql.php
php tests/db_manager.php
php tests/deploy.php
python -I -B tests/test_releases.py
python -I -B tests/test_wordpress.py
python -I -B tests/test_protection.py
python -I -B tests/test_installer.py
php tests/sites_manager.php
php tests/site_metrics.php
php tests/cloudflare.php
php tests/ssl.php
php tests/auto_ssl.php
php tests/catalog.php
php tests/store.php
python -I -B tests/test_store_agent.py
python -I -B tests/test_store_jobs.py
python -I -B tests/test_store_windows.py
python -I -B tests/test_mail.py
python -I -B tests/test_ftp.py
python -B -m unittest discover -s agent -v
```

Bundled Inter and Lucide assets retain their licenses in `assets/inter-LICENSE.txt` and `assets/lucide-LICENSE.txt`.
