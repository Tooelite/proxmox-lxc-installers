#!/usr/bin/env bash
# The upstream release selects the corresponding patch directory.
RELEASE="v3.4.3"
readonly RELEASE
# bash -c has no checkout path for the core to infer its origin from.
# Set the scripts origin before bootstrap; keep the upstream core unchanged.
INSTALLER_FORK="https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main"
export COMMUNITY_SCRIPTS_URL="${COMMUNITY_SCRIPTS_URL:-$INSTALLER_FORK}"
# Migrate previous fork URLs and upstream main while preserving custom origins.
case "${COMMUNITY_SCRIPTS_URL%/}" in
  https://raw.githubusercontent.com/Tooelite/immich-lxc-installers/main|https://raw.githubusercontent.com/Tooelite/immich-community-installer/main|https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main)
    COMMUNITY_SCRIPTS_URL="$INSTALLER_FORK"
    ;;
esac

# Pin the upstream Core (including misc/update.sh); advance only during manual maintenance.
export COMMUNITY_SCRIPTS_CORE_URL="https://raw.githubusercontent.com/community-scripts/core/12d3081e45f10ab2cf0d257d16c3e1c6ec0d3854"
# Do not let an unversioned local Core checkout override the pin.
unset COMMUNITY_SCRIPTS_CORE_DIR COMMUNITY_SCRIPTS_DIR
_cs_boot="$(curl -fsSL "${COMMUNITY_SCRIPTS_CORE_URL}/core/build.func")" || exit 1
[[ -n "$_cs_boot" ]] || exit 1
source <(printf '%s\n' "$_cs_boot") || exit 1
unset _cs_boot
# Copyright (c) 2021-2026 community-scripts ORG
# Author: vhsdream
# License: MIT | https://github.com/community-scripts/ProxmoxVE/raw/main/LICENSE
# Source: https://immich.app | Github: https://github.com/immich-app/immich

APP="immich"
var_tags="${var_tags:-photos}"
var_disk="${var_disk:-20}"
var_cpu="${var_cpu:-4}"
var_ram="${var_ram:-6144}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_arm64="${var_arm64:-yes}"
var_unprivileged="${var_unprivileged:-1}"
var_gpu="${var_gpu:-yes}"

header_info "$APP"
variables
color
catch_errors

# Refresh the installed updater before any application-update decision.
# On a host, or without this application's installation, leave it untouched.
case "$(detect_lxc_platform)" in
  container | incus-container)
    if ! command -v pveversion >/dev/null 2>&1 && [[ -d "/opt/$APP" ]] &&
       { ! grep -Fxq "export SCRIPT_SLUG=\"$APP\"" /usr/bin/update 2>/dev/null ||
         ! grep -Fxq "export UPDATE_SCRIPT_NAME=\"$APP\"" /usr/bin/update 2>/dev/null ||
         ! grep -Fxq "export COMMUNITY_SCRIPTS_URL=\"${COMMUNITY_SCRIPTS_URL%/}\"" /usr/bin/update 2>/dev/null ||
         ! grep -Fxq "export COMMUNITY_SCRIPTS_CORE_URL=\"$COMMUNITY_SCRIPTS_CORE_URL\"" /usr/bin/update 2>/dev/null ||
         ! grep -Fq '${COMMUNITY_SCRIPTS_CORE_URL}/misc/update.sh' /usr/bin/update 2>/dev/null; }; then
      write_update_entrypoint "$APP" "$APP" "$COMMUNITY_SCRIPTS_URL" || exit 1
      msg_ok "Refreshed pinned update entrypoint"
    fi
    ;;
esac

msg_warn "$(_cs_scripts_ref_line)"
# Compare the fork with its parent before running the native installer or updater.
immich_check_fork() {
  local comparison behind
  if ! comparison="$(_cs_curl_retry 'https://api.github.com/repos/community-scripts/ProxmoxVE/compare/main...Tooelite:main?per_page=1')" ||
    ! behind="$(jq -er '.behind_by | select(type == "number" and . >= 0 and . == floor)' <<<"$comparison" 2>/dev/null)"; then
    msg_warn "Could not check the installer fork against upstream"
  elif ((behind == 0)); then
    msg_ok "Installer fork is not behind community-scripts/ProxmoxVE"
    return 0
  else
    msg_warn "Installer fork is $behind commit(s) behind community-scripts/ProxmoxVE"
  fi
  prompt_confirm "Continue with the current installer fork?" "n"
}

# Collect and validate connection details using the existing Core prompts.
immich_sshfs_details() {
  SSHFS_HOST="$(prompt_input "SSH storage hostname or IPv4 address" "")"
  SSHFS_USER="$(prompt_input "SSH username" "")"
  SSHFS_PATH="$(prompt_input "Remote library path" "")"
  SSHFS_MOUNT="$(prompt_input "Local mount path" "/mnt/immich-library")"
  if [[ ! "$SSHFS_HOST" =~ ^[a-zA-Z0-9][a-zA-Z0-9.-]*$ ||
    ! "$SSHFS_USER" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$ ||
    ! "$SSHFS_PATH" =~ ^/[a-zA-Z0-9_./-]*$ ||
    ! "$SSHFS_MOUNT" =~ ^/mnt/[a-zA-Z0-9][a-zA-Z0-9_.-]*$ ]]; then
    msg_error "Use a valid SSH host, user, absolute remote path and mount directory directly under /mnt (no spaces)"
    return 1
  fi
  msg_info "SSHFS: $SSHFS_USER@$SSHFS_HOST:$SSHFS_PATH -> $SSHFS_MOUNT (read-only)"
  prompt_confirm "Use this SSHFS configuration?" "n"
}

# Validate or generate a key pair at the specified location. Never overwrite keys.
immich_sshfs_key() {
  local key="$1" public_key
  install -d -m 700 "$(dirname "$key")" || return 1
  if [[ -L "$key" || -L "$key.pub" ]]; then
    msg_error "SSH key paths must not be symbolic links"
    return 1
  fi
  if [[ ! -e "$key" && ! -e "$key.pub" ]] &&
    prompt_confirm "Generate a dedicated SSH key pair?" "n"; then
    ssh-keygen -t ed25519 -N '' -f "$key" || return 1
  fi
  if [[ ! -f "$key" || ! -f "$key.pub" ]]; then
    msg_error "Provide both SSH key files at $key and $key.pub, then retry"
    return 1
  fi
  if ! public_key="$(ssh-keygen -y -P '' -f "$key" 2>/dev/null)" ||
    [[ "$(awk '{print $1, $2}' <<<"$public_key")" != "$(awk 'NR == 1 {print $1, $2}' "$key.pub")" ]]; then
    msg_error "Use a matching SSH key pair without a passphrase (private key mode 600)"
    return 1
  fi
}

