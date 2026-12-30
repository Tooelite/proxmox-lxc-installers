#!/usr/bin/env bash
# Copyright (c) 2021-2026 community-scripts ORG
# Author: vhsdream
# License: MIT | https://github.com/community-scripts/ProxmoxVE/raw/main/LICENSE
# Source: https://codeberg.org/gelbphoenix/autocaliweb

INSTALLER_FORK="https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main"
export COMMUNITY_SCRIPTS_URL="${COMMUNITY_SCRIPTS_URL:-$INSTALLER_FORK}"
# Pin the upstream Core (including misc/update.sh); advance only during manual maintenance.
export COMMUNITY_SCRIPTS_CORE_URL="https://raw.githubusercontent.com/community-scripts/core/12d3081e45f10ab2cf0d257d16c3e1c6ec0d3854"
# Do not let an unversioned local Core checkout override the pin.
unset COMMUNITY_SCRIPTS_CORE_DIR COMMUNITY_SCRIPTS_DIR
_cs_boot="$(curl -fsSL "${COMMUNITY_SCRIPTS_CORE_URL}/core/build.func")" || exit 1
[[ -n "$_cs_boot" ]] || exit 1
source <(printf '%s\n' "$_cs_boot") || exit 1
unset _cs_boot

APP="autocaliweb"
ACW_RELEASE="v0.12.13"
var_tags="${var_tags:-ebooks}"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-2048}"
var_disk="${var_disk:-6}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_arm64="${var_arm64:-no}"
var_unprivileged="${var_unprivileged:-1}"

header_info "$APP"
variables
color
catch_errors

msg_warn "$(_cs_scripts_ref_line)"
# Compare the fork with its parent before running the native installer or updater.
autocaliweb_check_fork() {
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

autocaliweb_check_fork || exit 1

# v0.12.13 reads /config/app.db directly in cover_enforcer.py, even with
# ACW_CONFIG_DIR set. Give only the detector the native directory (including
# SQLite sidecars), without replacing its unit or local SSHFS dependencies.
autocaliweb_detector_config() {
  local unit=metadata-change-detector.service config=/etc/autocaliweb
  local dropin="/etc/systemd/system/$unit.d/80-acw-config.conf"
  local bind="BindPaths=$config:/config" definition
  if [[ "$(systemctl show --property=LoadState --value "$unit")" == not-found ]]; then
    return 0
  fi
  definition="$(systemctl cat "$unit")" || return 1
  if grep -Fxq "$bind" <<<"$definition"; then
    return 0
  fi
  if [[ -e "$dropin" || -L "$dropin" ]]; then
    msg_error "Unexpected detector configuration at $dropin. Refusing to overwrite it."
    return 1
  fi
  # Test the mount in this LXC before changing the running service.
  if ! systemd-run --quiet --wait --pipe --collect -p User=acw -p "$bind" \
    /bin/sh -c 'test -r /config/app.db && test -s /config/app.db && test /config/app.db -ef "$1"' sh "$config/app.db"; then
    msg_error "Cannot expose $config/app.db to the metadata detector in this LXC."
    return 1
  fi
  mkdir -p "${dropin%/*}" || return 1
  (set -C; printf '[Service]\n%s\n' "$bind" >"$dropin") || return 1
  if ! systemctl daemon-reload || ! systemctl try-restart "$unit"; then
    rm -f -- "$dropin"
    systemctl daemon-reload
    msg_error "Detector migration failed. Check $unit and retry update."
    return 1
  fi
}

function update_script() {
  header_info
  check_container_storage
  check_container_resources

  # Only this release has an approved patch. Never replace ACW with Codeberg latest.
  if [[ ! -f /opt/autocaliweb/ACW_RELEASE || $(</opt/autocaliweb/ACW_RELEASE) != "$ACW_RELEASE" ]]; then
    msg_error "Expected a native AutoCaliWeb $ACW_RELEASE installation. No changes made."
    exit 1
  fi

  # The metadata tools can change independently of the ACW release.
  local installer
  if ! installer="$(_cs_fetch_text "misc/autocaliweb/install.sh")" || [[ -z "$installer" ]]; then
    msg_error "Could not load the AutoCaliWeb metadata installer"
    exit 1
  fi
  bash -c "$installer" autocaliweb apply || exit 1
  autocaliweb_detector_config || exit 1
  msg_ok "AutoCaliWeb $ACW_RELEASE and metadata tools are up to date"
  exit 0
}

start
build_container
description

msg_ok "Completed successfully!\n"
echo -e "${CREATING}${GN}${APP} setup has been successfully initialized!${CL}"
echo -e "${INFO}${YW}Access it using the following URL:${CL}"
echo -e "${GATEWAY}${BGN}http://${IP}:8083${CL}"
