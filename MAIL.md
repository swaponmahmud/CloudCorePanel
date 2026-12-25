# Virtual mailboxes on Ubuntu

This optional adapter is for a dedicated Postfix host with Dovecot 2.3, IMAP and LMTP. It creates real virtual logins, resets credentials and suspends or restores login. Dovecot creates Maildir content on delivery or first use. There is no mailbox deletion command. Existing inventory entries and archives never change server accounts automatically.

Use a new mail host or a reviewed migration plan. Substituting the authentication backend on an existing host can lock out its users. The snippets below cover panel integration only. A production mail host also needs certificates, relay and abuse controls, backup, correct DNS and end-to-end tests. Keep SMTP closed to outside traffic until you have tested relay restrictions.

## Prepare the host

1. Install the locked management helper, including `ccp_mail.py`, as described in README.md. Enable management only on the dedicated Ubuntu installation. Keep the administrator panel behind HTTPS. PHP needs `PASSWORD_ARGON2ID`.
2. Install Postfix, Dovecot 2.3, its IMAP and LMTP packages, and verify that `doveadm pw -l` lists `ARGON2ID`. The adapter deliberately rejects 2.4 configuration syntax. Check the version using `dovecot --version`.
3. Create a dedicated virtual mail user with an unused UID and private group ID both at least 1000. The following commands assume a fresh installation. Review existing paths and account names before running them as root. Never overwrite an existing account file.

```sh
useradd -U -M -d /srv/ccp-vmail -s /usr/sbin/nologin ccpvmail
install -d -m 0700 -o ccpvmail -g ccpvmail /srv/ccp-vmail
install -d -m 0750 -o root -g dovecot /etc/cloud-core-mail
(
  set -euC
  umask 077
  printf '%s\n' '# Cloud Core Panel mail v1' > /etc/cloud-core-mail/accounts
  chown root:dovecot /etc/cloud-core-mail/accounts
  chmod 0640 /etc/cloud-core-mail/accounts
)
```

## Dovecot

Merge the following settings into the effective Dovecot 2.3 configuration. Replace example names and paths with the actual mail host and certificate files. Disable the default system authentication include and any other passdb or userdb. An additional authentication backend could allow a suspended user to sign in.

```conf
protocols = imap lmtp
ssl = required
ssl_cert = </etc/letsencrypt/live/mail.example.org/fullchain.pem
ssl_key = </etc/letsencrypt/live/mail.example.org/privkey.pem
disable_plaintext_auth = yes
auth_mechanisms = plain login
auth_cache_size = 0
auth_username_format = %Lu
mail_location = maildir:~/Maildir
passdb {
  driver = passwd-file
  args = /etc/cloud-core-mail/accounts
}
userdb {
  driver = passwd-file
  args = /etc/cloud-core-mail/accounts
}
service auth {
  vsz_limit = 2G
  unix_listener /var/spool/postfix/private/auth {
    mode = 0660
    user = postfix
    group = postfix
  }
}
service lmtp {
  unix_listener /var/spool/postfix/private/dovecot-lmtp {
    mode = 0600
    user = postfix
    group = postfix
  }
}
protocol lmtp {
  postmaster_address = postmaster@example.org
}
```

## Postfix

Merge settings in `main.cf`. Use literal virtual domain names separated by commas or whitespace, up to 500 domains. Keep them out of `mydestination` and other address classes. The helper reads this list from Postfix. It cannot add a new mail domain. LMTP verification uses Dovecot's user database, so an address previously queried before creation may be subject to a cached negative verification.

```conf
myhostname = mail.example.org
mydestination = $myhostname, localhost.$mydomain, localhost
mynetworks = 127.0.0.0/8, [::1]/128
virtual_mailbox_domains = example.org
virtual_mailbox_maps =
virtual_transport = lmtp:unix:private/dovecot-lmtp
smtpd_relay_restrictions = permit_mynetworks, reject_unauth_destination
smtpd_recipient_restrictions = reject_unauth_destination, reject_unverified_recipient
smtpd_sasl_auth_enable = no
smtpd_tls_security_level = may
smtpd_tls_cert_file = /etc/letsencrypt/live/mail.example.org/fullchain.pem
smtpd_tls_key_file = /etc/letsencrypt/live/mail.example.org/privkey.pem
```

Use a dedicated authenticated submission service in `master.cf`. Replace any conflicting submission definition. For this example, create the root-owned file `/etc/postfix/ccp-sender-login` containing the single regexp mapping `/^(.+@.+)$/ $1`. It checks the envelope sender against the authenticated mailbox. Verify sender policy separately for message headers and any aliases.

```conf
submission inet n - n - - smtpd
  -o smtpd_tls_security_level=encrypt
  -o smtpd_sasl_auth_enable=yes
  -o smtpd_sasl_type=dovecot
  -o smtpd_sasl_path=private/auth
  -o smtpd_sasl_security_options=noanonymous
  -o smtpd_sender_login_maps=regexp:/etc/postfix/ccp-sender-login
  -o smtpd_sender_restrictions=reject_sender_login_mismatch
  -o smtpd_relay_restrictions=permit_sasl_authenticated,reject
  -o smtpd_recipient_restrictions=permit_sasl_authenticated,reject
```

## Activate and verify

- Inspect `doveconf -n` and `postconf -n`. Run `postfix check`, then reload the reviewed configurations. Check both services and the local socket paths. Include both daemons in your certificate renewal reload procedure.
- In the panel, create the website inventory and an address under **Email Accounts**. Sign in as administrator, open **Mail Server**, check the accepted domains and choose **Create mailbox**. Use the full lowercase address. Plus tags are excluded.
- Verify `doveadm user help@example.org` and use `doveadm auth test help@example.org` with its interactive password prompt. Test IMAP over TLS and authenticated SMTP submission. Test inbound delivery in staging and confirm that unknown recipients, forged sender identities and unauthorized relay attempts are rejected. Verify MX, A/AAAA, PTR, SPF, DKIM and DMARC independently. The panel checks selected configuration settings and service status, not Internet deliverability.
- Suspension removes the password and sets `nologin=y`. Mail delivery continues. Restore with a fresh password. Reset and suspension request disconnection of active Dovecot sessions. Check existing SMTP sessions separately. Service caches may briefly retain previous state.
- Back up `/etc/cloud-core-mail/accounts` and `/srv/ccp-vmail` privately and separately from the application backup. The account file holds password hashes. Keep UID and GID unchanged on restore. All virtual mailboxes share the dedicated mail storage UID. The adapter limits the list to 5,000 addresses and 4 MiB.

Offline checks run with `python -I -B tests/test_mail.py`. They simulate the Ubuntu preflight and mail daemon commands, use a private fixture, and check hashing through PHP when available.

## Configuration references

- [Dovecot 2.3 passwd-file](https://doc.dovecot.org/2.3/configuration_manual/authentication/passwd_file/)
- [Dovecot password schemes](https://doc.dovecot.org/2.3/configuration_manual/authentication/password_schemes/)
- [Dovecot login suspension](https://doc.dovecot.org/2.3/configuration_manual/authentication/nologin/)
- [Postfix LMTP and dynamic mailbox verification](https://doc.dovecot.org/2.3/configuration_manual/howto/postfix_dovecot_lmtp/)
- [Postfix SASL and authenticated submission](https://doc.dovecot.org/2.3/configuration_manual/howto/postfix_and_dovecot_sasl/)

