# Cloud Core Panel on Ubuntu

The panel starts `panel_agent.py` locally for one request, then the process exits. It uses Python 3.10+ from Ubuntu 22.04 or 24.04, the Python standard library, procfs, sysfs and existing system tools. It runs no network listener and accepts no shell command. Optional certificate issuance starts Certbot, which contacts the certificate authority. Keep the panel itself behind authenticated HTTPS and restrict access to your administrative network.

## Managed releases

For 0.6.0 on a fresh VM, use the [Ubuntu setup](../INSTALL-UBUNTU.md) and read [Deployments](../DEPLOYMENTS.md). The earlier manual setup below covers the base static site workflow. Dynamic hosting requires the updated dispatcher and helpers from the same release. The administrator can execute uploaded application code under a separate site account. Grant this only to trusted administrators.

## Monitoring

Test these from the project directory as the account that runs the panel. Monitoring requires no sudo permission.

```sh
printf '%s\n' '{"action":"metrics"}' | /usr/bin/python3 -I agent/panel_agent.py
printf '%s\n' '{"action":"services"}' | /usr/bin/python3 -I agent/panel_agent.py
```

Send one UTF-8 JSON object up to 4,096 bytes, then close stdin. The result is either `{"ok":true,"data":...}` with exit status 0 or `{"ok":false,"error":"..."}` with exit status 1. Each action accepts only the fields in its contract.

| Read action | Data |
| --- | --- |
| `metrics` | Hostname, OS, kernel, architecture, uptime, logical CPU count, model, CPU %, 1/5/15 minute load, RAM, swap, root filesystem usage, interfaces, cumulative network and disk counters and sampled rates |
| `network` | Each interface with its link state, received bytes and transmitted bytes |
| `storage` | Root and local device mounts with device name, filesystem, used, total and available bytes |
| `processes` | Up to 50 rows from `ps`, sorted by CPU then resident memory. Includes PID, owner, executable name, process lifetime CPU % and RSS in bytes. Command arguments and environments are omitted |
| `services` | Recognized systemd services with unit state, enabled flag and restart eligibility |
| `sites` | Verified panel-managed Nginx sites with domain, document root and enabled flag |

CPU utilization and transfer rates use two samples about 250 ms apart. Values ending in `Bps` are bytes per second. RAM used is total minus available. Network totals include all interfaces except loopback, so virtual interfaces and bridges can count the same traffic more than once. Disk counters omit partitions, mapped devices, software RAID aggregates and loop devices. These are host samples and may differ from container quotas or a provider’s billing meters.

## Optional management

This section grants the local panel account authority to publish static HTTP sites and control specific service units. Use an isolated PHP-FPM pool running as a dedicated `ccpanel` account. Other applications and hosted content must run under separate accounts. Keep Nginx, PHP-FPM, systemd units and the installed helper under root control. Avoid exposing the project directory as a public file tree. A compromise of the panel account would also grant its allowed management actions.

1. Review the helper. On the Ubuntu host, create the dedicated system account if it does not exist. Run the following from a trusted copy of the project. Confirm the parent paths have their intended ownership before installation.

```sh
sudo adduser --system --group --no-create-home --home /nonexistent ccpanel
sudo install -d -o root -g root -m 0755 /usr/local/lib/cloud-core-panel /var/www/cloud-core-panel
sudo install -o root -g root -m 0644 agent/panel_agent.py /usr/local/lib/cloud-core-panel/panel_agent.py
```

Install only the additional helpers needed on this host. Review [MAIL.md](../MAIL.md), [FTP.md](../FTP.md) and [SSL.md](../SSL.md) before configuring the corresponding services. Each optional file and its ancestors must remain root-owned and protected from writes by the web account. SSL support is built into the main helper.

