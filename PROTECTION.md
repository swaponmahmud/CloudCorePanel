# Host protection and live backup controls

The managed Ubuntu agent loads `ccp_protection.py` from its root-owned installation directory. A panel administrator reviews each host change. The status response contains availability flags and a UTC backup timestamp. Raw firewall rules, services' output, backup names and manifest contents stay on the host.

## Firewall and Fail2ban

Use **Security** to add inbound TCP allowances for ports 80 and 443 on an already active UFW firewall. This exposes HTTP and HTTPS to all sources. Existing SSH and panel rules stay in place. The helper refuses to activate UFW or replace recognized web restrictions. The status check recognizes explicit global IPv4 allowances for these ports. Application profiles, rule order, upstream firewalls and IPv6 coverage require a separate review. Do not treat this indicator as an external connectivity test.

Install Fail2ban through the App Store or Ubuntu packages. Review local jails and logging sources before starting it. **Start Fail2ban** starts the existing service. **Reload** applies existing host configuration after a configuration test. These operations leave startup policy and jail definitions under host control. Check active jails with `sudo fail2ban-client status`.

## Website WAF on Ubuntu 24.04

For a host using Ubuntu's packaged Nginx, enable the Universe repository if needed and review the installation plan. The App Store's Nginx firewall entry supplies the connector. Install the OWASP Core Rule Set alongside it.

```sh
sudo apt update
sudo apt install libnginx-mod-http-modsecurity modsecurity-crs
sudo nginx -t
```

Confirm that Nginx loads `/etc/nginx/modules-enabled/50-mod-http-modsecurity.conf`. Check the package configuration in `/etc/nginx/modsecurity.conf`, the setup and exclusion files under `/etc/modsecurity/crs/` and the CRS rules under `/usr/share/modsecurity-crs/rules/`. The helper checks that these paths and the module binary are root owned and protected from other writers. Review existing global rules to avoid loading duplicate rules. A different distribution, a custom Nginx binary or an alternate layout needs host-specific review.

**Enable WAF** prepares an immutable panel policy under `/etc/nginx/ccp-waf/` and a per-domain Nginx include. The policy loads the host's ModSecurity settings and the installed OWASP rules, enables request inspection and sets `SecRuleEngine On`. Blocking rules can reject legitimate traffic. Review request size limits, exclusions and log handling on staging. The runtime helper tests Nginx before reloading. **Disable WAF** removes this site's panel-managed include from the virtual host. Other sites keep their own settings.

## Live backups

**Back up now** queues `cloud-core-live-backup.service` without waiting for it to finish. Check status after the job completes. The reported UTC date comes from the latest recognized root-owned snapshot directory with a manifest. A saved manifest does not establish that the contents can be restored. Test restoration on a separate host. The timer indicator reflects `cloud-core-live-backup.timer`.

## Verification

Run `python3 -I -B tests/test_protection.py` for offline checks. Before activating real policies, review the official [UFW manual](https://manpages.ubuntu.com/manpages/noble/man8/ufw.8.html), [Fail2ban client manual](https://manpages.ubuntu.com/manpages/noble/man1/fail2ban-client.1.html), [Ubuntu Nginx connector files](https://packages.ubuntu.com/noble/amd64/libnginx-mod-http-modsecurity/filelist), [Ubuntu CRS package](https://packages.ubuntu.com/noble/modsecurity-crs) and [ModSecurity Nginx integration](https://github.com/owasp-modsecurity/ModSecurity-nginx).
