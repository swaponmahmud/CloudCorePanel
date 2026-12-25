# Cloud Core App Store on Ubuntu

The store manages packages on the **same Ubuntu host as the panel**. Use a dedicated Ubuntu Server 22.04 or 24.04 installation with systemd, a working APT configuration and the distribution's `/usr/bin/python3`. Restrict panel access to trusted administrators over HTTPS. Test on a disposable VM and verify backups before enabling production changes.

The store maps 33 apps across two releases. Ubuntu 22.04 has 31 mappings and Ubuntu 24.04 has 32. Availability depends on the release, repositories, package versions, holds, service conflicts and installation records.

## Enable on a dedicated server

1. Follow [agent/README.md](agent/README.md) for the dedicated panel account, exact sudoers command and panel management setting. The store extends the authority of that account to install, update and remove approved software. Never grant it direct access to `apt`, `dpkg`, `systemd-run` or unrestricted Python.
2. Review APT sources, signing keys, local hooks and repository policies as root. Use signed Ubuntu repositories for this release. Some apps require `universe`. Keep these settings and privileged helper paths under root control. The store adds no repositories or keys. An index refresh contacts the existing configured sources.
3. Install matching helper files from a trusted release directory while no jobs are running. For a first installation, prepare private state storage and enable the feature last.

```sh
sudo apt-get install --no-install-recommends python3-apt
/usr/bin/python3 -I -c 'import apt, apt_pkg'
sudo install -d -o root -g root -m 0755 /usr/local/lib/cloud-core-panel /etc/cloud-core-store
sudo install -o root -g root -m 0644 agent/panel_agent.py agent/store_jobs.py agent/ccp_store.py /usr/local/lib/cloud-core-panel/
sudo install -d -o root -g root -m 0700 /var/lib/cloud-core-store
printf 'enabled\n' | sudo install -o root -g root -m 0644 /dev/stdin /etc/cloud-core-store/enabled
```

The marker must contain `enabled` with an optional trailing newline. Root must own it with mode `0644`. The helper rejects symlinks and writable ancestors. It also checks common paths for competing hosting stacks. Keep existing hosts managed by those products separate.

4. Test **status** through the normal management entry point. This reads package inventory without installing software.

```sh
printf '%s\n' '{"action":"store","payload":{"op":"status"}}' | sudo -u ccpanel /usr/bin/sudo -n /usr/bin/python3 -I /usr/local/lib/cloud-core-panel/panel_agent.py --manage
```

Check `ready` and `warning` in the result. Refresh package indexes from the store to pick up newly published versions. An index refresh leaves installed versions unchanged.

5. Enable both settings in the dedicated panel PHP-FPM pool on the same server.

```ini
env[CCP_MANAGE] = 1
env[CCP_STORE] = 1
```

Validate and reload the matching PHP-FPM service. For a loopback staging process, set both environment variables to `1` before starting that process. Sign in as the panel administrator and open **App Store**. Verify the host name and **Package management enabled** indicator before making a change. Restore the previous environment settings and remove the root-controlled enable marker to revoke package access after pending jobs finish.

## What an action changes

- **Install** uses the host's APT candidate with required dependencies. APT recommendations and suggestions are disabled. Review the proposed changes and space requirement.
- **Update** requires a newer candidate. Updating a pre-existing package does not give the panel permission to remove it.
- **Uninstall** requires a matching installation receipt, version and dpkg file record. The store removes only the selected package. It requests neither purge nor automatic dependency removal. External updates, reinstalls or restoring from backup can invalidate receipts. Leave removal to the host administrator in that case.

The worker resolves dependencies again under the package lock and checks the plan fingerprint before committing. Held or protected packages, downgrades, additional removals and unapproved origins block the transaction. Downloads require trusted Ubuntu `main` or `universe` candidates for the active release. The worker requests preservation of locally modified configuration files during package prompts and checks the installed version afterwards.

**A successful job verifies package state.** Maintainer scripts can still change configuration, start or restart services and affect access. Use a maintenance window, restrict inbound ports, verify a restorable backup and retain console access. Check the application, listeners, authentication, TLS and relevant sites afterwards. Automatic checks for conflicting ports, files and hosting configurations cannot detect every deployment.

| Application | Ubuntu 22.04 | Ubuntu 24.04 |
| --- | --- | --- |
| Nginx | `nginx-core` | `nginx` |
| MariaDB | `mariadb-server-10.6` | `mariadb-server` |
| PostgreSQL | `postgresql-14` | `postgresql-16` |
| PHP-FPM | `php8.1-fpm` | `php8.3-fpm` |

See [agent/ccp_store.py](agent/ccp_store.py) for all package mappings. The store targets service packages where a metapackage could otherwise leave a service installed. A dependency on another web server or database may require installing the prerequisite separately.

- Keep the default `pure-ftpd.service` masked before installing Pure-FTPd. On a fresh host use `sudo systemctl mask pure-ftpd.service`. Configure the separate TLS listener using [FTP.md](FTP.md).
- Verify database accounts, network restrictions and web server routing separately for phpMyAdmin. Check database and queue backups before any change.
- Configure credentials and destinations separately for `rclone`, `s3cmd`, `lftp` and `ddclient`. A package installation alone does not connect cloud accounts.
- Check site compatibility, rules and logging when enabling the Nginx ModSecurity module. A missing Ubuntu package remains unavailable.

## Recovery and verification

Jobs run in a systemd unit even if the browser closes. Wait for the current job to finish. After failure, inspect actual package state, `/var/log/dpkg.log`, APT logs and `journalctl -u 'ccp-store-*'`. An interrupted transaction can leave partial changes. Resolve broken dependencies or pending dpkg configuration on the host before retrying. Keep the package manager's locks in place.

Root-only state lives under `/var/lib/cloud-core-store/`. The file `managed.json` tracks verified installations and `jobs/latest.json` holds the latest operation. Back up state with the matching system snapshot. Avoid editing receipts or copying them between machines. To disable package management after jobs finish, rename `/etc/cloud-core-store/enabled` to an unused name in the same directory. Packages and data remain installed.

Run `python3 -I -B -W error tests/test_store_agent.py` for the offline fixture suite. Before production deployment, use a disposable Ubuntu VM where `htop` is absent. Review the plan, install, compare the result with `dpkg-query -W htop` and test removal. Test an update when a newer trusted candidate exists. Verify that a pre-existing package has no removal permission.

Implementation references include [APT cache and commits](https://apt-team.pages.debian.net/python-apt/library/apt.cache.html), [package versions and origins](https://apt-team.pages.debian.net/python-apt/library/apt.package.html) and [APT locks](https://apt-team.pages.debian.net/python-apt/library/apt_pkg.html#locking).
