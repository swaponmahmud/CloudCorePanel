# Websites in Cloud Core Panel

For live PHP, WordPress, application and security operations, open [Deployments](DEPLOYMENTS.md). Website settings record a target while Deployments reads the actual managed Nginx configuration.

## Create and organize drafts

An administrator can add up to 50 domains in a batch. Each valid domain gets its own website record and a private folder at `sites/<domain>` in Files. Use one host name per entry, such as `shop.example.com`. Convert internationalized domains to Punycode first. The panel reports duplicates and invalid entries individually and keeps successful drafts. Archived domains remain reserved.

Website defaults affect new drafts. The optional starter creates `index.html` from an HTML template up to 64 KiB, replacing `{{domain}}` with the normalized domain. Existing files stay intact. Review the template and any existing files before publishing.

Project type, PHP version, category and expiration date are inventory fields. The PHP list includes Static drafts. Choosing a version records the desired runtime only. Auto SSL can separately create a managed Nginx site when public DNS is ready. It does not publish your files or edit public DNS. Expiration dates do not suspend sites. Existing sites start in the Default category with a Static runtime and no expiry.

The activity view shows up to 100 matching events from the retained panel audit history. It covers actions such as creating a website, editing a draft and restoring a backup. This history does not measure web traffic.

## Site tools and request counts

On managed Ubuntu, configure [Auto SSL](SSL.md) once before creating websites. **Add site**, **Batch create** and **Create for Git** then default to requesting HTTPS. Clear **Auto SSL** to keep a site private. Sites added by resellers or through DNS Manager start as private drafts. A separate **www** website takes priority over a requested alias when it is already registered. A working alias stays attached to its current site.

**Add site** can also register an FTP account or create an independent database. Activate FTPS separately. Optional operations run after the site exists, and the dialog reports failures without discarding the site. **Create for Git** asks the Git helper to commit the starter page. **Deploy to Nginx** opens the existing static site confirmation on a managed Ubuntu host. Website DNS records remain local until you publish them independently.

The **Requests** column is optional. Set `CCP_SITE_LOGS` to an absolute, dedicated log directory readable by the panel and writable only by the log producer. The panel ignores a directory it can write to. Use a regular file named `<domain>.access.log` in Apache Common or Combined format for each website. The panel reports only counts for the last 24 hours in hourly buckets. It reads the final 512 KiB per file. A plus sign indicates a partial sample and a dash indicates unavailable data. The **WAF** link opens this website’s security settings. Review server configuration and rules before enabling it.

## Protect a draft

The website backup action saves the contents of one private draft to a ZIP under `CCP_DATA/site-backups`. The archive contains a `site/` folder. Download a copy to protected storage before deleting a backup. The ZIP is unencrypted. Site backups remain until explicitly removed, so monitor free disk space.

- Creating and restoring require PHP ZipArchive and an active website.
- Each ZIP supports 1,000 entries including folders, 8 MiB per file and 16 MiB of uncompressed data overall. Links, device files and paths outside the workspace limits are rejected.
- Restore accepts only a backup registered to that website. The panel checks the archive digest, validates its entries and extracts into private staging. It automatically saves the existing draft before switching folders. Select that automatic backup to undo a restore.
- Restore replaces the complete draft directory, including files added after the selected backup. A missing draft can be restored without an automatic backup.
- Archived websites retain their backup list and downloads. Confirmed deletion permanently removes the selected backup.

The ZIP excludes database content, panel settings, certificates, Git history, public files and files outside this draft. Restoring a draft does not republish the site. The [full panel backup](BACKUPS.md) includes the workspace and the index of site backups. Store the separate `site-backups` directory alongside your panel backup if you need the historical ZIP files.

## Verify locally

Run `php tests/site_metrics.php` to check traffic counts and `php tests/sites_manager.php` to check website workflows. The website test creates a temporary private data directory, turns off server management, and removes its fixtures after the PHP child process releases SQLite.