# Run the same mount configuration on the host or in an existing Immich LXC.
immich_sshfs_exec() {
  if command -v pveversion >/dev/null 2>&1; then
    pct exec "$CTID" -- "$@"
  else
    "$@"
  fi
}

immich_sshfs_mount() {
  local key="/root/.ssh/id_ed25519_immich" mountpoint="$SSHFS_MOUNT"
  local remote="$SSHFS_USER@$SSHFS_HOST" entry legacy existing active src type opts
  entry="$remote:$SSHFS_PATH $mountpoint fuse.sshfs ro,_netdev,x-systemd.after=networking.service,allow_other,IdentityFile=$key,IdentitiesOnly=yes,BatchMode=yes,StrictHostKeyChecking=yes,ConnectTimeout=10 0 0"
  legacy="${entry/,_netdev,x-systemd.after=networking.service,/,_netdev,nofail,}"
  existing="$(immich_sshfs_exec awk -v target="$mountpoint" '$1 !~ /^#/ && $2 == target {print $1, $2, $3, $4, $5, $6}' /etc/fstab)" || return 1
  if [[ -n "$existing" && "$existing" != "$entry" && "$existing" != "$legacy" ]]; then
    msg_error "Conflicting or duplicate fstab entry for $mountpoint; no changes made"
    return 1
  fi
  if active="$(immich_sshfs_exec findmnt -rn -M "$mountpoint" -o SOURCE,FSTYPE,OPTIONS)"; then
    read -r src type opts <<<"$active"
    if [[ "$active" == *$'\n'* || "$src" != "$remote:$SSHFS_PATH" || "$type" != "fuse.sshfs" || ",$opts," != *,ro,* ]]; then
      msg_error "A different or writable filesystem is mounted at $mountpoint; no changes made"
      return 1
    fi
  else
    # Do not hide existing local data or mount through a symbolic link.
    if ! immich_sshfs_exec bash -c '[[ "$(realpath -m -- "$1")" == "$1" && ! -L "$1" ]] && { [[ ! -e "$1" ]] || { [[ -d "$1" ]] && found="$(find "$1" -mindepth 1 -maxdepth 1 -print -quit)" && [[ -z "$found" ]]; }; }' -- "$mountpoint"; then
      msg_error "Mount directory must be empty and must not be a symbolic link: $mountpoint"
      return 1
    fi
    immich_sshfs_exec install -d -m 755 "$mountpoint" || return 1
  fi

  if [[ "$existing" != "$entry" ]]; then
    # Only migrate the previous installer options for this exact source and target.
    immich_sshfs_exec bash -ec '
      backup=$(mktemp /etc/fstab.immich.XXXXXX)
      cp -p /etc/fstab "$backup"
      if [[ -z "$2" ]]; then
        printf "\n%s\n" "$1" >>/etc/fstab
      else
        line=$(awk -v target="$3" "\$1 !~ /^#/ && \$2 == target {print NR}" /etc/fstab)
        [[ "$line" =~ ^[0-9]+$ ]]
        sed -i "${line}s/,nofail,/,x-systemd.after=networking.service,/" /etc/fstab
      fi
    ' -- "$entry" "$existing" "$mountpoint" || return 1
    immich_sshfs_exec systemctl daemon-reload || return 1
  fi
  if [[ -z "$active" ]]; then
    immich_sshfs_exec mount "$mountpoint" || {
      msg_warn "Mount failed; authorize the SSH key and verify the remote host key, then retry SSHFS configuration"
      return 1
    }
  fi
  active="$(immich_sshfs_exec findmnt -rn -M "$mountpoint" -o SOURCE,FSTYPE,OPTIONS)" || return 1
  read -r src type opts <<<"$active"
  if [[ "$active" == *$'\n'* || "$src" != "$remote:$SSHFS_PATH" || "$type" != "fuse.sshfs" || ",$opts," != *,ro,* ]]; then
    msg_error "Expected read-only SSHFS mount was not found: $mountpoint"
    return 1
  fi
  if ! immich_sshfs_exec runuser -u immich -- ls -A -- "$mountpoint" >/dev/null; then
    msg_error "Immich cannot read $mountpoint; check remote SSH user and directory permissions"
    return 1
  fi
  msg_ok "Read-only SSHFS mount verified for immich: $mountpoint"
}

immich_sshfs_authorize() {
  local key="/root/.ssh/id_ed25519_immich" remote="$SSHFS_USER@$SSHFS_HOST"
  if ! prompt_confirm "Copy the public SSH key to $remote (ssh-copy-id)?" "n"; then
    return 0
  fi
  if command -v pveversion >/dev/null 2>&1; then
    lxc-attach -n "$CTID" -- ssh-copy-id -i "$key.pub" -o StrictHostKeyChecking=ask "$remote" </dev/tty
  else
    ssh-copy-id -i "$key.pub" -o StrictHostKeyChecking=ask "$remote" </dev/tty
  fi
}

# Configure now: prepare the key on the host, then transfer it to the new LXC.
immich_sshfs_prepare() {
  immich_sshfs_details || return 1
  SSHFS_KEY="/run/immich-sshfs/id_ed25519_immich"
  immich_sshfs_key "$SSHFS_KEY"
}

immich_sshfs_finish() {
  local key="/root/.ssh/id_ed25519_immich"
  pct exec "$CTID" -- test -s /root/.immich_patch_sha256 || return 1
  pct exec "$CTID" -- test ! -e "$key" || return 1
  pct exec "$CTID" -- test ! -e "$key.pub" || return 1
  pct exec "$CTID" -- install -d -m 700 /root/.ssh || return 1
  pct push "$CTID" "$SSHFS_KEY" "$key" --perms 0600 --user 0 --group 0 || return 1
  pct push "$CTID" "$SSHFS_KEY.pub" "$key.pub" --perms 0644 --user 0 --group 0 || return 1
  MODE= mode= immich_sshfs_authorize || msg_warn "SSH key transfer failed; authorize the key manually"
  immich_sshfs_mount
}

