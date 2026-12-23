#!/usr/bin/env bash
# Derived from the Immich Tools CT script and Community Scripts.
# Copyright (c) 2021-2026 community-scripts ORG
# Author: MickLesk (CanbiZ)
# License: MIT | https://github.com/community-scripts/ProxmoxVE/raw/main/LICENSE
# Source: https://github.com/immich-reversegeo/immich-reversegeo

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

APP="immich-reversegeo"
var_tags="${var_tags:-photos}"
var_cpu="${var_cpu:-2}"
var_ram="${var_ram:-2048}"
var_disk="${var_disk:-16}"
var_os="${var_os:-debian}"
var_version="${var_version:-13}"
var_unprivileged="${var_unprivileged:-1}"

# ReverseGeo is fork-only. Keep Core's header_info but supply the banner locally.
get_header() {
  cat <<'BANNER'
    ____                                ______
   / __ \___ _   _____  ______________ / ____/__  ____
  / /_/ / _ \ | / / _ \/ ___/ ___/ _ \/ / __/ _ \/ __ \
 / _, _/  __/ |/ /  __/ /  (__  )  __/ /_/ /  __/ /_/ /
/_/ |_|\___/|___/\___/_/  /____/\___/\____/\___/\____/
                                           for Immich
BANNER
}

header_info "$APP"
variables
color
catch_errors

msg_warn "Disable built-in Reverse Geocoding in the Immich instance before proceeding."
echo "Immich → Administration → Settings → Map & GPS Settings → Reverse Geocoding"
echo "Immich and ReverseGeo can otherwise overwrite each other's location names."
if ! prompt_confirm "Have you disabled built-in Reverse Geocoding in Immich?" "n"; then
  msg_warn "Cancelled. Disable the Immich setting and rerun from an interactive console."
  exit 1
fi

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

# The hook lives outside the runtime directories exchanged during updates.
reversegeo_hook_current() {
  local lib=/usr/local/lib/immich-reversegeo/ReverseGeoAuth.dll
  local drop=/etc/systemd/system/immich-reversegeo.service.d/auth.conf
  [[ -f $lib && -f $drop ]] &&
    printf '%s  %s\n' "$1" "$lib" | sha256sum --check --status &&
    grep -Fxq "Environment=DOTNET_STARTUP_HOOKS=$lib" "$drop"
}

# Feed setup via stdin, including across pct exec. Never put secrets in argv.
reversegeo_input() (
  set +x
  local choice user password repeat options=Y/n
  if [[ $1 == preserve ]]; then
    echo preserve
    exit 0
  fi
  echo "Basic Auth requires an encrypted connection to protect credentials in transit." >&2
  if [[ $1 == upgrade ]]; then
    options=y/N
  fi
  read -r -p "Protect the ReverseGeo web interface? [$options] " choice </dev/tty || exit 1
  if [[ $1 == upgrade && -z $choice ]]; then
    choice=n
  fi
  case ${choice,,} in
    n|no) echo false; exit 0 ;;
    y|yes|'') ;;
    *) exit 1 ;;
  esac
  read -r -p "Username [admin]: " user </dev/tty || exit 1
  user=${user:-admin}
  [[ $user =~ ^[a-zA-Z0-9._-]{1,64}$ ]] || { echo "Invalid username." >&2; exit 1; }
  while true; do
    IFS= read -rs -p "Password: " password </dev/tty || exit 1
    echo >&2
    IFS= read -rs -p "Confirm password: " repeat </dev/tty || exit 1
    echo >&2
    if [[ -n $password && $password == "$repeat" ]]; then
      break
    fi
    echo "Empty or mismatched password. Try again, or press Ctrl+C to cancel." >&2
  done
  printf 'true\n%s\n%s\n' "$user" "$password"
)

