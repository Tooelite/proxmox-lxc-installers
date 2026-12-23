#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail

addon_dir="${ACW_ADDON_DIR:-/opt/autocaliweb-metadata-cleanup}"
origin="${COMMUNITY_SCRIPTS_URL:-https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main}"
origin="${origin%/}"
ref="${ACW_ADDON_REF:-${origin##*/}}"

# Refuse host, VM or other-container execution before downloading anything.
command -v systemd-detect-virt >/dev/null || {
  echo "Cannot verify an LXC environment: systemd-detect-virt is missing." >&2; exit 1;
}
virt="$(systemd-detect-virt --container 2>/dev/null || true)"
case "$virt" in
  lxc|lxc-libvirt) ;;
  *) echo "This installer requires an existing LXC container (detected: ${virt:-none}). No changes made." >&2; exit 1 ;;
esac

if (( $# == 0 )); then
  set -- apply
fi
case "$1" in
  status|apply|revert) ;;
  *) echo "Unknown action: $1" >&2; exit 2 ;;
esac
[[ "$addon_dir" == /* && "$addon_dir" != / ]] || {
  echo "ACW_ADDON_DIR must be an absolute addon directory." >&2; exit 2;
}
[[ "$ref" =~ ^[A-Za-z0-9._-]+$ && "$ref" != "." && "$ref" != ".." ]] || {
  echo "Invalid ACW_ADDON_REF." >&2; exit 2;
}
command -v python3 >/dev/null || { echo "python3 is required." >&2; exit 1; }

# Resolve the same source root the Python patcher receives.
acw_root="${ACW_ROOT:-/opt/autocaliweb}"
explicit_root=false
explicit_service_mode=false
args=("$@")
for (( i=1; i<${#args[@]}; i++ )); do
  case "${args[i]}" in
    --root)
      (( i + 1 < ${#args[@]} )) || { echo "--root requires a path." >&2; exit 2; }
      i=$((i + 1))
      acw_root="${args[i]}"
      explicit_root=true
      ;;
    --root=*)
      acw_root="${args[i]#--root=}"
      explicit_root=true
      ;;
    --service|--service=*|--offline)
      explicit_service_mode=true
      ;;
  esac
done
for file in ACW_RELEASE cps.py cps/constants.py cps/main.py cps/templates/admin.html uv.lock; do
  if [[ ! -f "$acw_root/$file" ]]; then
    echo "No supported native AutoCaliWeb installation found at $acw_root (missing $file). No changes made." >&2
    exit 1
  fi
done
if [[ "$explicit_root" == false && -n "${ACW_ROOT:-}" ]]; then
  set -- "$@" --root "$acw_root"
fi
if [[ "$1" != status ]]; then
  command -v patch >/dev/null || { echo "patch is required." >&2; exit 1; }
fi

if [[ "$1" != status && "$explicit_service_mode" == false ]]; then
  if [[ "$(systemctl show --property=LoadState --value autocaliweb.service 2>/dev/null)" != loaded ]]; then
    echo "No native autocaliweb.service found. Use an existing ACW installation or select its service explicitly. No changes made." >&2
    exit 1
  fi
  set -- "$@" --service autocaliweb.service
  for unit in acw-ingest-service.service acw-auto-zipper.service metadata-change-detector.service; do
    if [[ "$(systemctl show --property=LoadState --value "$unit" 2>/dev/null)" == loaded ]]; then
      set -- "$@" --service "$unit"
    fi
  done
fi

# Retain the installed checkout for status and exact removal.
previous=()
if [[ -e "$addon_dir" || -L "$addon_dir" ]]; then
  module_dir="$addon_dir/metadata_tools"
  # Retained checkouts through rc.5 use the original source directory.
  if [[ ! -e "$module_dir" && ! -L "$module_dir" ]]; then
    module_dir="$addon_dir/metadata_cleanup"
  fi
  [[ -d "$addon_dir" && ! -L "$addon_dir" && -f "$addon_dir/install.py" &&
     -f "$addon_dir/upstream.lock.json" && -d "$module_dir" && ! -L "$module_dir" ]] || {
    echo "Existing addon directory is invalid: $addon_dir" >&2; exit 1;
  }
  if [[ "$1" != apply ]]; then
    exec python3 -B "$addon_dir/install.py" "$@"
  fi
  previous=(--previous-module "$module_dir")
elif [[ "$1" != apply ]]; then
  echo "No installed addon checkout found." >&2
  exit 1
fi

# Always obtain the current patch catalog on apply. Keep the old checkout
# until the selected release and its patch have been verified and applied.
for tool in curl tar; do
  command -v "$tool" >/dev/null || { echo "$tool is required." >&2; exit 1; }
done
mkdir -p -- "$(dirname -- "$addon_dir")"
staging="$(mktemp -d "$(dirname -- "$addon_dir")/.metadata-cleanup-XXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
repo="${origin#https://raw.githubusercontent.com/}"
repo="${repo%/*}"
[[ "$repo" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || {
  echo "Unsupported installer repository: $origin" >&2; exit 1;
}
url="https://github.com/$repo/archive/$ref.tar.gz"
curl -fsSL -o "$staging/addon.tar.gz" "$url"
mkdir "$staging/tree"
# Keep the installed layout compatible with retained standalone checkouts.
tar -xzf "$staging/addon.tar.gz" -C "$staging/tree" --strip-components=3 --no-same-owner \
  --wildcards '*/misc/autocaliweb/*'
tar -xzf "$staging/addon.tar.gz" -C "$staging/tree" --strip-components=1 --no-same-owner \
  --wildcards '*/patches/autocaliweb/*'
[[ -f "$staging/tree/install.py" && -f "$staging/tree/upstream.lock.json" &&
   -d "$staging/tree/patches/autocaliweb" && -d "$staging/tree/metadata_tools" ]] || {
  echo "Downloaded archive is not the expected addon." >&2; exit 1;
}

result=0
python3 -B "$staging/tree/install.py" "$@" "${previous[@]}" || result=$?
# A restart can fail after a successful patch. Keep the matching checkout
# for removal in that case, otherwise preserve the previous checkout.
if (( result != 0 )); then
  state="$(python3 -B "$staging/tree/install.py" status --root "$acw_root")" || exit "$result"
  [[ "$state" == "Metadata Cleanup: patched ("* ]] || exit "$result"
fi

if (( ${#previous[@]} )); then
  mv -T -- "$addon_dir" "$staging/previous"
elif [[ -e "$addon_dir" || -L "$addon_dir" ]]; then
  echo "Addon destination appeared during installation; refusing overwrite." >&2
  exit 1
fi
if ! mv -T -- "$staging/tree" "$addon_dir"; then
  if [[ -d "$staging/previous" ]]; then
    mv -T -- "$staging/previous" "$addon_dir"
  fi
  echo "Could not retain the addon checkout." >&2
  exit 1
fi
exit "$result"
