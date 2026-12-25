# Virtual FTPS accounts

The panel administrator can provision a login from **FTP Accounts**, reset its password, suspend future sign-ins or resume a suspended account. Open **#ftpserver** in the panel to see inventory entries alongside the dedicated service's live account list. Archiving a website or directory entry does not change server access. Suspend accounts separately. The server preserves the files on suspension and password reset. Existing transfers and authenticated sessions can continue.

Each user signs in with the complete inventory name, such as `publisher@example.org`, up to 127 ASCII characters. Every virtual login gets its own chroot under `/srv/cloud-core-ftps`, outside the website roots and panel data. The users share one dedicated Unix identity with no shell. A transfer never publishes a website automatically. No host provisioning occurs on Windows.

## Prepare a dedicated Ubuntu staging host

Use an isolated Ubuntu 24.04 test host with systemd. Check the existing services, firewall policy, certificate names and paths before making any changes. The following assumes a fresh installation with no accounts, data, units or existing transfer service at these paths. Never point this adapter at a production PureDB database.

1. Install the managed Ubuntu helper as described in [the agent guide](agent/README.md), including the matching `ccp_ftp.py` installed as a root-owned regular file next to `panel_agent.py` in `/usr/local/lib/cloud-core-panel`. The PHP worker needs `CCP_MANAGE=1`. It receives no direct access to the credential directory or hosts' private keys.
2. Install `pure-ftpd` and `pure-ftpd-common` with PureDB, libsodium and TLS support. Verify `/usr/sbin/pure-ftpd` and `/usr/bin/pure-pw` or `/usr/sbin/pure-pw` are regular root-owned executables. Package installation may start a default FTP listener. Keep inbound ports blocked during setup and ensure the separate default service is inactive on this dedicated host. The panel does not manage the distribution's default service.
3. Run the following from the checkout as an administrator on that **new staging host**. Skip account creation if you already created the dedicated locked account. The service requires a nonzero private group, UID of at least 100 and a shell of `/usr/sbin/nologin` or `/bin/false`.

```sh
sudo useradd --system --user-group --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin ccpftp
sudo install -d -o root -g root -m 0700 /var/lib/cloud-core-ftps
sudo install -d -o root -g root -m 0711 /srv/cloud-core-ftps
sudo install -o root -g root -m 0644 deploy/ftp-cloud-core-ftps.service /etc/systemd/system/cloud-core-ftps.service
```

4. Obtain a trusted, unexpired certificate for the FTPS hostname and its matching unencrypted private key through your normal certificate process. Install the full chain and key in a single PEM bundle at `/etc/ssl/private/cloud-core-ftps.pem`, root-owned, mode 0600, with no symlinks. On renewal, refresh the bundle and restart this service in a maintenance window. Website certificate renewal alone does not update this bundle.
5. Check the unit and start the dedicated service. Do not change its command or add drop-ins. The helper checks its active state, fragment, exact command and permissions before granting access.

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now cloud-core-ftps.service
sudo systemctl status cloud-core-ftps.service --no-pager
```

6. Restrict inbound TCP 2121 and 42000–42049 to the required source networks. Use a directly routable address, or verify passive transfers through your NAT. Never accept an unexpected hostname or certificate in the client.

## Verify before using real accounts

- Refresh the FTPS page. The initial service has no virtual users. The helper creates its private manifest and PureDB when the first account is provisioned.
- Add a staging website and FTP entry, select **Provision** and choose a unique password of 12–72 printable ASCII characters with no spaces. Check the server certificate in an FTPS client using **Require explicit FTP over TLS**, port 2121, passive mode and private data protection. Use the full inventory name as the username.
- Transfer a disposable file, confirm a second test login sees its own separate folder and verify unauthenticated or plaintext connections cannot transfer data. Check that suspension denies a fresh connection, that resuming restores the file and that a password reset permits the new credentials. End existing sessions separately if immediate revocation is needed.
- The service status reports its systemd configuration and the managed PureDB state. It cannot verify public network reachability, certificate trust, NAT behaviour or a client transfer. The bundled offline tests mock Pure-FTPd. Run them with `python -I -B tests/test_ftp.py` from the project root.

## Storage and recovery

The helper sends passwords only through standard input to `pure-pw`. It accepts supported Argon2, scrypt or bcrypt records and refuses unexpected formats. It stores up to 2,000 accounts. Only enabled accounts are compiled into the dedicated PureDB. Suspension retains the hashed record in a root-only manifest for later reactivation. Changes use a staged replacement and matching database digest. The helper stops on unexpected ownership, directory layout or state drift.

Back up `/var/lib/cloud-core-ftps/accounts.json` and `/var/lib/cloud-core-ftps/users.pdb` as a matching pair together with `/srv/cloud-core-ftps`, the service unit, UID and GID information and a protected copy of certificate material. Panel ZIP backups exclude all these files. Protect backups as credentials. Pause provisioning and transfers before taking or restoring a consistent snapshot. Restore exact file ownership and modes and check the service on staging. The panel never deletes existing homes and does not enforce disk quotas. Monitor the volume or impose storage limits separately.

References include [Ubuntu Pure-FTPd options](https://manpages.ubuntu.com/manpages/noble/man8/pure-ftpd.8.html), [pure-pw syntax](https://manpages.ubuntu.com/manpages/noble/man8/pure-pw.8.html), [virtual accounts](https://github.com/jedisct1/pure-ftpd/blob/master/README.Virtual-Users) and [TLS configuration](https://github.com/jedisct1/pure-ftpd/blob/master/README.TLS).