reversegeo_setup() {
  set +x
  local origin=$1 digest=$2 app=immich-reversegeo mode user hash tmp
  local env=/etc/$app/service.env lib=/usr/local/lib/$app/ReverseGeoAuth.dll
  local drop=/etc/systemd/system/$app.service.d/auth.conf
  [[ -f $env && ! -L $env && -s $env ]]
  if grep -Eq '^[[:space:]]*DOTNET_STARTUP_HOOKS=' "$env"; then
    echo "Remove the conflicting DOTNET_STARTUP_HOOKS override from service.env." >&2
    exit 1
  fi
  IFS= read -r mode
  install -d -m 0755 "${lib%/*}" "${drop%/*}"
  tmp=$(mktemp "${lib%/*}/.auth.XXXXXX")
  trap 'rm -f -- "$tmp"' EXIT
  curl -fsSL --retry 3 "${origin%/}/misc/$app/ReverseGeoAuth.dll" -o "$tmp"
  printf '%s  %s\n' "$digest" "$tmp" | sha256sum --check --status
  chmod 0644 "$tmp"
  mv -T "$tmp" "$lib"
  if [[ $mode != preserve ]]; then
    # Initialize once. Never replace even partial or disabled auth settings.
    if grep -Eq '^[[:space:]]*REVERSEGEO_AUTH_' "$env"; then
      echo "Existing auth configuration found. Refusing to replace it." >&2
      exit 1
    else
      [[ $? == 1 ]]
    fi
    tmp=$(mktemp "${env%/*}/.auth.XXXXXX")
    cat "$env" >"$tmp"
    case $mode in
      true)
        IFS= read -r user
        [[ $user =~ ^[a-zA-Z0-9._-]{1,64}$ ]]
        hash=$(dotnet exec --runtimeconfig "/opt/$app/ImmichReverseGeo.Web.runtimeconfig.json" "$lib")
        [[ $hash =~ ^[A-F0-9]{96}$ ]]
        printf '\nREVERSEGEO_AUTH_ENABLED=true\nREVERSEGEO_AUTH_USER=%s\nREVERSEGEO_AUTH_HASH=%s\n' "$user" "$hash" >>"$tmp"
        ;;
      false) printf '\nREVERSEGEO_AUTH_ENABLED=false\n' >>"$tmp" ;;
      *) exit 1 ;;
    esac
    mv -T "$tmp" "$env"
  fi
  tmp=$(mktemp "${drop%/*}/.auth.XXXXXX")
  printf '[Service]\nEnvironment=DOTNET_STARTUP_HOOKS=%s\n' "$lib" >"$tmp"
  chmod 0644 "$tmp"
  mv -T "$tmp" "$drop"
  systemctl daemon-reload

  trap - EXIT
  systemctl enable -q "$app"
  systemctl restart "$app"
}

reversegeo_ready() {
  local env=/etc/immich-reversegeo/service.env response expected=200
  if grep -Eq '^[[:space:]]*REVERSEGEO_AUTH_' "$env" &&
    ! grep -Eiq '^REVERSEGEO_AUTH_ENABLED=false$' "$env"; then
    expected=401
  fi
  response=$(curl --noproxy '*' -s --max-time 3 --retry 10 --retry-connrefused --retry-delay 1 \
    --retry-max-time 30 "$1/" -o /dev/null -w '%{http_code}:%header{www-authenticate}') || return 1
  if [[ $expected == 401 ]]; then
    [[ $response == '401:Basic realm="ReverseGeo"'* ]] || return 1
  else
    [[ $response == 200:* ]] || return 1
  fi
  systemctl is-active --quiet immich-reversegeo
}

auth_digest=a7043922f7671ba1ead50102cd155ae2ee5ce3587461547d7e69124bf998d901

