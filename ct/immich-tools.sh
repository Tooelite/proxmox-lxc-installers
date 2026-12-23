#!/usr/bin/env bash
# Derived from Community Scripts' Immich Power Tools addon and Vane CT script.
# Copyright (c) 2021-2026 community-scripts ORG
# Author: MickLesk (CanbiZ)
# License: MIT | https://github.com/community-scripts/ProxmoxVE/raw/main/LICENSE
# Source: https://github.com/immich-power-tools/immich-power-tools

INSTALLER_FORK="https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main"
export COMMUNITY_SCRIPTS_URL="${COMMUNITY_SCRIPTS_URL:-$INSTALLER_FORK}"
# Migrate previous fork URLs and upstream main while preserving custom origins.
case "${COMMUNITY_SCRIPTS_URL%/}" in
  https://raw.githubusercontent.com/Tooelite/immich-lxc-installers/main|https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main)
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

APP="immich-tools"
var_tags="${var_tags:-photos}"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-4096}"
var_disk="${var_disk:-12}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_unprivileged="${var_unprivileged:-1}"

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

immich_check_fork || exit 1

function update_script() {
  header_info
  check_container_storage
  check_container_resources

  if [[ ! -d /opt/immich-tools ]]; then
    msg_error "No ${APP} Installation Found!"
    exit 1
  fi

  if check_for_gh_release "immich-tools" "immich-power-tools/immich-power-tools"; then
    MEM_MB=$(awk '/MemTotal/ {printf "%.0f", $2/1024}' /proc/meminfo)
    if ((MEM_MB < 4096)); then
      msg_error "At least 4096 MB RAM is required to build Immich Power Tools."
      exit 1
    fi

    NODE_VERSION="24" NODE_MODULE="bun" setup_nodejs
    # Build outside the active installation so a failed build leaves it intact.
    CLEAN_INSTALL=1 fetch_and_deploy_gh_release "immich-tools" "immich-power-tools/immich-power-tools" "tarball" "$CHECK_UPDATE_RELEASE" "/opt/immich-tools.new"

    msg_info "Building Immich Power Tools"
    cd /opt/immich-tools.new || exit 1
    $STD bun install --frozen-lockfile
    VERSION="$(cat ~/.immich-tools)" NEXT_TELEMETRY_DISABLED=1 $STD npm run build
    cp -r public .next/standalone/
    cp -r .next/static .next/standalone/.next/
    mkdir -p .next/standalone/src/db
    cp -r src/db/migrations .next/standalone/src/db/
    cp -r node_modules/@libsql node_modules/libsql .next/standalone/node_modules/
    rm -rf node_modules .next/cache
    $STD bun pm cache rm
    chown -R immich-tools:immich-tools .next/standalone
    msg_ok "Built Immich Power Tools"

    cd /opt || exit 1
    msg_info "Updating Service"
    systemctl stop immich-tools
    rm -rf /opt/immich-tools.old
    mv /opt/immich-tools /opt/immich-tools.old
    mv /opt/immich-tools.new /opt/immich-tools
    systemctl start immich-tools
    msg_ok "Updated Immich Power Tools"
  else
    local check_rc=$?
    if ((check_rc != 1)); then
      msg_error "Immich Tools release check failed; update aborted"
      exit "$check_rc"
    fi
  fi
  exit 0
}

start
if ((RAM_SIZE < 4096)); then
  msg_error "At least 4096 MB RAM is required to build Immich Power Tools."
  exit 1
fi
build_container
description

msg_ok "Completed successfully!\n"
echo -e "${CREATING}${GN}${APP} setup has been successfully initialized!${CL}"
if command -v pveversion >/dev/null; then
  db_mode=interactive
  if is_unattended; then db_mode=unattended; fi
  if db_setup=$(_cs_fetch_text "misc/immich-db.sh") && [[ -n $db_setup ]]; then
    bash -c "$db_setup" immich-db "$APP" "$CTID" "$COMMUNITY_SCRIPTS_URL" "$db_mode" ||
      msg_warn "Check the database setup instructions in docs/$APP/README.md."
  else
    msg_warn "Could not load database setup. See docs/$APP/README.md."
  fi
fi
echo -e "${GATEWAY}${BGN}http://${IP}:8001${CL}"
