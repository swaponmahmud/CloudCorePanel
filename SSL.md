# Website certificates on Ubuntu

## First setup

1. Use the [Ubuntu installer](INSTALL-UBUNTU.md) on a fresh supported host. For an existing Cloud Core installation, read the upgrade notes below. Windows runs in private mode.
2. In **SSL Certificates**, verify **Certbot ready**, **Auto SSL timer active** and **Renewal timer active**. Choose **Set up Auto SSL**, supply a contact email, review the [subscriber agreement](https://letsencrypt.org/repository/) and confirm authority over the enrolled sites. The installer does not grant consent. Enabling the feature or changing the contact requires confirmation.
3. Choose the defaults for **Include www** and **Force HTTPS**. In **Websites → Add site**, check the selected options before saving. Auto SSL is selected by default for new administrator websites, including batch and Git creation. Clear the option to keep a private draft. DNS Manager and reseller drafts stay private. Use **Set up Auto SSL** beside an existing website to enroll it individually.
4. Point public DNS at the server. The worker checks both A and AAAA records using the host resolver. All returned addresses must be public IPs of this host or documented NAT ingress addresses. Verify public TCP port 80 reaches this site's Nginx for [HTTP-01 validation](https://letsencrypt.org/docs/challenge-types/#http-01-challenge). Allow 443 for HTTPS visitors. A local DNS Manager record alone does not update public DNS.
5. The queue runs about once a minute. When DNS matches, the agent can create an Nginx site with a public placeholder. Drafts are never automatically copied to the public root. Certificate validation uses a dedicated root-controlled webroot. The worker enables TLS after verification and reloads Nginx. **Force HTTPS** sends HTTP requests to the primary HTTPS hostname with the original path and query. The ACME challenge remains available over HTTP.

### DNS and aliases

- For NAT, put one public ingress IP per line in `/etc/cloud-core-panel/ssl-public-ips` as root, with owner root, group root and mode 0600. Only include IPs where port forwarding reaches this server. The helper never contacts arbitrary web endpoints to discover an IP. DNS answers from a proxied CDN or tunnel generally do not match. Use direct DNS or arrange separate certificate management with your provider.
- When **Include www** is selected, the panel checks the exact hostname and its `www.` alias. The panel skips adding a prefix to a name already beginning with `www.`. For other subdomains, clear the checkbox if the additional alias is unwanted. A separately registered www website is not taken over. For a new site with both DNS records ready, Certbot requests a certificate covering both names. When www DNS is missing, the primary name can receive HTTPS first. The job retries the alias and can expand the certificate later. Installed aliases are preserved during updates.
- The panel never enables a disabled Nginx site automatically. If HTTPS setup fails after initial deployment, the public HTTP placeholder can remain. For existing sites the agent attempts to restore the original Nginx configuration. Check the host after interruptions, failed validation or reload errors. Certificates on disk and the certificate actually served can differ after a failed reload.

### Retry and alerts

Use **SSL Certificates** to inspect the result and next retry. The worker claims up to ten jobs per run, with backoff of 5 minutes, 20 minutes, 1 hour, 4 hours, 12 hours and then daily. **Retry now** requests a new check on the next worker pass. Correct the cause first and review [CA rate limits](https://letsencrypt.org/docs/rate-limits/). Avoid repeated orders. **Pause** stops pending attempts. Disabling Auto SSL pauses the queue and stops new automatic enrollment. Work already in progress may finish. Re-enable and resume paused requests individually. Existing HTTPS and the separate renewal timer stay in place.

The renewal timer checks existing panel lineages twice per day with up to two hours of randomized delay. Successful renewals run a hook that checks Nginx before reloading. A failed reload leaves a marker for another attempt. Review **SSL Certificates**, the dashboard and the notifications bell for renewal failures, expiry within 15 days, expired certificates, missing timers and pending retries. These alerts appear inside the panel. No email or external notifications are sent. Health checks may be cached for up to ten minutes. **Refresh** on the SSL page requests current state.

## Verification

Use a dedicated staging host and a domain you control. Verify the public certificate chain, names, expiry, HTTP redirect and HTTPS response from an independent client. Confirm both the base domain and any www alias. Review the worker and renewal journals. The final command below contacts the ACME staging service. A dry run normally skips deploy hooks, so also check reload behavior separately.

```sh
sudo systemctl list-timers cloud-core-autossl.timer cloud-core-renew.timer
sudo journalctl -u cloud-core-autossl.service -u cloud-core-renew.service -n 80
sudo /usr/sbin/nginx -t
sudo /usr/bin/certbot renew --dry-run --config-dir /etc/cloud-core-certs --work-dir /var/lib/cloud-core-certbot --logs-dir /var/lib/cloud-core-certbot-logs
```

Use the log path configured in the installed renewal service. **Check & renew** lets Certbot reuse current certificates. Disabled or unreachable hosts can fail renewal. No panel command deletes or revokes a lineage. Protect the full Certbot account and certificate directories in a separate host backup. The panel login, IMAP, SMTP and FTPS have their own certificate procedures.

## Upgrading a managed 0.5 installation

Back up panel data, Nginx, the previous application release, systemd units and certificate directories. Rehearse the upgrade on a disposable copy. The fresh Ubuntu installer refuses existing hosting stacks.

- Use matching 0.6.0 panel PHP files, modules, assets, `auto-ssl-worker.php` and Python helpers. Update the root-owned management copy of `agent/panel_agent.py` in `/usr/local/lib/cloud-core-panel` as well as the panel's own agent. Keep the existing restricted sudo rule. Use the same PHP CLI version and `CCP_DATA` as the panel. The queue tables are created on first use. No existing site is automatically enrolled.
- Verify Ubuntu packages `certbot`, `bind9-dnsutils`, `iproute2`, `openssl` and `util-linux`. Confirm `/usr/bin/dig`, `/usr/sbin/ip` and `/usr/bin/certbot` exist. The latter must be a regular root-owned executable. Keep `/etc/cloud-core-certs`, `/var/lib/cloud-core-certbot` and the Certbot log directory private to root. Nginx must be able to traverse `/var/lib/cloud-core-acme/.well-known/acme-challenge`. Keep the webroot root-owned, mode 0755. Configure default reject hosts on 80 and 443 for every public IP family you serve.
- Install the updated `deploy/renew-nginx` hook as root, mode 0755, in `/usr/local/lib/cloud-core-panel`. Review and install both `cloud-core-autossl` and `cloud-core-renew` service and timer pairs from `deploy/` in `/etc/systemd/system`. Use the installed PHP CLI path in the worker unit. Match the previous Certbot log directory in the renewal unit. The Ubuntu installer uses `/var/lib/cloud-core-certbot-logs`. The manual unit defaults to `/var/log/cloud-core-certbot`.
- After validation, reload systemd, restart the panel PHP service to clear cached code and enable both timers. Verify the timers before enabling automatic issuance. For manual HTTPS, an administrator can instead choose **Issue certificate** beside an enabled managed website and confirm the individual request.

See [Certbot webroot and renewal documentation](https://eff-certbot.readthedocs.io/en/stable/using.html).
