# Immich Tools LXC

Standalone native [Immich Power Tools](https://github.com/immich-power-tools/immich-power-tools) installer for Proxmox VE.

[![Project license: MIT](../../.github/assets/badges/license-mit.svg)](../../LICENSE)
[![Platform: Proxmox VE](../../.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Installer: v0.1.0-rc1](../../.github/assets/badges/installer-v0.1.0-rc1.svg)](https://github.com/Tooelite/proxmox-lxc-installers/releases)
[![Guide: Installation](../../.github/assets/badges/guide-install.svg)](#installation)

## Recommended LXC settings

| Resource | Recommended starting configuration |
| --- | --- |
| CPU | 2 vCPU |
| RAM | 4096 MiB (4 GiB) |
| Root disk | 12 GiB |
| OS | Debian 13 |
| Container | Unprivileged |

The upstream [Community Scripts addon](https://github.com/community-scripts/ProxmoxVE/blob/main/tools/addon/immich-power-tools.sh) requires at least 4096 MiB RAM for a source build. Installation and updates both build the application. CPU and disk defaults follow the comparable [Vane standalone Next.js installer](https://github.com/community-scripts/ProxmoxVE/blob/main/ct/vane.sh). These are starting defaults, not measured minimum requirements. Keep 4096 MiB RAM configured for builds and updates.

### Advanced installer settings

Keep the standard Community Scripts settings. Immich Power Tools does not require additional devices, filesystem mounts or host-side hooks.

| Installer option | Recommended value |
| --- | --- |
| FUSE support | No |
| TUN/TAP device support | No |
| Nesting | Yes (Community default) |
| GPU passthrough | No |
| APT Cacher-NG proxy | No, unless already used in your network |
| HTTP/HTTPS proxy | No, unless required by your network |
| Container protection | No (optional for production) |
| Console mode | `tty` |
| Device node creation (mknod) | No |
| Allowed filesystem mounts | Empty (none) |
| Post-install hook (host) | Empty (none) |

## Installation

Run on the Proxmox VE host:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich-tools.sh)"
```

### Automatic connection during installation

An existing Immich instance is required. For automatic setup, use two running native LXCs on the same Proxmox node with stable private IPv4 addresses on `eth0`. PostgreSQL must already listen on the Immich LAN address. Restrict access to the client UI before connecting. The existing Immich account may have PostgreSQL superuser privileges.

1. Enter the Immich LXC ID after provisioning. Verify both IDs and addresses before confirming.
2. The installer reads the database settings from `/opt/immich/.env` and checks access from the new LXC using the PostgreSQL client, installing it if needed. If PostgreSQL reports a missing HBA entry, the installer appends a SCRAM rule for the existing database, user and client IP (`/32`), validates the file, reloads PostgreSQL and retries. A failed retry removes the newly added rule.
3. Leave the ID blank or decline to defer setup. The console prints a retry command for Proxmox and a separate command for the Immich LXC to grant access only. Updates skip this step.

The installer sets `IMMICH_URL` to the Immich LXC's HTTP address on port 2283. Use manual setup for a different URL or external database.

To retry on the Proxmox host, replace `101` with the **Tools** LXC ID. The helper prompts for the Immich ID.

```bash
curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/misc/immich-db.sh -o /root/immich-db.sh &&
  bash /root/immich-db.sh immich-tools 101
```

If the client already has credentials and only the rule is missing, run this inside the **Immich LXC** with the client's actual IPv4 address:

```bash
curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/misc/immich-db.sh -o /root/immich-db.sh &&
  bash /root/immich-db.sh --allow 192.168.1.11
```

### PostgreSQL access from a separate LXC

An existing native Immich LXC may have PostgreSQL listening only on `localhost`, with `pg_hba.conf` allowing only local connections. Immich Power Tools requires both the Immich HTTP API (normally port 2283) and direct PostgreSQL access (normally port 5432).

Before configuring the Tools LXC, check the existing Immich database server:

- Inspect the active configuration with `SHOW listen_addresses;`, `SHOW port;`, `SHOW config_file;` and `SHOW hba_file;` in PostgreSQL.
- If the listener is local-only, retain localhost and add the Immich LXC's LAN address to `listen_addresses`. A listener change requires a PostgreSQL restart, which temporarily interrupts Immich's database connections.
- Add a narrowly scoped `pg_hba.conf` entry for the Tools LXC's source IP (/32 for IPv4), the Immich database and the existing Immich database user, using SCRAM-SHA-256 where supported. Reload PostgreSQL after HBA changes. Allow the corresponding connection through any active firewall.
- Reuse the existing Immich database credentials from `/opt/immich/.env`, as the upstream Community Scripts addon does. No new database role or grants are required for this setup. Restrict network access to the Tools LXC; the existing database account may have elevated privileges.
- In the Tools configuration, use the reachable database server address for `DB_HOST`, not the Immich server's local loopback address.

### Configure Immich Tools

Inside the new LXC, edit `/opt/immich-tools_data/.env` and set:

- `IMMICH_URL`: reachable Immich server URL, e.g. `http://192.168.1.10:2283`.
- `EXTERNAL_IMMICH_URL`: browser-accessible Immich URL (optional if identical).
- `DB_HOST`, `DB_PORT`, `DB_USERNAME`, `DB_PASSWORD`, `DB_DATABASE_NAME`: existing Immich PostgreSQL connection. The database must accept connections from the new LXC.
- Leave `IMMICH_API_KEY` empty to log in with your Immich account.

Then run:

```bash
systemctl restart immich-tools
systemctl is-active immich-tools
curl -fsS http://127.0.0.1:8001/api/health
```

Open `http://<LXC-IP>:8001`. The health endpoint checks the web service. Verify login separately.

### Optional HTTPS with Caddy

Start with working Immich API and PostgreSQL connections. Replace the example names below. In local DNS, point both client-facing names to Caddy. The Tools LXC must also resolve and reach the Immich HTTPS name. Caddy must resolve the backend names directly to the respective application servers to avoid a proxy loop.

Add these sites to the existing Caddyfile on the proxy host:

```caddyfile
photos.example.test {
    tls internal
    reverse_proxy immich-backend.example.test:2283
}

tools.example.test {
    tls internal
    reverse_proxy tools-backend.example.test:8001
}
```

This example uses [Caddy's internal CA](https://caddyserver.com/docs/running#local-https-with-systemd). Reuse the site's existing TLS configuration if appropriate. TLS terminates at Caddy. The backend connections use HTTP on a trusted network. Keep PostgreSQL on its existing direct connection.

Validate and reload on the Caddy host:

```bash
caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
```

For a private CA, establish trust on client devices and in the Tools LXC. Obtain only the public root certificate through a trusted channel and verify its SHA-256 fingerprint against the CA host. Keep the private key on the CA host. To trust that CA system-wide on Debian, run the following as root in the Tools LXC from the directory containing the verified certificate:

```bash
install -m 0644 root.crt /usr/local/share/ca-certificates/caddy-local-root.crt
update-ca-certificates
runuser -u immich-tools -- env NODE_USE_SYSTEM_CA=1 node -e '
  fetch("https://photos.example.test/api/server/ping")
    .then(async r => {
      if (!r.ok || (await r.json()).res !== "pong") throw Error("Immich ping failed");
      console.log("Immich API reachable");
    }).catch(e => { console.error(e); process.exitCode = 1; });'
```

[`NODE_USE_SYSTEM_CA=1`](https://nodejs.org/api/cli.html#node_use_system_ca1) requires a supported Node.js release (22.19+ on 22.x or 24.6+ on 24.x). Omit the private CA steps and this variable if Node.js already trusts the issuer.

Back up `/opt/immich-tools_data/.env` securely. Edit the existing keys in place, adding missing ones once. Preserve all database and authentication credentials.

```dotenv
IMMICH_URL=https://photos.example.test
EXTERNAL_IMMICH_URL=https://photos.example.test
POWER_TOOLS_ENDPOINT_URL=https://tools.example.test
NODE_USE_SYSTEM_CA=1
SECURE_COOKIE=true
```

Tools uses `IMMICH_URL` for API calls and `EXTERNAL_IMMICH_URL` for browser links. `POWER_TOOLS_ENDPOINT_URL` determines the base URL for share links and OAuth callbacks. If using OAuth, register `https://tools.example.test/api/auth/oauth/callback` with the provider. The installer defaults to `SECURE_COOKIE=false` to support initial access over HTTP. Enabling HTTPS in Caddy does not change this setting. Once the Tools HTTPS address works, replace the existing line with `SECURE_COOKIE=true` as shown above. Browsers will then send newly issued secure cookies only over HTTPS, even when Caddy forwards requests to Tools over HTTP.

Restart only Immich Tools in its LXC. Once the service is ready, check both endpoints:

```bash
systemctl restart immich-tools
curl -fsS https://photos.example.test/api/server/ping
curl -fsS https://tools.example.test/api/health
```

Expect `pong` from Immich and `healthy` from Tools. The health check alone does not test login. To check the active setting as root in the Tools LXC without printing other environment variables, run:

```bash
pid=$(systemctl show immich-tools -p MainPID --value)
tr "\\0" "\\n" < "/proc/$pid/environ" | grep -Fx 'SECURE_COOKIE=true'
```

Sign out and sign back in at the Tools HTTPS address to obtain a new session cookie. Reload the page and open Manage Albums. Confirm that the session persists and that the cookie has the Secure flag in browser developer tools. Keep certificate verification enabled throughout.

### Optional AI query parsing

The Find Assets view requires an OpenAI-compatible API for AI query parsing. If `AI_API_KEY` and `AI_MODEL` are not configured in `/opt/immich-tools_data/.env`, the view displays "AI parsing is not enabled". This is expected and does not indicate an installer failure. AI configuration is optional for the basic Immich integration; use Manage Albums or other non-AI views to test the connection instead.

## Updates

Run `update` inside the Immich Tools LXC. Configuration and the local SQLite database remain in `/opt/immich-tools_data`. A release check failure aborts with a nonzero exit status; no newer release is a normal successful result.

Before an actual version upgrade, make a Proxmox backup of the Tools LXC, including its persistent data. The installer builds the new runtime in `/opt/immich-tools.new` before switching services and retains the previous runtime in `/opt/immich-tools.old`. This directory is not a complete rollback: shared runtime dependencies and SQLite schema migrations may change. If recovery is required, restore the pre-update LXC backup. No automatic rollback is provided.

Installation and updates compare the installer fork against Community Scripts. If the fork is behind or the comparison fails, proceeding with the current fork requires explicit confirmation (default no). No automatic fork synchronization takes place. Unlike the patched Immich LXC, Immich Tools follows upstream application releases through the Core release helpers; installer and Core maintenance remain deliberately reviewed. See [maintenance policy](../../AGENTS.md).

All three installers use a fixed Community Scripts Core commit (including `misc/update.sh`). The pin is a maintenance precaution and is advanced only by deliberate review and testing of upstream changes. See [Core maintenance](../../README.md#community-scripts-core-maintenance).

**Existing containers:** if `/usr/bin/update` still references `Tooelite/immich-lxc-installers` or Core `main`, invoke the fork script directly once inside this LXC to refresh the generated updater without running the unpinned helper. This is a normal update invocation (it may install a new application release).

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich-tools.sh)"
cat /usr/bin/update
```

The CT script refreshes the installed updater before the application-update decision. Cancelling the update or having no new application release does not prevent this refresh; existing fork, release and Community advisory checks remain in effect.

The resulting `COMMUNITY_SCRIPTS_CORE_URL` should point to the [currently pinned Core commit](../../README.md#community-scripts-core-maintenance) and `COMMUNITY_SCRIPTS_URL` should point to this fork.

[Technical roadmap](../../ROADMAP-immich-tools.md)