```sh
sudo install -o root -g root -m 0644 agent/ccp_mail.py /usr/local/lib/cloud-core-panel/ccp_mail.py
sudo install -o root -g root -m 0644 agent/ccp_ftp.py /usr/local/lib/cloud-core-panel/ccp_ftp.py
```

2. Confirm the running Nginx configuration loads `/etc/nginx/conf.d/*.conf` in the HTTP context, that `nginx -t` passes and that the default host handles unknown domains safely. The helper requires root-owned directories without group or other write permission. Back up the host configuration before enabling management.

3. Use `sudo visudo -f /etc/sudoers.d/cloud-core-panel` to add this single exact command. Validate the configuration with `sudo visudo -c`. Never grant the web account unrestricted Python or systemctl access.

```text
ccpanel ALL=(root) NOPASSWD: /usr/bin/python3 -I /usr/local/lib/cloud-core-panel/panel_agent.py --manage
```

4. Verify the rule with `sudo -l -U ccpanel`. Configure the panel's management setting only on this host. The panel must call `/usr/bin/sudo -n /usr/bin/python3 -I /usr/local/lib/cloud-core-panel/panel_agent.py --manage` with a JSON body via stdin. Use the command as an argument array without interpolating request data.

| Management action | Extra field | Effect |
| --- | --- | --- |
| `site.create` | `domain` | Creates a welcome page under `/var/www/cloud-core-panel/<domain>/public`, enables a static HTTP vhost, validates Nginx configuration and requests a reload |
| `site.enable`, `site.disable` | `domain` | Switches a managed vhost between `.conf` and `.conf.disabled`, validates and reloads. Preserves public files |
| `nginx.reload` | None | Tests and reloads Nginx |
| `ssl` | `payload` | Checks expiry and timers, requests HTTPS manually, or checks DNS and applies Auto SSL to an enrolled site. See [Auto SSL](../SSL.md). |
| `mail` | `payload` | Manages dedicated Dovecot virtual logins for configured Postfix domains |
| `ftp` | `payload` | Manages virtual logins and private homes for the dedicated Pure-FTPd TLS service |
| `service.restart` | `name` | Restarts `nginx` or `php8.1-fpm` through `php8.5-fpm`. Restarting a shared unit affects every application on that unit |

Use a valid ASCII domain, including punycode if needed. Configure public DNS and TLS separately. Static sites accept no PHP handler. Keep secrets, source code and database files outside public directories. The helper refuses to replace pre-existing directories or hand-edited configuration. A failed configuration test or reload restores the previous configuration filename and keeps a newly created site disabled. Check the actual running Nginx state after any failure, timeout or interruption. The panel's private workspace and published site roots are distinct.

To revoke management, remove the exact sudoers entry with `visudo`, validate the configuration and disable the panel setting. Existing sites remain on disk. Review and reinstall the root-owned helper when upgrading.

## Optional App Store

The package manager has a separate activation procedure in [STORE-UBUNTU.md](../STORE-UBUNTU.md). The existing management command dispatches approved tasks to a root-owned helper and a temporary systemd unit. Set `CCP_MANAGE=1` and `CCP_STORE=1` in the dedicated PHP pool only after verifying the helper and root-controlled marker. Keep the exact sudoers rule unchanged.

## Verification

```sh
python3 -B -W error -m unittest discover -s agent -v
```

The fixture suite runs on Windows and Linux with simulated system data and mocked service commands. It covers request validation, sampled counters, mount parsing, service restrictions, managed site lifecycle and failed reload recovery. It never invokes systemd or changes a live Nginx configuration. Before first production use, exercise site creation, disable and enable on an isolated Ubuntu host with a test domain.

Further reading includes the [Linux procfs documentation](https://docs.kernel.org/filesystems/proc.html), [disk statistics](https://docs.kernel.org/admin-guide/iostats.html), [Nginx validation and reload switches](https://nginx.org/en/docs/switches.html) and [systemctl manual](https://www.freedesktop.org/software/systemd/man/latest/systemctl.html).
