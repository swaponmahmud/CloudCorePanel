# Cloudflare DNS and Tunnel

Open **Mail & network → Cloudflare** as a panel administrator. The integration uses Cloudflare API v4 from PHP. It works on Windows and Ubuntu with PHP cURL, a trusted TLS certificate store and outbound HTTPS to `api.cloudflare.com`. The default installation has no Cloudflare credentials and sends no Cloudflare requests.

## Connect one account and zone

1. Find the account ID and zone ID on the Cloudflare zone overview. Create an API token limited to that account and zone. Start with **Zone Read**, **DNS Read** and **Cloudflare Tunnel Read**. A missing tunnel permission leaves the DNS card usable if the zone and DNS permissions are in place.
2. Supply these variables in the environment of the private PHP service. Keep secrets outside the web root, panel workspace, backup source, shell history and version control. Use a dedicated service account or PHP-FPM pool. On PHP-FPM, pass the variables into the pool explicitly if its environment is cleared.
3. Restart the PHP process, refresh the page and confirm the displayed zone name and status. Read access shows the account's tunnels and the zone's records. Each table supports pagination. Search DNS by part of a hostname.

| PHP environment variable | Value |
| --- | --- |
| `CCP_CF_ACCOUNT_ID` | Selected account ID, 32 hexadecimal characters |
| `CCP_CF_ZONE_ID` | Selected zone ID, 32 hexadecimal characters |
| `CCP_CF_API_TOKEN` | Scoped API token, distinct from the tunnel connector token |
| `CCP_CF_WRITE` | Leave unset or set to `0` for read-only access. Set to `1` only when enabling changes. |

Example PHP-FPM pool entries when the service manager already provides the values through its private environment

```ini
env[CCP_CF_ACCOUNT_ID] = $CCP_CF_ACCOUNT_ID
env[CCP_CF_ZONE_ID] = $CCP_CF_ZONE_ID
env[CCP_CF_API_TOKEN] = $CCP_CF_API_TOKEN
env[CCP_CF_WRITE] = $CCP_CF_WRITE
```

On Windows, provide the variables through the environment that launches `Start-Panel.cmd`. Keep the token out of the launcher and browser. Anyone able to inspect the PHP process environment may be able to read it. Never enable public diagnostic pages such as `phpinfo()`.

## Make changes

The active zone, explicit write switch, corresponding Cloudflare Edit permission and a confirmation are all required. The activity log records names and operation types. It omits record contents, connector credentials and API tokens. Cloudflare changes apply to the live account. The panel's local DNS Manager and backups do not synchronize, snapshot or restore these changes.

- **DNS** requires DNS Edit for writes. Use `@` for the apex or the full ASCII hostname. Add or edit A, AAAA, CNAME, MX and TXT records. Supply TXT content as Cloudflare expects, including any required quotation marks. TTL `1` selects automatic caching. Proxied entries use automatic TTL. Existing record names and types stay fixed during edits. The API checks for stale timestamps, duplicates and conflicting names before sending changes. Wildcards, record deletion and complex changes belong in Cloudflare.
- **Tunnels** require Cloudflare Tunnel Edit for creation. A bare tunnel creates a remotely managed tunnel without publishing DNS. To publish a website at the same time, choose an unused, direct subdomain of the configured zone and grant DNS Edit. The panel configures only the new tunnel with that hostname, a destination of `http://127.0.0.1:80` on its connector host and a final HTTP 404 rule. It creates a proxied CNAME targeting the new tunnel. It cannot configure a different origin port, edit an existing tunnel, or install the connector.
- **Connector setup** takes place on the website host. Verify that port 80 serves only the intended public content for the selected Host header. Never use an administrator service as the origin. In Cloudflare, open the new tunnel and follow the connector instructions for that machine. Keep its token on the connector host. Verify the tunnel status here, then check the public hostname and TLS. A public route has no additional identity policy unless you configure one separately.
- **Recovery** requires a fresh check in Cloudflare. Multi-step changes are not atomic. If an API request times out or route creation fails after the tunnel was created, inspect the actual tunnel, ingress rules and DNS before retrying. The panel keeps partially created resources for inspection. A lock serializes changes within this installation, but another Cloudflare client may still modify records concurrently.

Remove the write switch and restart PHP to return to read-only mode. Revoke the API token in Cloudflare if it may have been exposed.

## Verify offline

Run `php tests/cloudflare.php`. It uses an injected response fixture and simulated credentials. It performs no network requests. For live acceptance, use a separate test zone and check the result in Cloudflare after each action.

## API references

- [Cloudflare Tunnel creation, ingress and connector setup](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel-api/)
- [Tunnel listing and status](https://developers.cloudflare.com/api/tunnels/methods/list/)
- [Zone details](https://developers.cloudflare.com/api/zones/methods/get/)
- [DNS queries](https://developers.cloudflare.com/api/dns/records/methods/list/), [creation](https://developers.cloudflare.com/api/dns/records/methods/create/) and [updates](https://developers.cloudflare.com/api/dns/records/methods/edit/)
