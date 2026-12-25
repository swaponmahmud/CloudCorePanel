# Cloud Core Panel 0.6.0 deployment guide

## Before using a server

Start on an empty, disposable Ubuntu Server VM and follow [INSTALL-UBUNTU.md](INSTALL-UBUNTU.md). Use the complete release so the PHP adapter, installed Python helpers and unit templates agree. The fresh installer deliberately stops on occupied hosts. Keep your existing hosting panel and sites on their original server. Do not try to install the package over them.

On Windows, **Deployments** shows the controls and prerequisites in private mode. The admin user can still manage drafts and databases. Ubuntu actions run locally on the machine running the managed panel. This release does not control a remote server from the Windows launcher.

## Web server

1. Configure **SSL Certificates → Set up Auto SSL** once and verify both timers. Open **Websites → Add site**, enter a domain you control and choose its planned project and runtime. Keep **Auto SSL** selected. Point its public DNS to this server separately.
2. Wait for **Issued** in **SSL Certificates**. The worker creates the public Nginx placeholder under `/var/www/cloud-core-panel/<domain>/public` once DNS matches. Your website folder stays private. For manual deployment with Auto SSL off, select the domain in **Deployments** and use **Deploy HTTP**.
3. For static HTML, review the page in Websites and publish it from Preview. For PHP, select PHP and an installed PHP-FPM version, then choose **Apply runtime**. The Ubuntu App Store offers PHP 8.1 on 22.04 and 8.3 on 24.04. The agent also detects compatible host-provisioned PHP 8.1–8.5 packages with the standard Ubuntu configuration layout. Check the package support status for your server. The website target selector does not install extra versions or change the server's CLI.
4. Review your code in the private site folder. **Publish index.php** copies a single UTF-8 file beginning with `<?php`, at most 512 KiB, to the PHP site. It takes precedence over `index.html`. One replaced copy remains in the private panel data directory. Uploading unrelated files to File Manager does not publish them. Use the WordPress and Applications tabs for those workloads.
5. Under **SSL Certificates**, check HTTPS, expiry, www and redirect status. You can also queue an existing site or use **Issue certificate** manually on a managed Nginx site. [SSL.md](SSL.md) covers initial setup, renewal and troubleshooting.
6. Use [WordPress](WORDPRESS.md) for a fresh installation after HTTPS and local database provisioning are ready. Choose **WordPress · existing installation** in the runtime selector to return to an existing installation. Sign in to phpMyAdmin separately at the private endpoint in the Ubuntu guide. Keep WordPress and panel passwords separate.

Switching the runtime changes a live Nginx virtual host. The agent regenerates managed configurations, tests Nginx and restores earlier configuration on a failed reload. If a request times out or reports a rollback issue, refresh and inspect Nginx, service units and the site before retrying. A database or release may have already been created. Settings for external configurations remain under host administrator control.

## Applications

Use **Applications** to deploy trusted administrator code. Prepare all dependencies first. There is no automatic download of dependencies, compilation or execution of package installation scripts. Use a ZIP with the entry point at the top level. Limits are 32 MiB uploaded, 96 MiB expanded and 5,000 entries. Omit links, encrypted entries and system devices. Build for the target Ubuntu architecture and keep a copy of each release.

| Type | Entry point | Requirements |
| --- | --- | --- |
| Node.js | `server.js` | Use `process.env.CCP_SOCKET` as the Unix listener. Include production dependencies without symlinks. |
| Python | `wsgi.py` | Export a WSGI callable named `application`. Gunicorn binds the socket. Dependencies must be available to the service. |
| Go | `app` | Supply an executable Linux ELF binary. Listen on the Unix socket named in the `CCP_SOCKET` environment variable. |

The agent uses a dedicated site account, a fixed systemd unit, a private socket and Nginx. A successful socket check confirms that the program is listening. Verify application-level behavior after every deployment. Each site has one active application release slot. Replacing a release restarts its service and may interrupt traffic. The previous release is restored on startup failure. If the application starts but the later Nginx activation fails, inspect the running service and use the existing-runtime selector to retry.

Use a private repository or a separate protected backup for each application. Application files are served from a read-only release directory. Do not store persistent data or login secrets in the release ZIP. This setup is for trusted applications, with separate site users and shared host resources. Use distinct VMs for workloads that require stronger isolation.

## Protection and live backups

Read [PROTECTION.md](PROTECTION.md) before changing UFW, Fail2ban or the Nginx ModSecurity rules. UFW web access only adds 80 and 443 on an already active firewall. Review SSH and site access separately.

The Ubuntu installer enables `cloud-core-live-backup.timer`. It runs at 03:40 server time with a randomized delay of up to five minutes. **Live backups → Back up now** requests a run. Refresh to check the latest completed time. Inspect the unit journal and free disk space on the host. A completed set appears under `/var/backups/cloud-core-panel/<UTC timestamp>-<suffix>/`. Only seven completed sets are retained. Failure leaves earlier completed sets in place.

- Website archives cover existing `public`, `wordpress` and `application` directories under registered domain roots, including archived registrations. Link or special file detection stops the backup. Store server configuration and certificates separately.
- SQL files cover registered local MariaDB databases with matching ownership markers. The installer uses the standard local MariaDB root Unix socket for the scheduled host service. No root password is sent to the panel. Database users and grants require separate recovery.
- These archives contain plaintext secrets. Restrict host access and keep an encrypted off-host copy. Leave writes and schema migrations paused during a coordinated recovery snapshot. Database dumps and filesystem archives represent separate points in time.
- The separate [panel ZIP](BACKUPS.md) includes inventory and SQLite files. Enable its daily schedule in **Backups**. Keep matching inventory and live copies together.

For a recovery rehearsal, use a fresh, network-isolated VM. Read the manifest and inspect the archive entries. Restore into empty staging directories as an unprivileged account. Review source and credentials before serving any application. Restore the corresponding database and ownership marker, recreate the required database accounts and reconcile the inventory. Recreate site ownership, service configuration and certificates. Test permissions, login, HTTPS and a fresh backup before changing DNS. No automated restore overwrites a live site or database.

## Release checks

Run `bash -n deploy/install-ubuntu.sh` and the dry run in the installer guide. Run the test commands in [README.md](README.md) on Linux and verify the PHP and Python versions. On the disposable VM, verify both private logins, a managed PHP page, HTTPS issuance and renewal, one WordPress installation, each application socket, protection controls and recovery. Keep the live host unchanged until those checks pass.