# Configure later: use the installed LXC, never rebuild or update Immich.
immich_sshfs_configure() {
  [[ "$EUID" == 0 && -d /opt/immich && -c /dev/fuse ]] || {
    msg_error "Run inside the installed Immich LXC as root with FUSE enabled"
    return 1
  }
  immich_sshfs_details || return 1
  ensure_dependencies fuse3 sshfs openssh-client || return 1
  immich_sshfs_key "/root/.ssh/id_ed25519_immich" || return 1
  immich_sshfs_authorize || msg_warn "SSH key transfer failed; authorize the key manually"
  immich_sshfs_mount
}

if command -v pveversion >/dev/null 2>&1 && ! dpkg --compare-versions "$(_pve_version)" ge 9.1; then
  msg_error "Immich requires Proxmox VE 9.1 or newer on the host."
  exit 1
fi

immich_check_fork || exit 1
# Require a matching patch before start() can create a container or run an update.
if ! IMMICH_PATCH_HELPER="$(_cs_fetch_text "patches/immich/release-gate.sh")" || [[ -z "$IMMICH_PATCH_HELPER" ]]; then
  msg_error "Immich patch helper unavailable"
  exit 1
fi
source /dev/stdin <<<"$IMMICH_PATCH_HELPER"
unset IMMICH_PATCH_HELPER
immich_prepare_patch "$RELEASE" || exit 1

