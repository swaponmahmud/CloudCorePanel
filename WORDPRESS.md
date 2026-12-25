# Install WordPress on a managed Ubuntu website

## Requirements

Use a dedicated staging host first. Enable the Ubuntu management agent. Install `ccp_wordpress.py` alongside `panel_agent.py` as a root-owned file with mode `0644` and traversable, root-owned parent directories. Install Python 3, CA certificates, Nginx and the same PHP release for CLI, FPM and the MySQL extension. The PHP XML, cURL, GD, mbstring, intl and ZIP packages support common WordPress features. Use a PHP version compatible with the current stable WordPress release.

Configure a local MySQL or MariaDB server through `/run/mysqld/mysqld.sock`, using the [dedicated service account](MYSQL.md) with application users enabled. Grant the service account authority to create application users and delegate SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX and DROP only in the managed database namespace. A WordPress user receives these privileges on its own generated database. Password rotation for this user needs a coordinated update to `wp-config.php` on the host.

## Installation

1. Create a website under **Websites**, deploy its managed Nginx site, point its public DNS at the host, and issue a valid HTTPS certificate. Confirm the domain serves your site.
2. Open the site's deployment controls and choose WordPress. Select the PHP version, enter a title, choose a unique administrator login, provide the email address and save the new password in your password manager. Review and confirm the change.
3. After activation, sign in at `https://your-domain/wp-admin/`. Check **Tools → Site Health**, update the site, and test the front page, login and media uploads. Configure outbound email separately.

Installation contacts WordPress.org over HTTPS to select a stable release and obtain its ZIP and published SHA-1 integrity checksum. The installer accepts downloads only from WordPress.org and its API and download hosts. WordPress and the PHP installer run as the website's dedicated Unix account. They use the local database socket. The installer suppresses setup email. Site and database passwords travel through local pipes, outside the command line.

The installer requires a new panel database containing only its ownership marker. It stages the site under a private directory, writes a mode `0600` configuration, initializes the administrator, verifies that login and promotes the completed site to `/var/www/cloud-core-panel/<domain>/wordpress`. The existing `public` folder and panel draft stay separate. Switching the runtime changes what Nginx serves.

## Recovery

The installer refuses to replace an existing WordPress tree. If activation fails after installation, review Nginx and PHP-FPM and activate the existing WordPress site. If setup fails after database provisioning, inspect the retained database and local account before retrying. The installer never drops these resources. Keep protected copies of the published tree, uploads, database and configuration together. A private draft ZIP does not contain the WordPress installation.

Run `python3 -I -B tests/test_wordpress.py` for isolated fixtures. Validate the real site and restore process on an Ubuntu staging server before relying on them.

## References

- [WordPress release archive and checksums](https://wordpress.org/download/releases/)
- [WordPress installation API](https://developer.wordpress.org/reference/functions/wp_install/)
- [WordPress system requirements](https://wordpress.org/about/requirements/)
