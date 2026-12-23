#!/usr/bin/env bash
# Native Immich PostgreSQL access for a single companion LXC.
set -euo pipefail

private_ipv4() {
  local octet
  [[ $1 =~ ^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)[0-9.]+$ &&
    $1 =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || return 1
  for octet in ${1//./ }; do
    ((10#$octet <= 255)) || return 1
  done
}

# Runs in Immich. Append after existing policy, never ahead of a reject rule.
immich_access() {
  local ip=$1 action=$2 token=$3 db user port hba rule backup
  local env_file=/opt/immich/.env
  private_ipv4 "$ip" && [[ $token =~ ^[a-f0-9-]+$ ]] || return 1
  systemctl is-active --quiet immich-web
  local address
  address=$(ip -4 -o addr show dev eth0 | awk -F '[ /]+' 'NR == 1 {print $4}')
  private_ipv4 "$address" && grep -Fxq -e DB_HOSTNAME=127.0.0.1 -e DB_HOSTNAME=localhost \
    -e "DB_HOSTNAME=$address" "$env_file" || {
    echo "Expected a native Immich LXC with local PostgreSQL." >&2
    return 1
  }
  db=$(sed -n 's/^DB_DATABASE_NAME=//p' "$env_file")
  user=$(sed -n 's/^DB_USERNAME=//p' "$env_file")
  port=$(sed -n 's/^DB_PORT=//p' "$env_file")
  port=${port:-5432}
  [[ $db =~ ^[a-zA-Z0-9_.-]+$ && $user =~ ^[a-zA-Z0-9_.-]+$ && $port =~ ^[0-9]{1,5}$ ]] || return 1
  local -a pg=(runuser -u postgres -- psql -XqAt -v ON_ERROR_STOP=1 -p "$port" -d "$db")
  exec 9>/run/immich-companion-hba.lock
  flock -w 10 9
  hba=$("${pg[@]}" -c 'SHOW hba_file')
  hba=$(realpath -e "$hba")
  rule="host \"$db\" \"$user\" $ip/32 scram-sha-256 # immich-access-$token"
  if [[ $action == remove ]]; then
    grep -Fxq "$rule" "$hba" || return 0
  else
    if [[ $("${pg[@]}" -c "SELECT 1 FROM pg_hba_file_rules
      WHERE type='host' AND database=ARRAY['$db'] AND user_name=ARRAY['$user']
      AND address='$ip' AND netmask='255.255.255.255' AND auth_method='scram-sha-256' LIMIT 1") == 1 ]]; then
      echo "Existing PostgreSQL rule for $ip/32."
      return 0
    fi
    [[ $("${pg[@]}" -c 'SELECT count(*) FROM pg_hba_file_rules WHERE error IS NOT NULL') == 0 ]] || {
      echo "Resolve existing pg_hba.conf errors first." >&2
      return 1
    }
  fi

  backup=$(mktemp "$hba.XXXXXX")
  cp -p "$hba" "$backup"
  trap 'mv -f "$backup" "$hba"; "${pg[@]}" -c "SELECT pg_reload_conf()" >/dev/null' EXIT
  if [[ $action == remove ]]; then
    sed -i "/ # immich-access-$token\$/d" "$hba"
  else
    printf '\n%s\n' "$rule" >> "$hba"
  fi
  [[ $("${pg[@]}" -c 'SELECT pg_reload_conf() WHERE NOT EXISTS (SELECT FROM pg_hba_file_rules WHERE error IS NOT NULL)') == t ]] || exit 1
  trap - EXIT
  rm -f "$backup"
  echo "PostgreSQL access: $action $ip/32 ($db, $user)."
}

# Run inside the new LXC. Only the selected database settings arrive on stdin.
import_connection() {
  set +x
  local app=$3 env_file url user_host
  local config=/var/lib/immich-reversegeo/config/settings.json
  local tmp key line
  if [[ $app == immich-tools ]]; then
    env_file=/opt/immich-tools_data/.env
    url="http://127.0.0.1:8001/api/health"
    user_host=DB_HOST
  else
    env_file=/etc/immich-reversegeo/service.env
    url="http://$2:8080"
    user_host=DB_HOSTNAME
  fi
  exec 9>"/run/$app.lock"
  flock -n 9 || return 1
  if [[ ! -f $env_file || -L $env_file ]] || grep -Eq '^(DB_HOST|DB_HOSTNAME|DB_USERNAME|DB_PASSWORD|DATABASE_URL|IMMICH_URL)=.' "$env_file"; then
    echo "Database configuration already exists. Review $env_file manually." >&2
    return 1
  fi
  tmp=$(mktemp "/etc/$app-db.XXXXXX")
  trap "rm -f -- '$tmp'" EXIT
  sed -E '/^(# )?DB_(HOST|HOSTNAME|PORT|USERNAME|PASSWORD|DATABASE_NAME)=/d' "$env_file" > "$tmp"
  printf '%s=%s\n' "$user_host" "$1" >> "$tmp"
  if [[ $app == immich-tools ]]; then
    sed -i "s|^IMMICH_URL=$|IMMICH_URL=http://$1:2283|" "$tmp"
  fi
  while IFS= read -r line; do
    case "$line" in
      DB_USERNAME=* | DB_PASSWORD=* | DB_DATABASE_NAME=* | DB_PORT=*) printf '%s\n' "$line" >> "$tmp" ;;
      END) break ;;
      *) return 1 ;;
    esac
  done
  [[ "$line" == END ]] || return 1
  grep -q '^DB_PORT=' "$tmp" || echo 'DB_PORT=5432' >> "$tmp"
  for key in DB_USERNAME DB_PASSWORD DB_DATABASE_NAME DB_PORT; do
    [[ $(grep -c "^$key=" "$tmp") == 1 ]] || return 1
  done

  if ! command -v psql >/dev/null; then
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends postgresql-client
  fi
  # Let systemd parse the file exactly as it will for the service.
  local error
  if ! error=$(systemd-run --quiet --wait --pipe --collect --expand-environment=no \
    -p "User=$app" -p "EnvironmentFile=$tmp" \
    bash -ec '
      : "${DB_USERNAME:?}" "${DB_DATABASE_NAME:?}" "${DB_PASSWORD:?}"
      [[ "$DB_PORT" =~ ^[0-9]{1,5}$ && "$DB_DATABASE_NAME" =~ ^[a-zA-Z0-9_.-]+$ ]]
      export PGPASSWORD="$DB_PASSWORD" PGCONNECT_TIMEOUT=5
      exec psql -Xqw -h "${DB_HOSTNAME:-$DB_HOST}" -p "$DB_PORT" -U "$DB_USERNAME" -d "$DB_DATABASE_NAME" \
        -c "SELECT 1 FROM public.asset a JOIN public.asset_exif e ON e.\"assetId\" = a.id LIMIT 0"
    ' 2>&1 >/dev/null); then
    if [[ $error == *"no pg_hba.conf entry"* ]]; then
      echo "PostgreSQL has no matching client rule." >&2
      return 42
    fi
    printf '%s\n' "$error" >&2
    return 1
  fi

  if [[ $app == immich-reversegeo ]]; then
    # A fresh v0.1.0 instance schedules processing by default.
    if [[ ! -e "$config" ]]; then
      runuser -u immich-reversegeo -- bash -c 'set -C; echo "{\"schedule\":{\"enabled\":false}}" > "$1"' _ "$config"
    fi
    runuser -u immich-reversegeo -- jq -e '.schedule.enabled == false' "$config" >/dev/null || {
      echo "Disable Schedule in ReverseGeo before connecting." >&2
      return 1
    }
  fi

  cp -p "$env_file" "$tmp.original"
  if ! mv -T "$tmp" "$env_file"; then
    rm -f "$tmp.original"
    return 1
  fi
  local response expected=200
  if [[ $app == immich-reversegeo ]] && grep -Eq '^[[:space:]]*REVERSEGEO_AUTH_' "$env_file" &&
    ! grep -Eiq '^REVERSEGEO_AUTH_ENABLED=false$' "$env_file"; then
    expected=401
  fi
  if systemctl restart "$app" && response=$(curl --noproxy '*' -s --max-time 3 --retry 10 \
    --retry-connrefused --retry-delay 1 --retry-max-time 30 "$url" -o /dev/null -w '%{http_code}:%header{www-authenticate}') &&
    { [[ $app == immich-tools && $response == [23]??:* ]] ||
      [[ $app == immich-reversegeo && $expected == 200 && $response == 200:* ]] ||
      [[ $expected == 401 && $response == '401:Basic realm="ReverseGeo"'* ]]; } &&
    systemctl is-active --quiet "$app"; then
    rm -f "$tmp.original"
  else
    mv -T "$tmp.original" "$env_file"
    systemctl restart "$app"
    return 1
  fi
}

# The host streams credentials directly between pct processes.
connect_client() {
  { pct exec "$source_id" -- grep -E '^DB_(USERNAME|PASSWORD|DATABASE_NAME|PORT)=' /opt/immich/.env && echo END; } |
    pct exec "$client_id" -- bash -euo pipefail -c "$(declare -f import_connection)
      import_connection \"\$@\"" _ "$db_host" "$client_ip" "$app"
}

change_access() {
  pct exec "$source_id" -- bash -euo pipefail -c "$(declare -f private_ipv4 immich_access)
    immich_access \"\$@\"" _ "$client_ip" "$1" "$token"
}

lxc_ipv4() {
  pct exec "$1" -- ip -4 -o addr show dev eth0 | awk -F '[ /]+' 'NR == 1 {print $4}'
}

if [[ ${1:-} == --allow ]]; then
  immich_access "$2" add "$(cat /proc/sys/kernel/random/uuid)"
  exit 0
fi

app=$1
client_id=$2
origin=${3:-https://raw.githubusercontent.com/Tooelite/proxmox-lxc-installers/main}
[[ $app == immich-tools || $app == immich-reversegeo ]] && [[ $client_id =~ ^[1-9][0-9]{2,8}$ ]] || exit 1
client_ip=$(lxc_ipv4 "$client_id")
private_ipv4 "$client_ip" || { echo "A private client IPv4 on eth0 is required."; exit 1; }
pct exec "$client_id" -- systemctl is-active --quiet "$app"

defer_setup() {
  echo "Database setup incomplete. To retry on the PVE host:"
  printf 'curl -fsSL %q -o /root/immich-db.sh && bash /root/immich-db.sh %s %s\n' \
    "${origin%/}/misc/immich-db.sh" "$app" "$client_id"
  echo "Alternatively, to allow only $client_ip/32 in the Immich LXC, run there:"
  printf 'curl -fsSL %q -o /root/immich-db.sh && bash /root/immich-db.sh --allow %s\n' \
    "${origin%/}/misc/immich-db.sh" "$client_ip"
  echo "Then configure the client as described in docs/$app/README.md."
}
trap defer_setup EXIT
echo "An existing Immich instance is required. Leave the ID blank to configure later."
[[ -t 0 && ${4:-} != unattended ]] || exit 0
read -r -t 60 -p "Immich LXC ID on this node: " source_id || exit 0
[[ -n $source_id ]] || exit 0
if [[ ! $source_id =~ ^[1-9][0-9]{2,8}$ || $source_id == "$client_id" ]] ||
  ! pct exec "$source_id" -- systemctl is-active --quiet immich-web; then
  echo "Expected a running native Immich LXC on this node." >&2
  exit 1
fi
db_host=$(lxc_ipv4 "$source_id")
if ! private_ipv4 "$db_host" ||
  ! pct exec "$source_id" -- grep -Fxq -e DB_HOSTNAME=127.0.0.1 -e DB_HOSTNAME=localhost \
    -e "DB_HOSTNAME=$db_host" /opt/immich/.env; then
  echo "Expected local PostgreSQL and a private IPv4 address on the Immich LXC." >&2
  exit 1
fi

echo "Immich CT $source_id ($db_host) -> $app CT $client_id ($client_ip)"
echo "The existing Immich account may have superuser rights. Restrict UI access first."
if [[ $app == immich-reversegeo ]]; then
  echo "ReverseGeo web access follows the configured login setting. Automatic processing will start disabled."
fi
read -r -t 60 -p "Use these credentials and add a SCRAM rule for $client_ip/32 if needed? [y/N] " answer || exit 0
[[ $answer == [yY] ]] || exit 0

if connect_client; then
  echo "Existing database access verified."
else
  status=$?
  [[ $status == 42 ]] || exit "$status"
  token=$(cat /proc/sys/kernel/random/uuid)
  change_access add
  trap 'change_access remove || echo "Check pg_hba.conf on CT $source_id for immich-access-$token." >&2; defer_setup' EXIT
  connect_client
fi
trap - EXIT
echo "PostgreSQL connection verified and saved."
