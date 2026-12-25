# Optional MySQL and MariaDB databases

The **Databases** page includes private SQLite files and optional local MySQL or MariaDB. SQLite works independently. Opening the list reads the panel inventory and recent metadata. **Tables** reads the live schema.

The [Ubuntu installer](INSTALL-UBUNTU.md) prepares a local MariaDB socket, a service account, a separate phpMyAdmin pool and daily live backups. Its optional `--app-users` flag supports [WordPress](WORDPRESS.md). The WordPress-specific account also receives CREATE, ALTER, INDEX and DROP within its new database. The panel keeps that user outside the general password and grant editor. The application reads its credentials from the private site configuration.

## Enable in staging

Use a dedicated, non-root local account restricted to creating databases and tables in the panel's `ccp_` namespace and reading schema metadata. Restrict grants to that literal prefix, including the underscore. Use a separate application account for data access. Keep credentials in the operating system's protected service configuration and outside the application files and web root.

| Environment variable | Required value |
| --- | --- |
| `CCP_MYSQL_DSN` | A local PDO connection string such as `mysql:host=127.0.0.1;port=3306;charset=utf8mb4`. On Linux a Unix socket such as `mysql:unix_socket=/run/mysqld/mysqld.sock` is also supported. |
| `CCP_MYSQL_USER` | Dedicated non-root database account |
| `CCP_MYSQL_PASSWORD` | Password of that account, supplied privately |

Restart the panel after setting all three variables. Select **Databases → MySQL → Add DB**. A name such as `customer_portal` creates `ccp_customer_portal`. Use up to 60 lowercase letters, digits and underscores, starting with a letter. Choose `utf8mb4` for new projects or `latin1` for legacy applications. Existing database names are rejected.

Creation adds an empty internal table with a random `_ccp_owner_` suffix marker. Preserve this table when making backups. The panel checks the marker before inspecting the application schema or creating a table. Removing it or pointing the panel to a different MySQL instance can interrupt management. A failure after database creation may leave an unregistered database behind because MySQL DDL commits independently of the panel's SQLite inventory. Inspect the server before retrying.

**Tables → Create table** creates an InnoDB table with a generated unsigned BIGINT primary key named `id`. Application columns can use INTEGER, REAL, TEXT, BLOB and NUMERIC. The panel maps REAL to DOUBLE and NUMERIC to DECIMAL(20,6). Schema display is limited to 5,000 columns per database.

**Sync all** refreshes the server version, approximate table and index sizes, character sets and table counts for active, registered databases. It verifies the ownership marker on each MySQL schema. A missing marker, missing SQLite file or failed connection produces a warning. This action never adopts unrelated databases on the host. The last sync time describes the refresh attempt. A cached version alone does not guarantee a live connection.

**Archive** moves the panel entry to **Recycle Bin**. **Restore** makes it active again. Files, schemas, grants and login credentials stay in place. Removing the service configuration leaves saved MySQL records visible with setup instructions.

## Optional application accounts

Leave `CCP_MYSQL_APP_USERS` unset to manage users directly on the host. Enabling this feature requires the service account to have `CREATE USER` and sufficient grant authority for the selected data privileges in the managed namespace. Database account administration is a powerful server privilege. Review this access on a dedicated staging server before using `CCP_MYSQL_APP_USERS=1`. Keep the default on shared servers if this privilege is inappropriate. Database-level delegation should match the literal `ccp_` prefix. Granting access to application users is disabled when MySQL `partial_revokes` is enabled.

When enabled, **Create a local application user** in **Add DB** accepts a 1–18 character lowercase name starting with a letter. Digits and underscores are allowed. The final account is `ccpu_<name>_<8 random hex characters>@localhost`. Save the displayed username and the password in your password manager. Use 12–64 printable ASCII characters, excluding spaces, quotes and backslashes. The panel keeps only the username and permission in inventory and never returns the password.

| Permission | Scope |
| --- | --- |
| Read only | `SELECT` on the new database |
| Read and write | `SELECT`, `INSERT`, `UPDATE` and `DELETE` on the new database |

Application users receive no schema creation, deletion or grant authority. If account provisioning is interrupted, the database may already exist. Check the displayed username and database on the host before retrying. The panel never drops an account automatically.

**Change password** and **Change permissions** require the current application password. The panel checks the stored username, localhost login, ownership marker and effective grants first. Resolve forgotten passwords or externally modified grants with the host administrator. Root password changes and remote connections stay outside this workflow.

Set `CCP_PHPMYADMIN_URL` to an existing trusted HTTPS URL such as `https://tools.example.test/phpmyadmin/` for an optional shortcut. Only `localhost` and `127.0.0.1` can use HTTP. Credentials, queries and fragments are rejected. Sign in separately at the destination.

## Backups and checks

**Panel ZIP backups contain MySQL inventory metadata only.** Back up and restore MySQL data and ownership markers separately using your server's existing database backup procedures.

- **MySQL → Export SQL** downloads a portable copy of standard panel-created InnoDB tables and rows. The service needs read access to these tables. The export limit is 100 tables, 50,000 rows and 8 MiB of SQL. Use an empty destination database with the same character set. The export rebuilds standard column definitions and excludes the ownership marker, account information, custom indexes, triggers, routines and other server objects. Keep using native server backup tools for recovery.
- **SQLite → Download** supports standalone files up to 8 MiB. **Import database** accepts a trusted panel-format UTF-8 SQLite file up to 2 MiB and 100 standard tables, under a new name. It validates the file read-only, rejects WAL mode, views, triggers and custom indexes, and never replaces existing data. Use native tools for larger files, other schemas and SQL imports.

Run `php tests/db_manager.php` and `php tests/mysql.php` for isolated validation with temporary SQLite files, in-memory metadata and simulated MySQL statements. The checks make no connections to MySQL or MariaDB. Validate actual privileges, login, password rotation, sync and backup recovery in staging before placing production data on the server.
