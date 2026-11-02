#!/bin/sh
# POSIX host controller: Docker/Compose are the only application prerequisites.
set -eu
caller=${DATA_GATEWAY_CALLER_DIR:-$(pwd)}
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
action=${1:-start}
case "$action" in --*) action=start ;; *) [ "$#" -eq 0 ] || shift ;; esac
fail() { echo "$*" >&2; exit 1; }
usage() {
  cat <<'HELP'
Usage: ./gateway.sh configure|start|doctor|stop|status|logs [options]
  --backend sqlite|dameng         Select before starting
  --sqlite-dir /absolute/path     Paired metadata.sqlite/data.sqlite snapshot
  --dameng-config /path/file.json Protected user/password/server/port JSON
  --public-host IP_OR_DOMAIN     Advertised MCP host (IPv4/domain)
  --port PORT                    MCP host port (default 8000)
  --workbench-port PORT           Workbench host port (default 8787)
  --project-name NAME             Independent Compose deployment/state namespace
  --with-workbench | --no-workbench
  --connect                      Doctor: additionally probe the source with SELECT 1
HELP
}
value() { [ -f .env ] && awk -v key="$1" 'index($0,key"=")==1 {print substr($0,length(key)+2);exit}' .env || true; }
set_value() {
  case "$2" in *'$'*|*'#'*|*'"'*|*"'"*|*'\'*) fail "Unsupported dotenv characters in $1; choose a plain host/path value" ;; esac
  [ "$(printf '%s' "$2" | tr -d '\r\n')" = "$2" ] || fail "Newlines are not allowed in $1"
  DG_ENV_KEY=$1 DG_ENV_VALUE=$2 awk 'BEGIN{k=ENVIRON["DG_ENV_KEY"];v=ENVIRON["DG_ENV_VALUE"]}
    index($0,k"=")==1 {if(!done)print k"="v;done=1;next} {print} END{if(!done)print k"="v}' .env > .env.next
  chmod 600 .env.next
  mv .env.next .env
}
absolute() { case "$1" in /*) printf '%s\n' "$1" ;; *) printf '%s/%s\n' "$caller" "$1" ;; esac; }
port_ok() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; [ "$1" -ge 1 ] && [ "$1" -le 65535 ]; }
backend=;sqlite_dir=;credentials=;host=;port=;ui_port=;project=;with_ui=;probe=0;network_override=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --backend|--sqlite-dir|--dameng-config|--public-host|--port|--workbench-port|--project-name)
      [ "$#" -ge 2 ] || fail "Missing value for $1"
      case "$1" in
        --backend) backend=$2 ;; --sqlite-dir) sqlite_dir=$(absolute "$2") ;; --dameng-config) credentials=$(absolute "$2") ;;
        --public-host) host=$2;network_override=1 ;; --port) port=$2;network_override=1 ;; --workbench-port) ui_port=$2 ;; --project-name) project=$2 ;;
      esac;shift 2 ;;
    --with-workbench) with_ui=1;shift ;; --no-workbench) with_ui=0;shift ;;
    --connect) probe=1;shift ;; --help|-h) usage;exit 0 ;; *) fail "Unknown option $1" ;;
  esac
done
case "$action" in configure|start|doctor|stop|status|logs) ;; help) usage;exit 0 ;; *) usage;fail "Unknown action $action" ;; esac
umask 077
if [ ! -f .env ]; then
  cp .env.example .env
  token=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
  set_value DATA_GATEWAY_TOKEN "$token"
  if [ -f image-ref.txt ]; then
    arch=${DATA_GATEWAY_ARCH:-$(docker info --format '{{.Architecture}}')}
    case "$arch" in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) fail 'Unsupported Docker architecture' ;; esac
    set_value DATA_GATEWAY_IMAGE "$(cat image-ref.txt)-$arch"
    set_value DATA_GATEWAY_PLATFORM "linux/$arch"
  fi
fi
chmod 600 .env
if [ "$action" = configure ] || [ "$action" = start ]; then
  if [ -z "$(value DATA_GATEWAY_MANAGEMENT_TOKEN)" ]; then
    management_token=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
    set_value DATA_GATEWAY_MANAGEMENT_TOKEN "$management_token"
  fi
  backend=${backend:-$(value DATA_GATEWAY_BACKEND)};backend=${backend:-dameng}
  case "$backend" in sqlite|dameng) ;; *) fail 'Backend must be sqlite or dameng' ;; esac
  project=${project:-$(value DATA_GATEWAY_PROJECT)};project=${project:-data-gateway}
  case "$project" in ''|*[!a-z0-9_-]*) fail 'Project name must use lower-case letters, digits, _ or -' ;; esac
  port=${port:-$(value DATA_GATEWAY_PORT)};port=${port:-8000}
  ui_port=${ui_port:-$(value DATA_GATEWAY_WORKBENCH_PORT)};ui_port=${ui_port:-8787}
  port_ok "$port" && port_ok "$ui_port" || fail 'Ports must be integers in 1..65535'
  [ "$port" != "$ui_port" ] || fail 'MCP and workbench need different host ports'
  if [ -z "$host" ]; then
    old_url=$(value DATA_GATEWAY_PUBLIC_URL)
    host=$(printf '%s' "$old_url" | sed -n 's|^https\{0,1\}://\([^/:]*\).*|\1|p')
  fi
  if [ -z "$host" ] && command -v ip >/dev/null 2>&1; then
    host=$(ip -4 route get 192.0.2.1 2>/dev/null | awk '{for(i=1;i<=NF;i++)if($i=="src"){print $(i+1);exit}}') || host=
  fi
  if [ -z "$host" ] && command -v ipconfig >/dev/null 2>&1; then host=$(ipconfig getifaddr en0 2>/dev/null) || host=; fi
  if [ -z "$host" ]; then host=$(hostname -I 2>/dev/null | awk '{print $1}') || host=; fi
  host=${host:-127.0.0.1}
  case "$host" in *[!a-zA-Z0-9.-]*) fail 'Public host must be an IPv4 address or DNS hostname' ;; esac
  [ -z "$sqlite_dir" ] || set_value DATA_GATEWAY_SQLITE_DIR "$sqlite_dir"
  if [ -n "$credentials" ]; then
    [ -f "$credentials" ] || fail 'Dameng connection file does not exist'
    mkdir -p secrets;chmod 700 secrets
    destination=$(pwd)/secrets/dameng-connection.json
    if [ "$credentials" != "$destination" ]; then
      cp "$credentials" secrets/.connection.next
      chmod 444 secrets/.connection.next
      mv secrets/.connection.next secrets/dameng-connection.json
    fi
    set_value DATA_GATEWAY_DAMENG_CONFIG "$destination"
  fi
  set_value DATA_GATEWAY_BACKEND "$backend"
  set_value DATA_GATEWAY_PROJECT "$project"
  set_value DATA_GATEWAY_STATE_VOLUME "$project-$backend-state"
  set_value DATA_GATEWAY_MODEL_VOLUME "$project-models"
  set_value DATA_GATEWAY_PORT "$port"
  set_value DATA_GATEWAY_WORKBENCH_PORT "$ui_port"
  public_url="http://$host:$port/mcp"
  if [ "$network_override" -eq 0 ] && [ -n "${old_url:-}" ]; then public_url=$old_url;fi
  set_value DATA_GATEWAY_PUBLIC_URL "$public_url"
  set_value DATA_GATEWAY_ALLOWED_HOSTS "gateway:8000,$host:$port"
  [ -z "$with_ui" ] || set_value DATA_GATEWAY_WITH_WORKBENCH "$with_ui"
fi
backend=${backend:-$(value DATA_GATEWAY_BACKEND)}
project=${project:-$(value DATA_GATEWAY_PROJECT)}
case "$backend" in sqlite|dameng) ;; *) fail 'Configure --backend sqlite or dameng first' ;; esac
if [ "$action" = configure ]; then
  echo "Configured $backend. Start with ./gateway.sh start (supply its data/connection path first)."
  exit 0
fi
[ -n "$(value DATA_GATEWAY_TOKEN)" ] || fail 'MCP token is missing from .env'
# Missing mounts are rejected before Docker can create empty host paths.
case "$action" in start|doctor)
  if [ "$backend" = sqlite ]; then
    directory=$(value DATA_GATEWAY_SQLITE_DIR)
    [ -n "$directory" ] && [ -f "$directory/metadata.sqlite" ] && [ -f "$directory/data.sqlite" ] || fail 'Set --sqlite-dir to a complete metadata.sqlite/data.sqlite snapshot'
  else
    file=$(value DATA_GATEWAY_DAMENG_CONFIG)
    [ -n "$file" ] && [ -f "$file" ] || fail 'Set --dameng-config to the protected connection JSON'
  fi ;;
esac
compose() { docker compose --env-file .env --project-name "$project" -f compose.yaml -f "compose.$backend.yaml" "$@"; }
case "$action" in
  doctor)
    if [ "$probe" -eq 1 ]; then compose run --rm --no-deps gateway doctor --connect
    else compose run --rm --no-deps gateway doctor;fi ;;
  start)
    compose run --rm --no-deps gateway doctor
    if [ "$(value DATA_GATEWAY_WITH_WORKBENCH)" = 1 ]; then
      compose --profile workbench up -d --wait --force-recreate gateway workbench
    else compose --profile workbench stop workbench
      compose up -d --wait --force-recreate gateway;fi
    echo "MCP: $(value DATA_GATEWAY_PUBLIC_URL)"
    echo "Backend: $backend. Bearer token is stored in the protected .env file."
    compose ps ;;
  stop) compose --profile workbench down ;;
  status) compose --profile workbench ps ;;
  logs) compose --profile workbench logs --tail=100 gateway ;;
esac