function update_script() {
  # Keep non-interactive updates and the default Core menu selection unchanged.
  if [[ -t 0 ]] && ! is_unattended && [[ -d /opt/immich ]]; then
    local action
    action="$(msg_menu "Immich actions" "1" "Update Immich" "2" "Configure SSHFS")"
    if [[ "$action" == "2" ]]; then
      immich_sshfs_configure || exit 1
      exit 0
    fi
  fi
  immich_check_release "$RELEASE" || exit 1
  header_info
  msg_warn "$(_cs_scripts_ref_line)"
  check_container_storage
  check_container_resources
  if [[ ! -d /opt/immich ]]; then
    msg_error "No ${APP} Installation Found!"
    exit
  fi
  if [[ -f /etc/apt/sources.list.d/immich.list ]]; then
    msg_error "Wrong Debian version detected!"
    msg_error "You must upgrade your LXC to Debian Trixie before updating."
    msg_error "Please visit https://github.com/community-scripts/ProxmoxVE/discussions/7726 for details."
    echo "${TAB3}  If you have upgraded your LXC to Trixie and you still see this message, please open an Issue in the Community-Scripts repo."
    exit
  fi

  # Check the release and patch digest before changing packages or stopping services.
  # The core's pending marker handles interrupted deployments, including patch-only updates.
  local update_required=0 check_rc installed
  if check_for_gh_release "Immich" "immich-app/immich" "$RELEASE" "each release is tested individually before the version is updated"; then
    update_required=1
  else
    check_rc=$?
    installed="$(cat ~/.immich 2>/dev/null || true)"
    if [[ "$check_rc" != 1 || "${installed#v}" != "${RELEASE#v}" || -e ~/.immich.pending ]]; then
      msg_error "Immich release check failed; update aborted"
      exit 1
    fi
    if [[ "$(cat ~/.immich_patch_sha256 2>/dev/null || true)" != "$IMMICH_PATCH_SHA256" ]]; then
      msg_custom "ℹ️" "$YW" "Immich patch update available"
      update_required=1
    fi
  fi
  if ((update_required)); then
    PREV_IMMICH="${CS_PREVIOUS_VERSION:-$(cat ~/.immich 2>/dev/null || true)}"
    SRC_DIR="/opt/${APP}/source"
    # This directory holds build sources, not the running app. Validate before APT changes.
    FORCE_UPDATE=1 CLEAN_INSTALL=1 fetch_and_deploy_gh_release "Immich" "immich-app/immich" "tarball" "$RELEASE" "$SRC_DIR"
    immich_apply_patch "$RELEASE" "$SRC_DIR" || exit 1
    # The LXC cannot query pveversion. Verify unpacking before regular package upgrades and service changes.
    fetch_prebuilt_libs
  fi

  if ! grep -qsE '^[[:space:]]*Suites:.*(^|[[:space:]])testing([[:space:]]|$)' /etc/apt/sources.list.d/*.sources; then
    msg_info "Adding Debian Testing repo"
    if grep -q "trixie-updates" /etc/apt/sources.list.d/debian.sources 2>/dev/null; then
      sed -i 's/ trixie-updates/ trixie-updates testing/g' /etc/apt/sources.list.d/debian.sources
    elif grep -qsE '^[[:space:]]*Suites:.*trixie' /etc/apt/sources.list.d/debian.sources; then
      sed -i '/^[[:space:]]*Suites:.*trixie/ s/$/ testing/' /etc/apt/sources.list.d/debian.sources
    else
      cat <<EOF >/etc/apt/sources.list.d/testing.sources
Types: deb
URIs: http://deb.debian.org/debian
Suites: testing
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
    fi
    cat <<EOF >/etc/apt/preferences.d/preferences
Package: *
Pin: release a=unstable
Pin-Priority: 450

Package: *
Pin:release a=testing
Pin-Priority: 450
EOF
    [[ -f /etc/apt/preferences.d/immich ]] && rm /etc/apt/preferences.d/immich
    apt_update_safe
    msg_ok "Added Debian Testing repo"
  fi

  if ! grep -qs "repo.jellyfin.org" /etc/apt/sources.list.d/*.{sources,list}; then
    msg_info "Adding Jellyfin repo"
    setup_deb822_repo \
      "jellyfin" \
      "https://repo.jellyfin.org/jellyfin_team.gpg.key" \
      "https://repo.jellyfin.org/debian" \
      "$(get_os_info codename)"
    msg_ok "Added Jellyfin repo"
  fi

  if ! dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libmimalloc3 2>/dev/null)" ge 3.1 ||
    ! dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libde265-dev 2>/dev/null)" ge 1.1.3; then
    msg_info "Installing/upgrading Testing repo packages"
    apt_update_safe
    $STD apt install -t testing libmimalloc3 libde265-dev -y
    msg_ok "Installed/upgraded Testing repo packages"
  fi

  if ! command -v mise >/dev/null 2>&1; then
    MISE_ARCH="x64"
    [[ "$(arch_resolve)" == "arm64" ]] && MISE_ARCH="arm64"
    fetch_and_deploy_gh_release "mise" "jdx/mise" "singlefile" "latest" "/usr/local/bin" "mise-v*-linux-${MISE_ARCH}"
  fi

  cd /tmp
  if [[ -f ~/.intel_version ]]; then
    INTEL_SRC="https://raw.githubusercontent.com/immich-app/immich/${RELEASE}/machine-learning"
    curl -fsSL "${INTEL_SRC}/scripts/install-intel-runtime.sh" -o ./intel-runtime 2>/dev/null ||
      curl_with_retry "${INTEL_SRC}/Dockerfile" "./intel-runtime"
    readarray -t INTEL_URLS < <(grep -oE 'https://github\.com/intel/[^[:space:]]+\.deb' ./intel-runtime)
    INTEL_RELEASE="$(grep -oE 'intel-opencl-icd_[^_]+' ./intel-runtime | cut -d_ -f2)" || true
    rm -f ./intel-runtime
    if [[ -z "$INTEL_RELEASE" ]]; then
      msg_warn "No Intel runtime found for Immich ${RELEASE}, keeping the installed one"
    elif [[ "$INTEL_RELEASE" != "$(cat ~/.intel_version)" ]]; then
      msg_info "Updating Intel OpenVINO dependencies"
      for url in "${INTEL_URLS[@]}"; do
        curl_with_retry "$url" "$(basename "$url")"
      done
      $STD apt-mark unhold libigdgmm12
      $STD apt install -y --allow-downgrades ./libigdgmm12*.deb
      rm ./libigdgmm12*.deb
      $STD apt install -y ./*.deb
      rm ./*.deb
      $STD apt-mark hold libigdgmm12
      dpkg-query -W -f='${Version}\n' intel-opencl-icd >~/.intel_version
      msg_ok "Updated Intel OpenVINO dependencies"
    fi
  fi
  # Libraries the prebuilt image-processing libraries link against; pigz compresses database backups.
  ensure_dependencies liblcms2-dev libjpeg62-turbo-dev libspng-dev libexif-dev libopenjp2-7-dev libaom-dev pigz

  # 3.3.0 reads geodata/countryInfo.txt; the update before #17823 saved it into app/ instead.
  if [[ -d /opt/immich/geodata && ! -s /opt/immich/geodata/countryInfo.txt ]]; then
    msg_info "Restoring geodata/countryInfo.txt"
    if [[ -s /opt/immich/app/countryInfo.txt ]]; then
      mv /opt/immich/app/countryInfo.txt /opt/immich/geodata/countryInfo.txt
    else
      curl_with_retry "https://download.geonames.org/export/dump/countryInfo.txt" /opt/immich/geodata/countryInfo.txt
    fi
    chown immich:immich /opt/immich/geodata/countryInfo.txt
    systemctl restart immich-web
    msg_ok "Restored geodata/countryInfo.txt"
  fi

  if ((update_required)); then
    msg_warn "The update takes 5-15 minutes, do not interrupt it"
    INSTALL_DIR="/opt/${APP}"
    UPLOAD_DIR="$(sed -n '/^IMMICH_MEDIA_LOCATION/s/[^=]*=//p' /opt/immich/.env)"
    APP_DIR="${INSTALL_DIR}/app"
    PLUGIN_DIR="${APP_DIR}/plugins/immich-plugin-core"
    ML_DIR="${APP_DIR}/machine-learning"
    GEO_DIR="${INSTALL_DIR}/geodata"

    setup_uv
    # An interrupted update leaves app/ empty, so there may be no immich-admin to call.
    if [[ "$PREV_IMMICH" > "2.5.1" && -x /opt/immich/app/bin/immich-admin ]]; then
      msg_info "Enabling Maintenance Mode"
      cd /opt/immich/app/bin
      $STD ./immich-admin enable-maintenance-mode || true
      export MAINT_MODE=1
      $STD cd -
      msg_ok "Enabled Maintenance Mode"
    fi
    [[ -x /opt/immich/app/bin/immich-admin ]] || export MAINT_MODE=1
    msg_info "Stopping Services"
    systemctl stop immich-web
    systemctl stop immich-ml
    msg_ok "Stopped Services"
    install_prebuilt_libs
    VCHORD_RELEASE="1.1.1"
    PG_VERSION=$(ls /etc/postgresql/ 2>/dev/null | sort -V | tail -1)
    PG_VERSION=${PG_VERSION:-16}
    [[ -f ~/.vchord_version ]] && mv ~/.vchord_version ~/.vectorchord
    if check_for_gh_release "VectorChord" "supervc-stack/VectorChord" "${VCHORD_RELEASE}" "updated together with Immich after testing"; then
      # dead tuples in smart_search/face_search make the REINDEX below fail with
      # "missing chunk ... for toast value" on VectorChord 1.0.0 (#15588); must vacuum
      # while still on the old extension version, a post-upgrade vacuum errors instead
      $STD sudo -u postgres psql -d immich -c "VACUUM (ANALYZE) smart_search;"
      $STD sudo -u postgres psql -d immich -c "VACUUM (ANALYZE) face_search;"
      fetch_and_deploy_gh_release "VectorChord" "supervc-stack/VectorChord" "binary" "${VCHORD_RELEASE}" "/tmp" "postgresql-${PG_VERSION}-vchord_*_$(arch_resolve).deb"
      systemctl restart postgresql
      $STD sudo -u postgres psql -d immich -c "ALTER EXTENSION vector UPDATE;"
      $STD sudo -u postgres psql -d immich -c "ALTER EXTENSION vchord UPDATE;"
      $STD sudo -u postgres psql -d immich -c "REINDEX INDEX face_index;"
      $STD sudo -u postgres psql -d immich -c "REINDEX INDEX clip_index;"
    fi

    [[ -f "$ML_DIR"/ml_start.sh ]] && cp "$ML_DIR"/ml_start.sh "$INSTALL_DIR"
    if grep -qs "set -a" "$APP_DIR"/bin/start.sh && grep -qs "warnings" "$APP_DIR"/bin/start.sh; then
      cp "$APP_DIR"/bin/start.sh "$INSTALL_DIR"
    else
      cat <<EOF >"$INSTALL_DIR"/start.sh
#!/usr/bin/env bash

set -a
. ${INSTALL_DIR}/.env
set +a

/usr/bin/node --no-warnings ${APP_DIR}/dist/main.js "\$@"
EOF
      chmod +x "$INSTALL_DIR"/start.sh
    fi

    (
      shopt -s dotglob
      rm -rf "${APP_DIR:?}"/*
    )

    PNPM_VERSION="$(jq -r '.packageManager | split("@")[1] | split("+")[0]' ${SRC_DIR}/package.json)"
    export COREPACK_ENABLE_DOWNLOAD_PROMPT=0
    export CI=1
    NODE_VERSION="26" NODE_MODULE="corepack" setup_nodejs
    $STD corepack prepare "pnpm@${PNPM_VERSION}" --activate
    export PATH="/root/.local/share/pnpm/bin:$PATH"
    $STD pnpm config set --global dangerouslyAllowAllBuilds true

    msg_info "Updating Immich web and microservices"
    cd "$SRC_DIR"/server
    # server build
    $STD pnpm --filter @immich/sdk --filter @immich/plugin-sdk --filter immich build
    $STD pnpm --filter immich --prod --no-optional deploy "$APP_DIR"
    export SHARP_FORCE_GLOBAL_LIBVIPS=true
    $STD pnpm --dir "$APP_DIR/node_modules/sharp" exec npm run build

    # Patch helmet.json: disable upgrade-insecure-requests for HTTP access
    if [[ -f "$APP_DIR/helmet.json" ]]; then
      jq '.contentSecurityPolicy.directives["upgrade-insecure-requests"] = null' "$APP_DIR/helmet.json" >"$APP_DIR/helmet.json.tmp" && mv "$APP_DIR/helmet.json.tmp" "$APP_DIR/helmet.json"
    fi

    cp "$APP_DIR"/package.json "$APP_DIR"/bin
    sed -i "s|^start|${APP_DIR}/bin/start|" "$APP_DIR"/bin/immich-admin

    # sdk, cli & web build
    cd "$SRC_DIR"
    echo "packageImportMethod: hardlink" >>./pnpm-workspace.yaml
    unset SHARP_FORCE_GLOBAL_LIBVIPS
    $STD pnpm --filter @immich/sdk --filter immich-web --filter @immich/cli build
    $STD pnpm --filter @immich/cli --prod --no-optional deploy "$APP_DIR"/cli
    cp -a web/build "$APP_DIR"/www
    cp LICENSE "$APP_DIR"
    [[ -f "$INSTALL_DIR"/start.sh ]] && mv "$INSTALL_DIR"/start.sh "$APP_DIR"/bin

    # plugins
    cd "$SRC_DIR"
    export MISE_TRUSTED_CONFIG_PATHS="$SRC_DIR"/mise.toml
    export MISE_DISABLE_TOOLS=github:jellyfin/jellyfin-ffmpeg,java,terragrunt,opentofu,restic,npm:@openapitools/openapi-generator-cli,npm:oazapfts
    export MISE_LOCKFILE_MODE=merge MISE_LOCKFILE_PLATFORMS="linux-$(arch_resolve x64 arm64)"
    mise_ok=0
    for i in 1 2 3; do
      $STD mise install && {
        mise_ok=1
        break
      }
      msg_warn "mise install failed (attempt $i/3) - retrying"
      sleep 5
    done
    [[ "$mise_ok" -eq 1 ]] || exit 1
    export PATH="$(mise bin-paths 2>/dev/null | tr '\n' ':')$PATH"
    if ! command -v extism-js >/dev/null 2>&1; then
      # extism-js ships as a bare gzip-compressed single binary (.gz) that
      # fetch_and_deploy_gh_release cannot deploy; fetch + gunzip it directly.
      EXTISM_ARCH="$(arch_resolve x86_64 aarch64)"
      EXTISM_VERSION="$(grep -oP '"github:extism/js-pdk"\s*=\s*"\K[^"]+' "$SRC_DIR"/mise.toml)"
      curl_download /tmp/extism-js.gz "https://github.com/extism/js-pdk/releases/download/${EXTISM_VERSION}/extism-js-${EXTISM_ARCH}-linux-${EXTISM_VERSION}.gz"
      gunzip -f /tmp/extism-js.gz
      install -m 0755 /tmp/extism-js /usr/local/bin/extism-js
      rm -f /tmp/extism-js
    fi
    if ! command -v wasm-merge >/dev/null 2>&1; then
      # extism-js needs binaryen's `wasm-merge` to build the plugin wasm. mise
      # 2026.7.0's github backend no longer exposes `wasm-merge` on PATH (ubi only
      # extracts a single binary), so install the pinned binaryen release from
      # mise.toml directly. The extracted bin/ keeps libbinaryen.so alongside it.
      BINARYEN_VERSION="$(grep -oiP 'binaryen"\s*=\s*"\Kversion_[0-9]+' "$SRC_DIR"/mise.toml | head -n1)"
      [[ -z "$BINARYEN_VERSION" ]] && BINARYEN_VERSION="version_124"
      BINARYEN_ARCH="$(arch_resolve x86_64 aarch64)"
      curl_download /tmp/binaryen.tar.gz "https://github.com/WebAssembly/binaryen/releases/download/${BINARYEN_VERSION}/binaryen-${BINARYEN_VERSION}-${BINARYEN_ARCH}-linux.tar.gz"
      tar -xzf /tmp/binaryen.tar.gz -C /opt
      rm -f /tmp/binaryen.tar.gz
      export PATH="/opt/binaryen-${BINARYEN_VERSION}/bin:$PATH"
    fi
    $STD mise exec -- pnpm --filter @immich/sdk --filter @immich/plugin-sdk --filter @immich/plugin-core install --frozen-lockfile
    $STD mise exec -- pnpm --filter @immich/sdk --filter @immich/plugin-sdk --filter @immich/plugin-core build
    mkdir -p "$PLUGIN_DIR"
    cp -r ./packages/plugin-core/dist "$PLUGIN_DIR"/dist
    cp ./packages/plugin-core/manifest.json "$PLUGIN_DIR"
    msg_ok "Updated Immich server, web, cli and plugins"

    RESTIC_REF="$(grep -oP 'futo-org/restic:sha-\K[0-9a-f]+' "$SRC_DIR"/server/Dockerfile)" || true
    if [[ -z "$RESTIC_REF" ]]; then
      RESTIC_DIGEST="$(grep -oP 'futo-org/restic:[^@]+@\Ksha256:[0-9a-f]+' "$SRC_DIR"/server/Dockerfile)"
      GHCR_TOKEN="$(curl -fsSL 'https://ghcr.io/token?scope=repository:futo-org/restic:pull' | jq -r .token)"
      RESTIC_MANIFEST="$(curl -fsSL -H "Authorization: Bearer ${GHCR_TOKEN}" -H 'Accept: application/vnd.oci.image.index.v1+json' "https://ghcr.io/v2/futo-org/restic/manifests/${RESTIC_DIGEST}" | jq -r '[.manifests[] | select(.platform.os == "linux")][0].digest')"
      RESTIC_CONFIG="$(curl -fsSL -H "Authorization: Bearer ${GHCR_TOKEN}" -H 'Accept: application/vnd.oci.image.manifest.v1+json' "https://ghcr.io/v2/futo-org/restic/manifests/${RESTIC_MANIFEST}" | jq -r .config.digest)"
      RESTIC_REF="$(curl -fsSL -H "Authorization: Bearer ${GHCR_TOKEN}" "https://ghcr.io/v2/futo-org/restic/blobs/${RESTIC_CONFIG}" | jq -r '.config.Labels["org.opencontainers.image.revision"] // empty')"
    fi
    RESTIC_PROXY_REF="$(grep -oP 'futo-org/backups/restic-proxy:\K[^@]+' "$SRC_DIR"/server/Dockerfile)"
    if [[ "$(cat ~/.immich_restic 2>/dev/null)" != "${RESTIC_REF} ${RESTIC_PROXY_REF}" || ! -x /usr/local/bin/restic ]]; then
      FUTO_DIR=/opt/staging/futo
      rm -rf "$FUTO_DIR"
      $STD git clone --filter=blob:none --no-checkout https://github.com/futo-org/restic "$FUTO_DIR"/restic
      $STD git -C "$FUTO_DIR"/restic checkout "$RESTIC_REF"
      $STD git clone --depth 1 --filter=blob:none --sparse -b "$RESTIC_PROXY_REF" https://github.com/futo-org/backups "$FUTO_DIR"/backups
      $STD git -C "$FUTO_DIR"/backups sparse-checkout set packages/restic-proxy
      GO_VERSION="$(awk '/^go /{print $2}' "$FUTO_DIR"/backups/packages/restic-proxy/go.mod)" setup_go
      msg_info "Building restic for FUTO Backups"
      cd "$FUTO_DIR"/restic
      $STD env CGO_ENABLED=0 go build -o /usr/local/bin/restic ./cmd/restic
      cd "$FUTO_DIR"/backups/packages/restic-proxy
      $STD env CGO_ENABLED=0 go build -o /usr/local/bin/restic-proxy .
      cd "$SRC_DIR"
      rm -rf "$FUTO_DIR"
      echo "${RESTIC_REF} ${RESTIC_PROXY_REF}" >~/.immich_restic
      msg_ok "Built restic for FUTO Backups"
    fi

    cd "$SRC_DIR"/machine-learning
    mkdir -p "$ML_DIR"
    # chown excluding upload dir contents (may be a mount with restricted permissions)
    chown immich:immich "$INSTALL_DIR"
    find "$INSTALL_DIR" -maxdepth 1 -mindepth 1 ! -name upload -exec chown -R immich:immich {} +
    chown immich:immich "${UPLOAD_DIR:-$INSTALL_DIR/upload}" 2>/dev/null || true
    chown immich:immich ./uv.lock
    export VIRTUAL_ENV="${ML_DIR}"/ml-venv
    if [[ -f ~/.openvino ]]; then
      ML_PYTHON="python3.13"
      msg_info "Pre-installing Python ${ML_PYTHON} for machine-learning"
      for attempt in $(seq 1 3); do
        $STD sudo --preserve-env=VIRTUAL_ENV -Pnu immich uv python install "${ML_PYTHON}" && break
        [[ $attempt -lt 3 ]] && msg_warn "Python download attempt $attempt failed, retrying..." && sleep 5
      done
      msg_ok "Pre-installed Python ${ML_PYTHON}"
      msg_info "Updating Intel OpenVINO machine-learning"
      for attempt in $(seq 1 3); do
        $STD sudo --preserve-env=VIRTUAL_ENV,UV_HTTP_TIMEOUT,UV_CONCURRENT_DOWNLOADS,UV_CONCURRENT_BUILDS,UV_CONCURRENT_INSTALLS -Pnu immich uv sync --extra openvino --no-dev --upgrade-package watchfiles --active --link-mode copy -n -p "${ML_PYTHON}" --managed-python && break
        [[ $attempt -eq 3 ]] && { ML_FAILED=1; break; }
        # Parallel fetches can trip DNS rate limits (AdGuard, Pi-hole); retry one at a time.
        export UV_CONCURRENT_DOWNLOADS=1 UV_CONCURRENT_BUILDS=1 UV_CONCURRENT_INSTALLS=1
        msg_warn "uv sync attempt $attempt failed, retrying one download at a time..." && sleep 10
      done
      [[ "${ML_FAILED:-0}" == 1 ]] || patchelf --clear-execstack "${VIRTUAL_ENV}/lib/python3.13/site-packages/onnxruntime/capi/onnxruntime_pybind11_state.cpython-313-$(arch_resolve "x86_64" "aarch64")-linux-gnu.so"
      [[ "${ML_FAILED:-0}" == 1 ]] || msg_ok "Updated Intel OpenVINO machine-learning"
    else
      ML_PYTHON="python3.13"
      msg_info "Pre-installing Python ${ML_PYTHON} for machine-learning"
      for attempt in $(seq 1 3); do
        $STD sudo --preserve-env=VIRTUAL_ENV -Pnu immich uv python install "${ML_PYTHON}" && break
        [[ $attempt -lt 3 ]] && msg_warn "Python download attempt $attempt failed, retrying..." && sleep 5
      done
      msg_ok "Pre-installed Python ${ML_PYTHON}"
      msg_info "Updating machine-learning"
      for attempt in $(seq 1 3); do
        $STD sudo --preserve-env=VIRTUAL_ENV,UV_HTTP_TIMEOUT,UV_CONCURRENT_DOWNLOADS,UV_CONCURRENT_BUILDS,UV_CONCURRENT_INSTALLS -Pnu immich uv sync --extra cpu --no-dev --upgrade-package watchfiles --active --link-mode copy -n -p "${ML_PYTHON}" --managed-python && break
        [[ $attempt -eq 3 ]] && { ML_FAILED=1; break; }
        # Parallel fetches can trip DNS rate limits (AdGuard, Pi-hole); retry one at a time.
        export UV_CONCURRENT_DOWNLOADS=1 UV_CONCURRENT_BUILDS=1 UV_CONCURRENT_INSTALLS=1
        msg_warn "uv sync attempt $attempt failed, retrying one download at a time..." && sleep 10
      done
      [[ "${ML_FAILED:-0}" == 1 ]] || msg_ok "Updated machine-learning"
    fi
    [[ "${ML_FAILED:-0}" == 1 ]] && msg_warn "uv sync failed three times, machine learning was not updated"
    cd "$SRC_DIR"
    cp -a machine-learning/{ann,immich_ml} "$ML_DIR"
    [[ -f "$INSTALL_DIR"/ml_start.sh ]] && mv "$INSTALL_DIR"/ml_start.sh "$ML_DIR"
    # Regenerate ml_start.sh if it is missing (e.g. lost by a previously interrupted update),
    # otherwise immich-ml.service fails to start with status=203/EXEC
    if [[ ! -f "$ML_DIR"/ml_start.sh ]]; then
      cat <<EOF >"$ML_DIR"/ml_start.sh
#!/usr/bin/env bash

cd ${ML_DIR}
. ${VIRTUAL_ENV}/bin/activate

set -a
. ${INSTALL_DIR}/.env
set +a

python3 -m immich_ml
EOF
      chmod +x "$ML_DIR"/ml_start.sh
    fi
    [[ -f ~/.openvino ]] && sed -i "/intra_op/s/int = 0/int = os.cpu_count() or 0/" "$ML_DIR"/immich_ml/config.py
    ln -sf "$APP_DIR"/resources "$INSTALL_DIR"
    cd "$APP_DIR"
    grep -rl /usr/src | xargs -n1 sed -i "s|\/usr/src|$INSTALL_DIR|g"
    grep -rlE "'/build'" | xargs -n1 sed -i "s|'/build'|'$APP_DIR'|g"
    sed -i "s@\"/cache\"@\"$INSTALL_DIR/cache\"@g" "$ML_DIR"/immich_ml/config.py
    [[ ! -f "$GEO_DIR/countryInfo.txt" ]] && curl_with_retry "https://download.geonames.org/export/dump/countryInfo.txt" "$GEO_DIR/countryInfo.txt"
    ln -s "${UPLOAD_DIR:-/opt/immich/upload}" "$APP_DIR"/upload
    ln -s "${UPLOAD_DIR:-/opt/immich/upload}" "$ML_DIR"/upload
    ln -sfn "$GEO_DIR" "$APP_DIR/geodata"
    [[ ! -f /usr/bin/immich ]] && ln -sf "$APP_DIR"/cli/bin/immich /usr/bin/immich
    [[ ! -f /usr/bin/immich-admin ]] && ln -sf "$APP_DIR"/bin/immich-admin /usr/bin/immich-admin

    if ! grep -q '^DB_HOSTNAME=' "$INSTALL_DIR"/.env; then
      sed -i '/^DB_DATABASE_NAME/a DB_HOSTNAME=127.0.0.1' "$INSTALL_DIR"/.env
    fi
    if ! grep -q 'HELMET_FILE' "$INSTALL_DIR"/.env; then
      sed -i -e '$a\' "$INSTALL_DIR"/.env
      echo "IMMICH_HELMET_FILE=true" >>"$INSTALL_DIR"/.env
    fi
    if ! grep -q 'MODEL_REVISION' "$INSTALL_DIR"/.env; then
      sed -i -e '$a\' "$INSTALL_DIR"/.env
      echo "MACHINE_LEARNING_MODEL_REVISION=v2" >>"$INSTALL_DIR"/.env
    fi

    if grep -q 'ExecStart=/usr/bin/node' /etc/systemd/system/immich-web.service; then
      sed -i '/^EnvironmentFile=/d' /etc/systemd/system/immich-web.service
      sed -i "s|^ExecStart=.*|ExecStart=${APP_DIR}/bin/start.sh|" /etc/systemd/system/immich-web.service
      systemctl daemon-reload
    fi
    if grep -q "^ExecStart=${INSTALL_DIR}/ml_start.sh" /etc/systemd/system/immich-ml.service; then
      sed -i "s|^ExecStart=.*|ExecStart=${ML_DIR}/ml_start.sh|" /etc/systemd/system/immich-ml.service
      systemctl daemon-reload
    fi

    # MickLesk temporary patch for HEIC thumbnail gen
    MEDIA_REPO_JS="/opt/immich/app/dist/repositories/media.repository.js"
    if grep -qF "(0, sharp_1.default)(input).metadata()" "$MEDIA_REPO_JS" 2>/dev/null; then
      msg_info "Patching media.repository.js"
      sed -i '0,/(0, sharp_1\.default)(input)\.metadata()/s//(0, sharp_1.default)(input, { unlimited: true, limitInputPixels: false }).metadata()/' "$MEDIA_REPO_JS"
      msg_ok "Patched media.repository.js"
    fi

    # chown excluding upload dir contents (may be a mount with restricted permissions)
    chown immich:immich "$INSTALL_DIR"
    find "$INSTALL_DIR" -maxdepth 1 -mindepth 1 ! -name upload -exec chown -R immich:immich {} +
    chown immich:immich "${UPLOAD_DIR:-$INSTALL_DIR/upload}" 2>/dev/null || true
    if [[ "${MAINT_MODE:-0}" == 1 ]]; then
      msg_info "Disabling Maintenance Mode"
      cd /opt/immich/app/bin
      $STD ./immich-admin disable-maintenance-mode || true
      unset MAINT_MODE
      $STD cd -
      msg_ok "Disabled Maintenance Mode"
    fi
    # A crash loop before the update leaves the units rate-limited, and restart would refuse.
    systemctl reset-failed immich-ml immich-web 2>/dev/null || true
    if [[ "${ML_FAILED:-0}" == 1 ]]; then
      systemctl restart immich-web || true
      [[ -f /etc/systemd/system/immich-proxy.service ]] && systemctl restart immich-proxy
      echo "$PREV_IMMICH" >~/.immich
      msg_error "Immich runs, but without machine learning (see the uv output above). Run update again to retry."
      exit 1
    fi
    systemctl restart immich-ml immich-web
    [[ -f /etc/systemd/system/immich-proxy.service ]] && systemctl restart immich-proxy
    # Record the patch only after the new services have started.
    printf '%s\n' "$IMMICH_PATCH_SHA256" >~/.immich_patch_sha256
    msg_ok "Updated successfully!"
  fi
  exit
}

# Immich ships the custom photo-processing libraries (libjxl, jpegli, libheif,
# libraw, ImageMagick, libvips) prebuilt in its own OCI base image; the release's
# Dockerfile pins it. fetch_prebuilt_libs downloads and unpacks it while Immich
# still runs, so a failure leaves the install as it was. install_prebuilt_libs
# copies it into /usr/local once the services are stopped.
function fetch_prebuilt_libs() {
  PREBUILT_BUNDLE=""
  BASE_REF="$(curl -fsSL "https://raw.githubusercontent.com/immich-app/immich/${RELEASE}/server/Dockerfile" | awk '/^FROM ghcr.io\/immich-app\/base-server-dev/ {print $2; exit}')" || true
  if [[ -z "$BASE_REF" ]]; then
    msg_error "Could not read the base image from Immich ${RELEASE}'s Dockerfile. Immich was not updated."
    exit 115
  fi
  [[ "$(cat ~/.immich_base_image 2>/dev/null)" == "$BASE_REF" ]] && return 0
  msg_info "Fetching prebuilt image-processing libraries"
  # skopeo refuses a reference with both a tag and a digest; the digest is the pin.
  local image="$BASE_REF"
  [[ "$BASE_REF" == *@sha256:* ]] && image="ghcr.io/immich-app/base-server-dev@${BASE_REF#*@}"
  if ! { command -v skopeo && command -v umoci; } >/dev/null 2>&1 &&
    ! $STD apt install -y --no-install-recommends skopeo umoci; then
    msg_error "Could not install skopeo and umoci, which Immich needs for its image-processing libraries. Immich was not updated."
    exit 105
  fi
  local oci_dir
  oci_dir="$(mktemp -d)"
  PREBUILT_BUNDLE="$(mktemp -d)"
  if ! $STD skopeo copy --retry-times 3 --override-os linux --override-arch "$(arch_resolve amd64 arm64)" "docker://${image}" "oci:${oci_dir}:img"; then
    rm -rf "$oci_dir" "$PREBUILT_BUNDLE"
    msg_error "Could not download Immich's base image (${image}). Immich was not updated."
    exit 115
  fi
  if ! $STD umoci unpack --rootless --image "${oci_dir}:img" "$PREBUILT_BUNDLE"; then
    rm -rf "$oci_dir" "$PREBUILT_BUNDLE"
    msg_error "Could not unpack Immich's base image. Check for Proxmox VE 9.1 or newer on the host. Immich was not updated."
    exit 105
  fi
  rm -rf "$oci_dir"
  msg_ok "Fetched prebuilt image-processing libraries"
}

function install_prebuilt_libs() {
  [[ -n "${PREBUILT_BUNDLE:-}" ]] || return 0
  msg_info "Installing prebuilt image-processing libraries"
  # The libraries, headers and ImageMagick data, without the node runtime, global
  # node modules and ffmpeg of the node base image: this script provides those.
  tar -C "${PREBUILT_BUNDLE}/rootfs/usr/local" \
    --exclude=./bin/node --exclude=./bin/npm --exclude=./bin/npx --exclude=./bin/corepack \
    --exclude=./bin/ffmpeg --exclude=./bin/ffprobe \
    --exclude=./lib/node_modules --exclude=./include/node \
    -cf - . | tar -C /usr/local -xf -
  rm -rf "$PREBUILT_BUNDLE"
  ldconfig /usr/local/lib
  if ! vips --version >/dev/null 2>&1 || ! pkg-config --exists vips; then
    msg_error "The prebuilt libvips from ${BASE_REF} does not work in this container."
    exit 1
  fi
  echo "$BASE_REF" >~/.immich_base_image
  # Leftovers of the libraries this script used to compile.
  rm -rf /opt/staging/base-images /opt/staging/image-source ~/.immich_library_revisions
  msg_ok "Installed prebuilt image-processing libraries"
}

export IMMICH_SSHFS=0
SSHFS_CONFIGURE=0
# Set the native FUSE default before the installation menu.
if command -v pveversion >/dev/null 2>&1 && prompt_confirm "Enable SSHFS support for external libraries?" "n"; then
  var_fuse="yes"
  export IMMICH_SSHFS=1
fi

start
# Settings loaded by the host menu can override var_appversion and FUSE.
immich_check_release "$RELEASE" || exit 1
if command -v pveversion >/dev/null 2>&1 && [[ "${CT_TYPE:-1}" == "1" && "${ENABLE_NESTING:-1}" != "1" ]]; then
  msg_warn "Nesting is required for Redis user namespacing in an unprivileged Immich LXC"
  if ! MODE= mode= prompt_confirm "Enable nesting and continue?" "n"; then
    msg_error "Installation aborted before container creation"
    exit 1
  fi
  ENABLE_NESTING=1
  var_nesting=1
fi
if [[ "$IMMICH_SSHFS" == "1" ]]; then
  if [[ "${ENABLE_FUSE:-no}" != "yes" ]]; then
    msg_warn "SSHFS support skipped because FUSE is disabled in the selected container settings"
    export IMMICH_SSHFS=0
  elif MODE= mode= prompt_confirm "Configure SSHFS connection now? (No: prepare only)" "n"; then
    MODE= mode= immich_sshfs_prepare || exit 1
    SSHFS_CONFIGURE=1
  fi
fi
build_container
if [[ "$SSHFS_CONFIGURE" == "1" ]]; then
  immich_sshfs_finish || msg_warn "SSHFS setup incomplete; see the SSHFS section in the installer README"
elif [[ "$IMMICH_SSHFS" == "1" ]]; then
  msg_ok "SSHFS support ready; run update inside the Immich LXC and select Configure SSHFS"
fi
description

msg_ok "Completed successfully!\n"
echo -e "${CREATING}${GN}${APP} setup has been successfully initialized!${CL}"
echo -e "${INFO}${YW}Access it using the following URL:${CL}"
echo -e "${GATEWAY}${BGN}http://${IP}:2283${CL}"
