# Cloud Core Panel App Store

Sign in as the panel administrator and open **Web & applications → App Store**. On a default Windows launch the direct address is [the local App Store](http://127.0.0.1:2087/#apps). Changes apply to the machine hosting this panel. Opening the catalog reads local state without requesting downloads.

## Get started

1. The host tab shows compatible software. **All platforms** includes other operating systems. Choose **Can install** to see the available actions on this machine. Select an app name to see its publisher, version, local copy, package and restrictions. The star adds a shortcut to the dashboard.
2. Choose **Install**. Check the host, package list, versions and warnings, then confirm once. Package tasks run in the background. Reopen the store to see the current task.
3. **Update app list** refreshes release information. Choose **Updates** to review and update an individual app. Review dependencies before confirming, especially on a server with live traffic.
4. To remove an eligible copy, open its details and select **Uninstall**. Back up configuration and app data first. Verify the new status and check any dependent sites or services.

A review belongs to one administrator session, application, operation and resolved plan. It expires after five minutes. Only the latest review in that session can run. A changed release or dependency list requires another review. The activity log records package requests and results when the panel observes them. One native package task runs at a time. An interrupted browser session can reconnect to the latest task.

## Which actions are available?

| Host | Available software | Requirements |
| --- | --- | --- |
| Windows x64 | PHP 8.2, 8.3, 8.4, 8.5, 8.6, Node.js LTS, embeddable Python and rclone | Localhost, Python 3.10+, HTTPS and a matching vendor ZIP with SHA-256 |
| Ubuntu 22.04 or 24.04 | [33 package mappings](APP-CATALOG.md) across the two releases | [Dedicated host setup](STORE-UBUNTU.md), signed repositories, systemd and compatible packages |

The [37 packages](APP-CATALOG.md) have public vendor or Ubuntu download pages. **Official source** opens the source for the selected package. An account with a cloud provider is optional for rclone. Using a remote service can incur costs.

## Website Statistics

Choose **Website Statistics** in the sidebar. This local tool opens an Apache or Nginx access log of up to 20 MiB directly in the browser. It is available without installing a package. Reports omit client addresses and query strings.

## Windows portable copies

Use `Start-Panel.cmd` on the local PC. Set `CCP_STORE=0` before starting to disable portable operations. The **Detected** badge identifies an existing runtime or Laragon folder. Existing copies are outside the manager. The install button creates a separate portable copy.

- Check **Install location** in the app details. The default root is `%LOCALAPPDATA%\CloudCorePanel\portable-apps`. Open a terminal and invoke the listed executable by full path. Configure any required PHP runtime libraries and cloud authorizations separately.
- The installer reads official PHP, Node.js, Python and rclone HTTPS metadata. Downloads are checked against the vendor SHA-256 and unpacked in a private staging directory. It does not start downloaded programs, register services, switch the panel runtime or edit PATH.
- Keep projects, configuration and logs outside the managed application directory. Updates and uninstalls check file contents against the installation receipt. Close running processes and preserve custom files before retrying. If a folder is unrecognized or modified, inspect and back it up before moving it aside.
- If a feed is unreachable, verify outbound HTTPS, DNS, system time and the system certificate store. Retry **Update app list**. Never disable TLS or checksum verification. Some providers can be unavailable even when other listings work.

## Ubuntu package changes

Enable both `CCP_MANAGE=1` and `CCP_STORE=1` only on the dedicated host after following [STORE-UBUNTU.md](STORE-UBUNTU.md). A release, service port, active site, custom PHP pool or missing package can block an operation. The panel will not uninstall system software installed outside the store. Keep a tested host backup before making changes. A package installation can start or restart a service. Review its access restrictions, logs and configuration afterwards.

The store connects to public software sources and the local package manager. It requires no remote hosting panel login.
