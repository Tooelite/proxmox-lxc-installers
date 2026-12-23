# Immich LXC

**Native Immich on Proxmox VE with protection against automatic asset removal and optional read-only SSHFS libraries.**

[![Project license: MIT](../../.github/assets/badges/license-mit.svg)](../../LICENSE)
[![Platform: Proxmox VE](../../.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Installer: v0.1.0-rc1](../../.github/assets/badges/installer-v0.1.0-rc1.svg)](https://github.com/Tooelite/proxmox-lxc-installers/releases)
[![Guide: Installation](../../.github/assets/badges/guide-install.svg)](#installation-and-updates)

This fork of [Community Scripts - Proxmox VE](https://github.com/community-scripts/ProxmoxVE) is intended for installations that keep their original photos and videos on separate storage and use Immich to index, organize and view them. It builds Immich in an LXC without Docker, using the upstream installer and a release-specific source patch.

## Why protect existing assets?

A temporarily unavailable storage server, disconnected network mount or changed library exclusion pattern must not be mistaken for an intentional decision to delete photos from Immich. Read-only storage protects the original files from writes through that mount, but does not by itself protect their database entries, album membership or associated information.

The fork adds a system-wide setting that retains existing asset records in these situations while keeping normal indexing and explicit user-controlled deletion available.

## Protect existing assets

In the Immich administration interface, open **Administration → Settings → External Library**.

The additional **Protect existing assets** switch is enabled by default. Change it and click **Save** to configure the behavior. Library watching and periodic scanning remain independently configurable.

![Immich administration - External Library settings with Protect existing assets enabled](../../.github/assets/immich-protection-en.webp)

*The enabled protection switch in the English Immich administration interface.*

| Operation | Protection enabled | Protection disabled |
| --- | --- | --- |
| Existing external file is missing or inaccessible during a scan | Retain its asset record | Standard Immich behavior |
| File watcher reports an unlink event | Do not automatically remove the asset | Standard Immich behavior |
| Import paths or exclusion patterns change | Retain existing asset records | Standard Immich behavior |
| Scheduled trash expiration | Disabled for **all assets**, including uploads | Standard Immich behavior |
| Motion photo extraction replaces an original video link | Retain the original video record; generated motion files may still be cleaned up | Standard Immich behavior |
| Import new eligible media, scan libraries and process metadata | Available | Available |
| Explicit deletion, trash restoration and manual trash emptying | Available | Available |

### Recommended use with external storage

Keep protection enabled, mount the original media read-only and add the mounted directory as an external library. Enable periodic scanning if new files should be discovered automatically. Library watching is optional and remains experimental; remote filesystem changes may not produce reliable watcher events.

If the storage becomes temporarily unavailable, the patched automatic removal paths retain existing records rather than treating missing originals as intentional deletions. The original files must become accessible again before Immich can serve them.

### Scope and limitations

- The switch is not a backup or a general prohibition on deletion. Explicit deletion and library deletion remain available.
- Scheduled trash expiration is disabled globally, not just for external libraries. Empty the trash manually when appropriate.
- Missing files may remain visible until manual cleanup. Renamed or moved files may be imported again.
- The setting does not cancel already queued deletion jobs or restore previously removed assets.
- Turning protection off restores the standard Immich behavior.
- The read-only SSHFS mount is a separate optional feature. Protection also works with other external library storage arrangements.

## Installation and updates

Run on the Proxmox VE host:

```bash
COMMUNITY_SCRIPTS_URL=https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main \
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich.sh)"
```

Use `update` inside the Immich container. The generated update entrypoint loads this fork's Immich script using the pinned, unchanged upstream Community Scripts Core. To inspect its configured origin without running an update:

```bash
cat "$(command -v update)"
```

The script URL should point to `https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main`.

All three installers use a fixed Community Scripts Core commit (including `misc/update.sh`). The pin is a maintenance precaution and is advanced only by deliberate review and testing of upstream changes. See [Core maintenance](../../README.md#community-scripts-core-maintenance).

**Existing containers:** if `/usr/bin/update` still references `Tooelite/immich-lxc-installers` or Core `main`, invoke the fork script directly once inside this LXC to refresh the generated updater without running the unpinned helper. This is a normal update invocation (it may install a new application release). Select **Update Immich** if the Immich actions menu appears.

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/immich.sh)"
cat /usr/bin/update
```

The CT script refreshes the installed updater before the application-update decision. Cancelling the update or having no new application release does not prevent this refresh; existing fork, release and Community advisory checks remain in effect.

The resulting `COMMUNITY_SCRIPTS_CORE_URL` should point to the [currently pinned Core commit](../../README.md#community-scripts-core-maintenance) and `COMMUNITY_SCRIPTS_URL` should point to this fork.

Installation and updates check whether the installer fork is behind Community Scripts. If it is behind or the check fails, continuing requires explicit confirmation. The installer does not synchronize the fork.

For unprivileged Immich LXC installations, nesting must be enabled for Redis user namespacing. If the selected settings disable nesting, the installer asks to enable it or aborts before container creation.

## Importing large external libraries

Immich stores thumbnails and previews in its media directory, even when the originals are on SSHFS. By default, this directory is `/opt/immich/upload` on the LXC root disk. Check free space there before a large import. If memory is limited, reduce job concurrency in the administration settings.

After an interrupted import, check **Administration → Jobs**. Let active and waiting jobs finish. If previews are still missing, verify that Immich can read the originals, then select **Missing** under **Generate Thumbnails**. If metadata extraction was interrupted too, run **Missing** for metadata extraction first. Check that the queue drains and that affected items display in the timeline.

## Optional SSHFS support

### During installation (PVE host)

1. **Enable SSHFS support for external libraries?** - Yes enables SSHFS support and preselects FUSE. Keep FUSE enabled in the container settings.
2. **Configure SSHFS connection now? (No: prepare only)** - Select one of the following:

| Choice | Result |
| --- | --- |
| Yes | Enter the SSH host, user, remote path and local mount path. Confirm the configuration. The installer sets up the read-only mount after creating the LXC. |
| No | Install SSHFS dependencies only. No keys or mount are configured. |

The default local mount path is `/mnt/immich-library`. Choose another directory directly under `/mnt` if needed.

For **Configure now**, generate a dedicated key when prompted or provide a matching key pair without a passphrase on the PVE host before installation:

- `/run/immich-sshfs/id_ed25519_immich` (mode 600)
- `/run/immich-sshfs/id_ed25519_immich.pub`

The keys are copied into the new LXC. The temporary host copies remain until reboot or manual removal.

### Configure later (installed Immich LXC)

After installation, enter the Immich LXC as root, not the PVE host. Run:

```bash
update
```

Accept the Core update/settings prompt and choose **2) Configure SSHFS** in the **Immich actions** menu. This configures SSHFS without updating Immich. Normal unattended updates skip the menu.

The assistant uses the same connection and mount checks as Configure now. Existing keys are reused; conflicting or duplicate fstab entries are refused. The installer backs up `/etc/fstab` before adding or updating an entry.

If the SSH server has not yet authorized the key, accept the optional `ssh-copy-id` prompt. Verify the remote host fingerprint before accepting it. If the automatic mount fails, correct SSH access and rerun the same configuration.

### After mounting

The installer verifies that the mount is read-only and that the service user `immich` can list the mount directory. This does not verify every nested directory or file. Add the configured mount path as an external library in the Immich web interface.

Use a dedicated SSH account with read access on the storage server. The mount uses `allow_other` so local users, including the Immich service, can access it.

### SSHFS boot order

The installer adds `x-systemd.after=networking.service` alongside `_netdev` so SSHFS waits for the local network service to finish on systems using `ifupdown2`. It omits `nofail`, which some FUSE helpers reject.

For an existing installation, run **Configure SSHFS** again with the same settings. It upgrades only a matching legacy read-only entry with the previous installer options. Regular Immich updates leave SSHFS unchanged.

After rebooting the LXC, check the boot order and service user access as root. Substitute your mount path below.

```bash
path=/mnt/immich-library
unit=$(systemd-escape --path --suffix=mount "$path")
journalctl -b -o short-monotonic --no-pager -u networking.service -u "$unit"
findmnt -M "$path" -t fuse.sshfs && runuser -u immich -- ls -A "$path" >/dev/null
```

This orders the mount after local network initialization. It does not guarantee that the remote SSH server is reachable.

## Patches

The [Immich installer](../../ct/immich.sh) and [installation script](../../install/immich-install.sh) both pin `RELEASE` to the Immich version approved by this fork. The fork does not maintain a separate Immich source repository or a modified Community Scripts core.

Each supported Immich release has a `patches/immich/X.Y.Z/patch.sh` file. The installer uses only the patch matching its selected release and aborts if it is missing or cannot be applied. The source patch is checked before application and applied before building the server and web application.

Current patch: [Immich v3.4.3](../../patches/immich/3.4.3/patch.sh). New releases require a corresponding version-specific patch reviewed against the upstream source.

### Why the fork stays on Immich v3.4.3 for now

Immich 4.0.0 changes parts of the API and of the database schema that the companion tools distributed by this repository rely on. [Immich Tools](../../ct/immich-tools.sh) (immich-power-tools) and [Immich ReverseGeo](../../ct/immich-reversegeo.sh) have not published Immich 4 support yet; moving Immich ahead of them would silently break working installations. This fork therefore keeps the release pinned to the last Immich version known to work with both tools and advances it only after a new release has been reviewed, patched and tested together with them.

Only the Immich release is held back. The installer scripts themselves continue to follow Community Scripts upstream changes.
