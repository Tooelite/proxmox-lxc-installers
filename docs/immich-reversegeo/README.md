# Immich ReverseGeo LXC

Standalone native [Immich ReverseGeo](https://github.com/immich-reversegeo/immich-reversegeo) installer for Proxmox VE.

[![Project license: MIT](../../.github/assets/badges/license-mit.svg)](../../LICENSE)
[![Platform: Proxmox VE](../../.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Installer: v0.1.0-rc2](../../.github/assets/badges/installer-v0.1.0-rc2.svg)](https://github.com/Tooelite/proxmox-lxc-installers/releases)
[![Guide: Installation](../../.github/assets/badges/guide-install.svg)](#install-on-proxmox)

## Recommended LXC settings

Create an unprivileged Debian 13 LXC with these starting values:

| Proxmox setting | Recommendation |
| --- | --- |
| CPU cores | 2 |
| Memory | 2,048 MiB |
| Swap | 1,024 MiB (configure separately on the Proxmox host) |
| Disk size | 16 GiB as a lean starting size |
| Console | Default console with TTY |
| FUSE support | Disabled |
| TUN/TAP device | Disabled |
| Nesting | Disabled |
| GPU passthrough | Not required |
| Device node creation (mknod) | Disabled |
| Filesystem mounts | None |
| APT cacher | Not required |
| HTTP/HTTPS proxy | Not required by default |
| Post-provision host script | Leave empty |

Allow direct outbound internet access for package installation and initial country-data downloads. ReverseGeo connects to the Immich PostgreSQL database over the network.

The installer defaults to 2 CPU cores and 2 GiB of RAM. It does not set a swap limit explicitly. Monitor memory use during the first Overture cache build and increase RAM if needed.

ReverseGeo downloads country data on demand. Large country caches can approach 500 MB each, and caches for several countries can grow to many gigabytes. Increase the disk allocation for broader geographic coverage.

### Adjust memory and swap on an existing LXC

Run these commands on the Proxmox host. Replace `YOUR_CTID` with the ReverseGeo container ID. Check the current limits first. The example sets both limits and will reduce any higher allocation.

```bash
pct config YOUR_CTID | grep -E '^(memory|swap):'
pct set YOUR_CTID --memory 2048 --swap 1024
pct exec YOUR_CTID -- free -h
```

## Install on Proxmox

Disable **Administration → Settings → Map & GPS Settings → Reverse Geocoding** in Immich to avoid conflicting location updates. Installation and `update` require manual confirmation and default to **no**. Unattended runs stop. Run on the Proxmox host:

```bash
curl -fsSLo /tmp/immich-reversegeo-ct.sh https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich-reversegeo.sh &&
  bash /tmp/immich-reversegeo-ct.sh
```

Choose an unused container ID and a static private IPv4 address or a DHCP reservation. After provisioning, choose whether to [connect to Immich](#connect-to-immich). Open the URL printed at completion from a workstation on the same LAN. To check the service from the LXC console:

```bash
systemctl status immich-reversegeo --no-pager
url=$(sed -n 's/^ASPNETCORE_URLS=//p' /etc/immich-reversegeo/service.env)
curl --noproxy '*' -sS -o /dev/null -w '%{http_code}\n' "$url/"
```

## Web login

On a new installation, pressing Enter at the web login prompt (`[Y/n]`) starts credential setup. Choose whether to require a single username and password for the UI, API and Blazor connections. Use an encrypted connection such as an SSH tunnel or HTTPS. Basic Auth does not encrypt traffic. The check above should return `401` with protection enabled and `200` otherwise.

The installer stores `REVERSEGEO_AUTH_ENABLED`, the username (`REVERSEGEO_AUTH_USER`) and a salted PBKDF2 verifier (`REVERSEGEO_AUTH_HASH`) in the existing root-only `/etc/immich-reversegeo/service.env`. To temporarily allow anonymous access, set only `REVERSEGEO_AUTH_ENABLED=false`. Restore `true` to re-enable the saved login. Restart via `systemctl restart immich-reversegeo` after either change. Invalid flags and incomplete enabled credentials prevent startup.

To set or replace credentials manually, set the username and generate the hash in the LXC as root. Paste the output into the existing hash entry, set the flag to `true` and restart. Keep one line per setting.

```bash
read -rs -p 'New password: ' password && echo
printf '%s\n' "$password" | dotnet exec --runtimeconfig /opt/immich-reversegeo/ImmichReverseGeo.Web.runtimeconfig.json /usr/local/lib/immich-reversegeo/ReverseGeoAuth.dll
unset password
```

The installer loads a [small .NET startup hook](../../misc/immich-reversegeo/ReverseGeoAuth.cs) through a systemd drop-in. Its checksum is pinned in the CT script. It stays outside the application directories during update and rollback. The upstream release remains unchanged.

## Web access

| Connection | Protocol | Default port |
| --- | --- | --- |
| Browser → ReverseGeo UI | HTTP | 8080 |
| ReverseGeo → Immich database | PostgreSQL | 5432 |

New installations bind to the primary private IPv4 address on `eth0` (RFC 1918). Without one, the UI stays on loopback. Restrict TCP 8080 to trusted clients. HTTP is unencrypted.

For earlier loopback installations or an address change, set `ASPNETCORE_URLS=http://192.0.2.20:8080` in `/etc/immich-reversegeo/service.env` using the LXC’s own address. Run `systemctl restart immich-reversegeo` and open the configured URL. Updates preserve this setting.

[HTTPS with Caddy](#optional-https-with-caddy) is optional and only affects the web UI.

## Connect to Immich

ReverseGeo uses PostgreSQL directly. No Immich API key is required. Back up the database and use a disposable copy for testing. Restrict access to port 8080 before connecting. Anyone with UI access can trigger changes to location data.

### Automatic connection during installation

An existing Immich instance is required. For automatic setup, use two running native LXCs on the same Proxmox node with stable private IPv4 addresses on `eth0`. PostgreSQL must already listen on the Immich LAN address. Restrict access to the client UI before connecting. The existing Immich account may have PostgreSQL superuser privileges.

1. Enter the Immich LXC ID after provisioning. Verify both IDs and addresses before confirming.
2. The installer reads the database settings from `/opt/immich/.env` and checks access from the new LXC using the PostgreSQL client, installing it if needed. If PostgreSQL reports a missing HBA entry, the installer appends a SCRAM rule for the existing database, user and client IP (`/32`), validates the file, reloads PostgreSQL and retries. A failed retry removes the newly added rule.
3. Leave the ID blank or decline to defer setup. The console prints a retry command for Proxmox and a separate command for the Immich LXC to grant access only. Updates skip this step.

The installer saves the verified connection in `/etc/immich-reversegeo/service.env` (root, mode `0600`). Scheduling starts disabled.

To retry on the Proxmox host, replace `101` with the **ReverseGeo** LXC ID. The helper prompts for the Immich ID.

```bash
curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/misc/immich-db.sh -o /root/immich-db.sh &&
  bash /root/immich-db.sh immich-reversegeo 101
```

If the client already has credentials and only the rule is missing, run this inside the **Immich LXC** with the client's actual IPv4 address:

```bash
curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/misc/immich-db.sh -o /root/immich-db.sh &&
  bash /root/immich-db.sh --allow 192.168.1.11
```

Use manual setup if access fails, the database is external or you want a separate account. Updates preserve the saved connection. After a password or IP change, update `service.env` and restart the service.

### Manual connection

Disable **Settings → Schedule** in ReverseGeo and save before connecting. Use the existing Immich database settings from `/opt/immich/.env` for a native installation. Replace both sample IP addresses, the database name and the username below with the actual values. A separate account is optional.

1. **PostgreSQL host** — Keep localhost and add the private server IP to `listen_addresses` if needed. Allow the ReverseGeo IP in the firewall and [pg_hba.conf](https://www.postgresql.org/docs/current/auth-pg-hba-conf.html).

   ```text
   host  immich  immich  192.0.2.20/32  scram-sha-256
   ```

   Restart PostgreSQL after listener changes. Reload it for HBA-only changes. The installer does not create database roles.

2. **ReverseGeo LXC** — Uncomment and edit these lines in `/etc/immich-reversegeo/service.env` (root, mode `0600`). Remove any conflicting `DB_HOST`, which overrides `DB_HOSTNAME`.

   ```ini
   DB_HOSTNAME=192.0.2.10
   DB_PORT=5432
   DB_DATABASE_NAME=immich
   DB_USERNAME=immich
   DB_PASSWORD='replace-with-database-password'
   ```

3. Run `systemctl restart immich-reversegeo`. Open **Settings → Database Connection Details → Test Connection**. This checks login only. Processing requires permission to update `asset_exif.city`, `state` and `country`. Avoid **Reset Geo Data** during setup.

## Optional HTTPS with Caddy

Caddy is optional. The installer and the built-in web login do not require a reverse proxy.

The example encrypts traffic from the browser to Caddy. Caddy connects to the ReverseGeo LXC over plain HTTP. In this example, Caddy handles login and strips the `Authorization` header before forwarding requests. Disable the built-in ReverseGeo login when using this configuration.

To use the built-in login behind Caddy instead, omit both the Caddy `basic_auth` block and the `header_up -Authorization` line. Caddy then forwards the Basic Auth credentials to ReverseGeo. Encrypt the connection from Caddy to the LXC as well, or use an encrypted tunnel for that hop. Browser-to-Caddy HTTPS alone does not protect the forwarded credentials.

For an existing private Caddy proxy, point the client hostname to Caddy. Set `ASPNETCORE_URLS=http://192.0.2.20:8080` in the same file, restart ReverseGeo and allow port 8080 only from Caddy. Replace the example address, hostname and password hash (generate with `caddy hash-password`).

```caddyfile
geo.example.test {
    tls internal
    basic_auth {
        operator REPLACE_WITH_PASSWORD_HASH
    }
    reverse_proxy 192.0.2.20:8080 {
        header_up -Authorization
    }
}
```

Append the site to the existing Caddyfile. Run `caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy` on the proxy. Trust the internal CA on clients. Keep the UI private and PostgreSQL on its direct connection.

## Updates

### Upgrade from RC1 or an earlier installer

RC2 updates the installer and still uses Immich ReverseGeo v0.1.0. No reinstall is needed. Disable Immich’s built-in reverse geocoding, pause scheduled jobs and wait until ReverseGeo is idle. Run the following as root **inside the existing ReverseGeo LXC**.

```bash
update
```

If the updater still references `Tooelite/immich-lxc-installers`, another repository or an unpinned Core, run the fork script once **inside the LXC** to refresh the updater.

```bash
curl -fsSLo /tmp/immich-reversegeo-ct.sh https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich-reversegeo.sh &&
  bash /tmp/immich-reversegeo-ct.sh
```

1. Confirm the hook installation and service restart to continue. Declining cancels the update.
2. On a previously unprotected installation, press Enter at **Protect the ReverseGeo web interface? [y/N]** to keep anonymous access. Type `y` to set a username and confirm the password.
3. Existing login settings skip the credentials prompt. Updates and application rollback preserve the username, hash and enabled flag, including when the login is disabled.

Once the hook and application are current, no restart is needed.

### Application updates

- **Older previews** — If the updater adds `/app/bundled-data`, restart once when idle. Check `journalctl -u immich-reversegeo -g "ISO 3166 identities loaded"` for a nonzero count.
- **Before switching** — Back up `/etc/immich-reversegeo`, `/var/lib/immich-reversegeo` and PostgreSQL. Pause scheduling and wait for all active jobs to finish. Confirm the switch only if the Immich database is disconnected or you have verified that the new ReverseGeo release supports its schema.
- **Activation** — The updater verifies the approved ZIP before stopping the service. It checks a single HTTP binding (localhost or IPv4) and retains the previous runtime in `/opt/immich-reversegeo.old`. Verify the UI before resuming scheduling.
- **Failure** — The updater attempts to restart the previous runtime. Check `journalctl -u immich-reversegeo` before retrying. Runtime rollback cannot undo data migrations. For incompatible data, stop the service and restore matching backups.
