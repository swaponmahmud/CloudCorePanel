# Cloud Core Panel backups

Open **Backups → Create backup** after setting up the administrator. The panel writes a ZIP under `CCP_DATA/backups/` and shows the archive only after its consistency check succeeds. Downloading or deleting a ZIP requires the current administrator password. Deletion is permanent.

**Backups are unencrypted.** The panel database contains administrator and reseller password hashes, partner drafts and potentially two-factor authentication secrets. Restrict access to the private data directory and keep a protected copy on another host.

## Live server backups on Ubuntu

The [fresh Ubuntu installation](INSTALL-UBUNTU.md) also enables a separate systemd timer for published site directories and local MariaDB schemas. Use **Deployments → Live backups** to check the timer, request an immediate run and check the latest completed snapshot. Read the [recovery notes](DEPLOYMENTS.md) before relying on either type of backup.

## What the ZIP contains

| Entry | Contents |
| --- | --- |
| `panel.sqlite` | Panel settings, accounts, activity log and hosting inventory. MySQL and MariaDB data must be backed up separately. |
| `hosting-databases/` | SQLite snapshots for registered databases, including archived entries |
| `workspace/` | File Manager folders and regular files, including private website drafts |
| `manifest.json` | Panel version, UTC creation time, backup mode, file counts and sizes |

The [website backup tool](SITES.md) keeps historical ZIP files in `CCP_DATA/site-backups/`. A full panel backup includes the current website drafts and the database index of these archives. Save that directory separately if you need the archives after recovery.

Trash, session files, private Git repositories, deployment history, public Nginx files, server configuration and external services are excluded. Back up those resources separately. Avoid changing databases and files during a backup if they need to represent the same instant.

The panel database includes App Store pins and activity. The Windows `portable-apps` folder, Ubuntu packages and `/var/lib/cloud-core-store` are outside the ZIP. Protect app data and configuration in separate backups. Check the actual host and package versions before restoring any management state.

Also protect virtual mailboxes and their account file, FTPS homes and PureDB state, website certificate keys and renewal configuration, Cloudflare settings and external DNS separately. Restoring an old panel database can restore earlier reseller passwords, limits and access states. Review access before reconnecting the panel.

Each snapshot supports up to 96 MiB of input, 2,000 entries including folders, 32 workspace directory levels and 64 hosting databases. Links and special files stop the backup. Leave enough disk space for staged copies and the ZIP. The panel keeps five manual backups. Download and verify an older copy before removing it to free a slot. The daily worker rotates the newest seven daily backups independently.

## Daily schedule

1. Enable **Daily backups** and save the desired start time in the panel time zone. The default is 02:00 in Asia/Dhaka.
2. Configure the operating system to run the worker every 15 minutes. Saving the form alone leaves this step pending.
3. Run the task under the panel service account. Use the same private `CCP_DATA` directory and enable PHP ZipArchive and PDO SQLite for both web and CLI PHP.

### Ubuntu

Add the following to the panel account's crontab. Adjust both paths to your installation.

```cron
CCP_DATA=/var/lib/cloud-core-panel
*/15 * * * * /usr/bin/php "/opt/cloud-core-panel/backup-worker.php" --due
```

### Windows

In Task Scheduler, create a daily trigger that repeats every 15 minutes indefinitely. Set **Program/script** to the full path of `php.exe` and **Add arguments** to the following value for this project.

```text
"C:\laragon\www\CPANEL\backup-worker.php" --due
```

The scheduled account must see the same `CCP_DATA` as the web server. With default Windows settings this means using the same account, since the data path is under `%LOCALAPPDATA%\CloudCorePanel`.

## Verify and recover

Run `php backup-worker.php --due` from the project folder to check the schedule. It creates one daily archive on the first eligible run at or after the selected time. A successful check with nothing due exits silently. Use `php backup-worker.php --now` to create a manual archive immediately.

Reopen **Backups** to check the worker timestamp. **Worker active** means a check occurred in the past 30 minutes. Confirm the daily ZIP appears and review the activity log for failures. For an isolated self-test, run `php tests/backups.php`.

Recovery is manual. Verify the ZIP and inspect its manifest. Stop panel writes and scheduled jobs, preserve the current data directory, then restore the listed data entries into a fresh private directory outside the web root. Retain database filenames and folder structure, restore service-account ownership and restrict permissions. Test the recovered panel with the matching version, confirm administrator access and inspect representative files and databases before switching `CCP_DATA`. Resume the worker only after confirming the restored schedule.
