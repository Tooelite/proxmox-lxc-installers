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
  # The CT script and addon archive are fetched separately. An older archive
  # can report success without correcting the detector. Check for the native
  # lookup before reporting success. configure_detector() checks both calls.
  if ! grep -Fq 'os.environ.get("ACW_CONFIG_DIR", "/etc/autocaliweb")' /opt/autocaliweb/scripts/cover_enforcer.py; then
    msg_error "Native detector fix missing from the downloaded archive. Retry update."
    exit 1
  fi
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
