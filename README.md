# Proxmox LXC Installers

Native Proxmox VE installers based on [Community Scripts](https://github.com/community-scripts/ProxmoxVE).

[![Installer license: MIT](.github/assets/badges/license-mit.svg)](LICENSE)
[![Platform: Proxmox VE](.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Container: LXC](.github/assets/badges/container-lxc.svg)](https://pve.proxmox.com/wiki/Linux_Container)
[![OS: Debian 13](.github/assets/badges/os-debian.svg)](https://www.debian.org/releases/trixie/)
[![Core: Pinned](.github/assets/badges/core-pinned.svg)](#community-scripts-core-maintenance)

## Immich

![A home server beside a photo gallery featuring the Danish coast, Nyhavn and the beach huts of Løkken](.github/assets/immich-lxc-banner.webp)

| Installer | Description | Documentation |
| --- | --- | --- |
| Immich | Asset protection and optional read-only SSHFS | [RC1](docs/immich/README.md) |
| Immich Tools | Standalone Immich Power Tools | [RC1](docs/immich-tools/README.md) |
| Immich ReverseGeo | Standalone reverse geocoding for Immich | [RC2](docs/immich-reversegeo/README.md) |

## AutoCaliWeb

![Illustration of an AutoCaliWeb library on a monitor beside an e-reader, books and a home server](.github/assets/autocaliweb-lxc-banner-v2.webp)

| Installer | Description | Documentation |
| --- | --- | --- |
| AutoCaliWeb | Metadata Cleanup and Mass Assign Series | [Guide](docs/autocaliweb/README.md) |

The AutoCaliWeb metadata tools and their patches use [GPL-3.0-or-later](misc/autocaliweb/LICENSE).

## Community Scripts Core maintenance

All maintained installers and their updaters use the same pinned upstream [Core commit `12d3081e`](https://github.com/community-scripts/core/commit/12d3081e45f10ab2cf0d257d16c3e1c6ec0d3854). The pin is updated only when relevant changes justify it. Community advisories remain active.

Maintenance policy: [AGENTS.md](AGENTS.md).

[Upstream documentation](https://github.com/community-scripts/ProxmoxVE#readme) · [Community Scripts Core](https://github.com/community-scripts/core) · [MIT License](LICENSE)