function update_script() {
  header_info
  local dir="/opt/$APP" repo="immich-reversegeo/immich-reversegeo"
  local release=v0.1.0 commit=cfc50af803f35887c575db664628ae72691c9d5f
  # SHA-256 of the web ZIP verified against the upstream release workflow attestation.
  local digest=f38d1643ed342c2145872047d73a94e83899a8cc5944e827b963213b34be312f
  local archive=immich-reversegeo-web.zip current rc=0 url db

  if [[ ! -s "$dir/ImmichReverseGeo.Web.dll" || ! -s "$dir/release-build.json" ]]; then
    msg_error "No complete $APP installation found."
    exit 1
  fi
  exec 9>"/run/$APP.lock"
  flock -n 9 || { msg_error "Another $APP update is running."; exit 1; }

  # Earlier previews installed the data without the production lookup path.
  if [[ ! /app/bundled-data -ef "$dir/bundled-data" ]]; then
    test -s "$dir/bundled-data/iso3166.json"
    mkdir -p /app
    ln -sT "$dir/bundled-data" /app/bundled-data
    msg_warn "Linked bundled geodata. If no upgrade follows, restart $APP once when idle."
  fi

  current=$(jq -er '.version' "$dir/release-build.json")
  if ! dpkg --compare-versions "$current" le "${release#v}"; then
    msg_error "Cannot replace installed version $current with $release."
    exit 1
  fi
  check_for_gh_release "$APP" "$repo" "$release" "only reviewed ReverseGeo packages are enabled" || rc=$?
  if ((rc != 0)); then
    if [[ $rc == 1 && "$current" == "${release#v}" && ! -e "$HOME/.$APP.pending" ]]; then
      if reversegeo_hook_current "$auth_digest"; then
        exit 0
      fi
    else
      msg_error "Release check failed or the installed version differs from the Core record."
      exit 1
    fi
  fi

  # A single HTTP binding, as configured by the installer. Never source service.env as root.
  url=$(sed -n 's/^ASPNETCORE_URLS=//p' "/etc/$APP/service.env")
  url=${url/http:\/\/0.0.0.0:/http:\/\/127.0.0.1:}
  if [[ ! "$url" =~ ^http://(localhost|[0-9.]+):[0-9]+$ ]]; then
    msg_error "Check the running service and its HTTP address in /etc/$APP/service.env."
    exit 1
  fi
  if ! reversegeo_hook_current "$auth_digest"; then
    local mode=upgrade
    if grep -Eq '^[[:space:]]*REVERSEGEO_AUTH_' "/etc/$APP/service.env"; then
      mode=preserve
    fi
    prompt_confirm "Install the web authentication hook and restart idle ReverseGeo?" "n" || exit 1
    reversegeo_input "$mode" | bash -euo pipefail -c "$(declare -f reversegeo_setup)
      reversegeo_setup \"\$@\"" _ "$COMMUNITY_SCRIPTS_URL" "$auth_digest" || exit 1
  fi
  if ! reversegeo_ready "$url"; then
    msg_error "Check the ReverseGeo service and authentication settings."
    exit 1
  fi
  if ((rc == 1)); then
    msg_ok "ReverseGeo web authentication hook installed."
    exit 0
  fi
  check_container_storage
  msg_info "Preparing ReverseGeo $release"
  rm -rf "${dir}.new"
  # Keep the ZIP until its digest is checked, then use Core's prebuild extractor.
  var_appversion="$release" USE_ORIGINAL_FILENAME=true fetch_and_deploy_gh_release \
    "$APP" "$repo" singlefile "$release" "$dir.new" "$archive"
  if ! printf '%s  %s\n' "$digest" "$dir.new/$archive" | sha256sum --check --status; then
    msg_error "Unexpected ReverseGeo ZIP digest. The running service was left in place."
    exit 1
  fi
  mkdir "$dir.new/.unpack"
  _deploy_unpacked_archive "$dir.new/$archive" "$dir.new" "$dir.new/.unpack"
  rm "$dir.new/$archive"
  rmdir "$dir.new/.unpack"
  jq -e --arg version "${release#v}" --arg commit "$commit" \
    '.version == $version and .sourceCommit == $commit' "$dir.new/release-build.json" >/dev/null
  test -s "$dir.new/ImmichReverseGeo.Web.dll"
  test -s "$dir.new/bundled-data/iso3166.json"
  for db in overture-airports.db overture-country-divisions.db; do
    cmp -s <(printf 'SQLite format 3\0') <(head -c 16 "$dir.new/bundled-data/defaults/$db")
  done

  msg_warn "Pause scheduling and wait for any active run to finish."
  if ! prompt_confirm "Is ReverseGeo idle and the database disconnected or verified compatible with $release?" "n"; then
    msg_warn "Update cancelled before stopping ReverseGeo."
    exit 1
  fi

  # Debian 13: exchange both directories in one rename, keeping the previous runtime.
  systemctl stop "$APP"
  if mv -T --exchange "$dir.new" "$dir"; then
    if systemctl start "$APP" && reversegeo_ready "$url"; then
      rm -rf "${dir}.old"
      mv -T "$dir.new" "$dir.old"
      msg_ok "Updated ReverseGeo to $release"
      exit 0
    fi
    msg_warn "Startup failed. Restoring the previous runtime."
    systemctl stop "$APP"
    mv -T --exchange "$dir.new" "$dir"
  else
    msg_warn "Could not switch runtime directories. Restarting the installed version."
  fi
  systemctl reset-failed "$APP" || true
  if systemctl start "$APP" && reversegeo_ready "$url"; then
    msg_error "Update failed. Previous runtime restored."
  else
    msg_error "Previous runtime restored but unavailable. Check journalctl -u $APP."
  fi
  exit 1
}

start
build_container
description

# First start happens only after the access decision, before database setup.
reversegeo_input init | pct exec "$CTID" -- bash -euo pipefail -c "$(declare -f reversegeo_setup reversegeo_ready)
  reversegeo_setup \"\$@\"
  reversegeo_ready \"\$(sed -n 's/^ASPNETCORE_URLS=//p' /etc/immich-reversegeo/service.env)\"" \
  _ "$COMMUNITY_SCRIPTS_URL" "$auth_digest" || { msg_error "ReverseGeo setup failed. Check the LXC service."; exit 1; }
msg_ok "Immich ReverseGeo installation completed."
ui_url=$(pct exec "$CTID" -- sed -n 's/^ASPNETCORE_URLS=//p' /etc/immich-reversegeo/service.env) || ui_url=""
if [[ "$ui_url" == "http://127.0.0.1:8080" ]]; then
  msg_warn "Local access only. No private IPv4 address was available on eth0 during setup."
elif [[ -n "${IP:-}" && "$ui_url" == "http://${IP}:8080" ]]; then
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
  echo -e "${GATEWAY}${BGN}http://${IP}:8080${CL}"
else
  msg_warn "Could not confirm the browser URL. Check ASPNETCORE_URLS in /etc/immich-reversegeo/service.env."
fi
echo "See docs/immich-reversegeo/README.md in the installer repository for setup."
