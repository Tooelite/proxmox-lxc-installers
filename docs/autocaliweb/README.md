# AutoCaliWeb

Based on the metadata value mapping and change-set workflow introduced by [Calibre-Web-NextGen](https://github.com/new-usemame/Calibre-Web-NextGen).

Find and clean up inconsistent metadata or assign books to a series directly in the [AutoCaliWeb](https://codeberg.org/gelbphoenix/autocaliweb) admin interface. Metadata Cleanup adapts the NextGen workflow to the native Calibre API, AutoCaliWeb ingest and metadata enforcement, with automatic spelling-variant detection. Mass Assign Series provides an independent reviewed assignment workflow. Guess Series Numbers proposes series numbers from book titles for reviewed correction. This installer extends the [Community Scripts installer](https://community-scripts.org/scripts/autocaliweb) for native Debian 13 LXCs.

[![Metadata tools: GPL-3.0-or-later](../../.github/assets/badges/license-gpl-3.svg)](../../misc/autocaliweb/LICENSE)
[![Platform: Proxmox VE](../../.github/assets/badges/platform-proxmox.svg)](https://www.proxmox.com/en/products/proxmox-virtual-environment/overview)
[![Container: LXC](../../.github/assets/badges/container-lxc.svg)](https://pve.proxmox.com/wiki/Linux_Container)
[![OS: Debian 13](../../.github/assets/badges/os-debian.svg)](https://www.debian.org/releases/trixie/)
[![ACW: Patches](../../.github/assets/badges/acw-version.svg)](../../patches/autocaliweb)

## New installation

Run on the **Proxmox VE host** to create a new LXC with AutoCaliWeb **v0.12.13** from Codeberg and all three metadata tools. Docker is unsupported.

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main/ct/autocaliweb.sh)"
```

Open the web interface on port 8083. Choose **Admin → Metadata Cleanup**, **Admin → Mass Assign Series** or **Admin → Guess Series Numbers**.

## Existing Community Scripts LXC

Run once as root **inside the existing AutoCaliWeb v0.12.13 container**. The command backs up the old updater and uses the pinned Community Scripts Core to generate the same entrypoint as a fresh install. It leaves the application and its services untouched.

```bash
(
  set -e
  test "$(systemd-detect-virt --container)" = lxc
  test "$(cat /opt/autocaliweb/ACW_RELEASE)" = v0.12.13
  test -f /opt/autocaliweb/cps.py
  export COMMUNITY_SCRIPTS_CORE_URL=https://raw.githubusercontent.com/community-scripts/core/12d3081e45f10ab2cf0d257d16c3e1c6ec0d3854
  core="$(curl -fsSL "$COMMUNITY_SCRIPTS_CORE_URL/core/core.func")"
  source <(printf '%s\n' "$core")
  cp -a --backup=numbered /usr/bin/update /usr/bin/update.before-acw-fork
  write_update_entrypoint autocaliweb autocaliweb https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main
  cat /usr/bin/update
)
```

Check the fork URL and Core commit above before running `update`. To restore the original entrypoint, copy `/usr/bin/update.before-acw-fork` back to `/usr/bin/update`. The original updater can replace ACW with an unsupported version.

## Updates

Run `update` inside the container. The standard Community Scripts advisory and fork checks apply. The updater keeps ACW at v0.12.13 and checks the metadata tools on every run. Other ACW versions are rejected. No separate addon download command is needed.

On installation and every update, the native installer adapts both database lookups in `scripts/cover_enforcer.py` to use `ACW_CONFIG_DIR` (default `/etc/autocaliweb`). The detector loads the script for each queued change. No bind mount or additional restart is required. This compatibility fix is independent of the optional metadata tools and survives their removal.

Pending changes can run immediately. To review them first, stop `metadata-change-detector.service` before updating, inspect `/opt/autocaliweb/metadata_change_logs/`, then start the service when ready.

The patcher checks the release, file hashes and installed module before changing ACW. It accepts a previous patch only when the retained checkout matches exactly. It stops and restores active services only when changes are needed. Saved mappings and histories stay in the ACW configuration directory.

## Status and removal

```bash
bash /opt/autocaliweb-metadata-cleanup/install.sh status
bash /opt/autocaliweb-metadata-cleanup/install.sh revert
```

The next fork update reapplies the tools. Reverting the patch leaves saved data in place.

## Features

### Metadata analysis

- Detect spelling variants in authors, tags, series and publishers.
- Compare case, accents, spacing, separators and author name order.
- Group related values and display their book counts.
- Optionally search for possible typos.
- Search all metadata fields directly using partial names, exact names or LIKE patterns (% and _), with multiple search terms.

### Review and merge

- Select multiple variants within a group and choose or edit the Keep value, including a new canonical spelling or renaming an individual value.
- Preview affected books and their metadata before and after the merge. Reuse an existing target with the exact spelling and reject ambiguous or stale collisions.
- Save selected spelling variants as mappings without merging existing books.
- Review and merge several selected candidate groups in one batch without saving mappings.
- Preview and apply multiple saved mappings on existing books in a single change set.
- Exclude individual books from batch cleanup and review per-book results.
- Delete individual completed history entries or use Clear History to remove all accessible completed entries, including older entries outside the displayed history. Books and saved mappings are unchanged; deleted history records can no longer be undone.
- Apply confirmed changes using the installed Calibre API.
- Undo merges through the change-set history if the recorded metadata and associations are unchanged. Merges that collapse distinct case-only duplicate entries cannot be undone. Independent successful changes remain undoable. Partial merges, incoming mappings and undo are rejected if Calibre's setter would change unrelated or previously recorded spellings.

### Incoming metadata mappings

- Save source-to-target mappings to prevent duplicate spellings from recurring during imports and metadata editing.
- Match case, accent and whitespace variants of the source.
- Create, edit or remove mappings directly in the admin interface, independently of merge history.
- Apply mappings through automatic ingest, web uploads and the native metadata editor, including manually retrieved metadata.
- Preserve unchanged metadata values during manual editing.
- Change mappings without modifying existing books.

### Mass Assign Series

- Enable the metadata and title filters independently to search by authors, tags, series or publishers, by title, or by their intersection. Disabled filters retain their values but do not restrict results. At least one filter must be enabled, and enabled filters require search values unless Is empty is selected.
- Use Contains, Exact or LIKE for either filter, with multiple terms per filter. Use Is empty to find books without a value in the selected metadata field, optionally combined with a title search. For example, select Series and Is empty to find books without a series.
- Review a book table with titles, authors, current series and series indices. Select individual books, metadata groups or all matches; overlapping results are processed once.
- Assign an existing or new series only to books without a series, or replace existing series for selected books. Series indices are preserved; books are not automatically renumbered and tags are unchanged.
- Review the Before and After values in a separate preview, exclude books before confirmation or return to the search results with the selection intact.
- Undo completed assignments if the reviewed series and indices are unchanged.
- Keep assignment history separate from merge history and incoming mappings. Delete individual records or clear all accessible completed assignment history.

### Metadata synchronization

- Propagate metadata changes to EPUB and AZW3 files using ACW's existing automatic metadata enforcement when enabled.
- No additional service or database required.

## Screenshots

Metadata Cleanup and its admin entry (earlier interface screenshots):

![Metadata Cleanup in the AutoCaliWeb admin interface](screenshots/metadata-cleanup.webp)

![Metadata Cleanup entry in the AutoCaliWeb configuration overview](screenshots/admin-configuration.webp)

## License

The [metadata tools](../../misc/autocaliweb) and [ACW patches](../../patches/autocaliweb) retain [GPL-3.0-or-later](../../misc/autocaliweb/LICENSE). The surrounding Community Scripts installer is [MIT licensed](../../LICENSE).
