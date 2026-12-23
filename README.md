# Proxmox LXC Installers

Native Proxmox VE installers based on [Community Scripts](https://github.com/community-scripts/ProxmoxVE).

[![Installer license: MIT](.github/assets/badges/license-mit.svg)](LICENSE)
[![Platform: Proxmox VE](.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Container: LXC](.github/assets/badges/container-lxc.svg)](https://pve.proxmox.com/wiki/Linux_Container)
[![OS: Debian 13](.github/assets/badges/os-debian.svg)](https://www.debian.org/releases/trixie/)
[![Core: Pinned](.github/assets/badges/core-pinned.svg)](#community-scripts-core-maintenance)

![A home server beside a photo gallery featuring the Danish coast, Nyhavn and the beach huts of Løkken](.github/assets/immich-lxc-banner.webp)

| Installer | Documentation |
| --- | --- |
| AutoCaliWeb - Metadata Cleanup and Mass Assign Series | [AutoCaliWeb](docs/autocaliweb/README.md) |
| Immich - asset protection and optional read-only SSHFS (RC1) | [Immich](docs/immich/README.md) |
| Immich Tools - standalone Immich Power Tools (RC1) | [Immich Tools](docs/immich-tools/README.md) |
| Immich ReverseGeo - standalone reverse geocoding for Immich (RC2) | [Immich ReverseGeo](docs/immich-reversegeo/README.md) |

The AutoCaliWeb metadata tools and their patches use [GPL-3.0-or-later](misc/autocaliweb/LICENSE).

## Community Scripts Core maintenance

All maintained installers and their updaters use the same pinned upstream [Core commit `12d3081e`](https://github.com/community-scripts/core/commit/12d3081e45f10ab2cf0d257d16c3e1c6ec0d3854). The pin is updated only when relevant changes justify it. Community advisories remain active.

Maintenance policy: [AGENTS.md](AGENTS.md).

[Upstream documentation](https://github.com/community-scripts/ProxmoxVE#readme) · [Community Scripts Core](https://github.com/community-scripts/core) · [MIT License](LICENSE)
