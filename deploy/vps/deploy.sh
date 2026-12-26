#!/bin/sh
set -eu

usage() {
  cat <<'EOF'
Usage: deploy/vps/deploy.sh [OPTIONS]

Zero-downtime blue/green deployment and instant rollback for EquityLens VPS.

Options:
  --target <blue|green>  Explicitly deploy to the chosen slot (default: inactive slot)
  --rollback             Atomically switch traffic back to the previous slot
  --status               Print active/previous slot state and exit
  --dry-run              Validate compose config and print planned slot switch without applying
  --skip-build           Reuse existing slot images (useful for rapid rollback or prebuilt images)
  -h, --help             Show this help message
EOF
}

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)
ENV_FILE="$SCRIPT_DIR/.env"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.yml"
STATE_DIR="$SCRIPT_DIR/state"
OPENAPI_FILE="$ROOT_DIR/contracts/openapi.json"

TARGET_SLOT=""
ROLLBACK=false
SHOW_STATUS=false
DRY_RUN=false
SKIP_BUILD=false

while [ "$#" -gt 0 ]; do
  case "$1" in
    --target)
      shift
      if [ "$#" -eq 0 ]; then
        echo "--target requires blue or green." >&2
        exit 2
      fi
      TARGET_SLOT="$1"
      ;;
    --rollback)
      ROLLBACK=true
      ;;
    --status)
      SHOW_STATUS=true
      ;;
    --dry-run)
      DRY_RUN=true
      ;;
    --skip-build)
      SKIP_BUILD=true
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

read_env_var() {
  key="$1"
  if [ -f "$ENV_FILE" ]; then
    sed -n "s/^${key}=//p" "$ENV_FILE" | tail -n 1
  fi
}

slot_port() {
  case "$1" in
    blue) echo "$API_BLUE_PORT" ;;
    green) echo "$API_GREEN_PORT" ;;
    *)
      echo "Invalid slot: $1 (expected blue or green)" >&2
      exit 2
      ;;
  esac
}

opposite_slot() {
  case "$1" in
    blue) echo "green" ;;
    green) echo "blue" ;;
    *) echo "blue" ;;
  esac
}

write_upstream_files() {
  slot="$1"
  port="$(slot_port "$slot")"
  mkdir -p "$STATE_DIR"

  caddy_tmp="$STATE_DIR/upstream.caddy.tmp.$$"
  cat > "$caddy_tmp" <<EOF
reverse_proxy api-${slot}:8000 {
    flush_interval -1
    health_uri /api/v1/health/live
    health_interval 15s
    health_timeout 3s
}
EOF
  mv "$caddy_tmp" "$STATE_DIR/upstream.caddy"

  nginx_tmp="$STATE_DIR/upstream.conf.tmp.$$"
  cat > "$nginx_tmp" <<EOF
# Managed by deploy/vps/deploy.sh (active slot: ${slot})
set \$equitylens_api_upstream http://127.0.0.1:${port};
add_header X-EquityLens-Slot "${slot}" always;
EOF
  mv "$nginx_tmp" "$STATE_DIR/upstream.conf"

  printf '%s\n' "$port" > "$STATE_DIR/upstream-port"
}

response_header() {
  tr -d '\r' < "$1" | awk -F': *' -v name="$2" 'tolower($1)==name{print $2}' | tail -n 1
}

# Usage: wait_for_url URL EXPECTED_VERSION [EXPECTED_SLOT]; empty values are not checked.
wait_for_url() {
  url="$1"
  expected_version="$2"
  expected_slot="${3:-}"
  header_tmp="$(mktemp)"
  attempt=1
  while [ "$attempt" -le 30 ]; do
    if curl --fail --silent --show-error --max-time 10 --dump-header "$header_tmp" "$url" >/dev/null 2>&1; then
      actual_version="$(response_header "$header_tmp" equitylens-version)"
      actual_slot="$(response_header "$header_tmp" x-equitylens-slot)"
      if [ "${expected_version:-$actual_version}" = "$actual_version" ] &&
        [ "${expected_slot:-$actual_slot}" = "$actual_slot" ]; then
        rm -f "$header_tmp"
        return 0
      fi
    fi
    sleep 2
    attempt=$((attempt + 1))
  done
  rm -f "$header_tmp"
  return 1
}

reload_proxy() {
  slot="$1"
  write_upstream_files "$slot"
  if [ "$REVERSE_PROXY_MODE" = "caddy" ]; then
    docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$slot" --profile caddy up -d caddy
    docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$slot" --profile caddy exec -T caddy \
      caddy reload --config /etc/caddy/Caddyfile
  else
    sh -c "$EXTERNAL_RELOAD_CMD"
  fi
}

API_BLUE_PORT="$(read_env_var API_BLUE_PORT)"
API_GREEN_PORT="$(read_env_var API_GREEN_PORT)"
API_BLUE_PORT="${API_BLUE_PORT:-18001}"
API_GREEN_PORT="${API_GREEN_PORT:-18002}"
REVERSE_PROXY_MODE="$(read_env_var REVERSE_PROXY_MODE)"
REVERSE_PROXY_MODE="${REVERSE_PROXY_MODE:-caddy}"
EXTERNAL_RELOAD_CMD="$(read_env_var EXTERNAL_RELOAD_CMD)"

ACTIVE_SLOT=""
PREVIOUS_SLOT=""
if [ -f "$STATE_DIR/active-slot" ]; then
  ACTIVE_SLOT="$(cat "$STATE_DIR/active-slot")"
fi
if [ -f "$STATE_DIR/previous-slot" ]; then
  PREVIOUS_SLOT="$(cat "$STATE_DIR/previous-slot")"
fi

if [ "$SHOW_STATUS" = "true" ]; then
  active_display="${ACTIVE_SLOT:-none}"
  previous_display="${PREVIOUS_SLOT:-none}"
  active_port="none"
  if [ -n "$ACTIVE_SLOT" ]; then
    active_port="$(slot_port "$ACTIVE_SLOT")"
  fi
  echo "active_slot=${active_display} previous_slot=${previous_display} active_port=${active_port} proxy_mode=${REVERSE_PROXY_MODE}"
  exit 0
fi

if [ ! -f "$ENV_FILE" ]; then
  echo "Missing $ENV_FILE. Copy .env.example and fill every required value." >&2
  exit 1
fi

API_DOMAIN="$(read_env_var API_DOMAIN)"
if [ -z "$API_DOMAIN" ]; then
  echo "API_DOMAIN is required." >&2
  exit 1
fi

case "$REVERSE_PROXY_MODE" in
  caddy|external) ;;
  *)
    echo "REVERSE_PROXY_MODE must be caddy or external." >&2
    exit 1
    ;;
esac

if [ "$REVERSE_PROXY_MODE" = "external" ] && [ -z "$EXTERNAL_RELOAD_CMD" ]; then
  echo "EXTERNAL_RELOAD_CMD is required when REVERSE_PROXY_MODE=external; without it the host proxy keeps serving the old backend. See deploy/vps/README.md." >&2
  exit 1
fi

if [ "$ROLLBACK" = "true" ]; then
  if [ -z "$PREVIOUS_SLOT" ]; then
    echo "Cannot rollback: no previous slot recorded in $STATE_DIR/previous-slot." >&2
    exit 1
  fi
  TARGET_SLOT="$PREVIOUS_SLOT"
  SKIP_BUILD=true
elif [ -z "$TARGET_SLOT" ]; then
  if [ -z "$ACTIVE_SLOT" ]; then
    TARGET_SLOT="blue"
  else
    TARGET_SLOT="$(opposite_slot "$ACTIVE_SLOT")"
  fi
fi

case "$TARGET_SLOT" in
  blue|green) ;;
  *)
    echo "Target slot must be blue or green (got: $TARGET_SLOT)." >&2
    exit 2
    ;;
esac

TARGET_PORT="$(slot_port "$TARGET_SLOT")"
EXPECTED_API_VERSION=""
if [ "$ROLLBACK" != "true" ] && [ -f "$OPENAPI_FILE" ]; then
  EXPECTED_API_VERSION="$(sed -n 's/.*"x-api-version": "\([^"]*\)".*/\1/p' "$OPENAPI_FILE" | head -n 1)"
fi

PUBLIC_READINESS_URL="https://$API_DOMAIN/api/v1/health/ready"
if [ "$REVERSE_PROXY_MODE" = "caddy" ]; then
  PROXY_PROFILE="--profile caddy"
  PUBLIC_SLOT=""
else
  PROXY_PROFILE=""
  # upstream.conf makes the host proxy report which slot it routes to.
  PUBLIC_SLOT="$TARGET_SLOT"
fi

cd "$ROOT_DIR"

docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$TARGET_SLOT" $PROXY_PROFILE config >/dev/null

if [ "$DRY_RUN" = "true" ]; then
  echo "DRY RUN: active=${ACTIVE_SLOT:-none} -> target=${TARGET_SLOT} (port=${TARGET_PORT}, proxy=${REVERSE_PROXY_MODE}, api_version=${EXPECTED_API_VERSION:-any})"
  exit 0
fi

# Ensure shared stateful services are running before migration and target startup.
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" up -d postgres redis

if [ "$SKIP_BUILD" != "true" ]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$TARGET_SLOT" build --pull \
    migrate "api-${TARGET_SLOT}" "worker-${TARGET_SLOT}"
fi

# Run expand-contract compatible migrations before cutting traffic over.
if [ "$ROLLBACK" != "true" ]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" run --rm migrate
fi

# Bring up the inactive/target slot while the active slot keeps serving traffic.
docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$TARGET_SLOT" up -d --no-deps \
  "api-${TARGET_SLOT}" "worker-${TARGET_SLOT}"

SLOT_READINESS_URL="http://127.0.0.1:${TARGET_PORT}/api/v1/health/ready"
if ! wait_for_url "$SLOT_READINESS_URL" "$EXPECTED_API_VERSION"; then
  echo "Target slot ${TARGET_SLOT} failed readiness at ${SLOT_READINESS_URL}; keeping active slot ${ACTIVE_SLOT:-none} untouched." >&2
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$TARGET_SLOT" logs --tail=100 \
    "api-${TARGET_SLOT}" "worker-${TARGET_SLOT}" >&2 || true
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$TARGET_SLOT" stop \
    "api-${TARGET_SLOT}" "worker-${TARGET_SLOT}" >/dev/null 2>&1 || true
  exit 1
fi

# Atomically cut traffic over to the verified target slot.
if ! reload_proxy "$TARGET_SLOT" ||
  ! wait_for_url "$PUBLIC_READINESS_URL" "$EXPECTED_API_VERSION" "$PUBLIC_SLOT"; then
  echo "Public verification failed at ${PUBLIC_READINESS_URL} after switching to ${TARGET_SLOT}." >&2
  if [ -n "$ACTIVE_SLOT" ] && [ "$ACTIVE_SLOT" != "$TARGET_SLOT" ]; then
    echo "Automatically rolling traffic back to ${ACTIVE_SLOT}..." >&2
    reload_proxy "$ACTIVE_SLOT"
  else
    echo "No previous slot to restore; point the host proxy back at the old backend by hand." >&2
  fi
  exit 1
fi

mkdir -p "$STATE_DIR"
if [ -n "$ACTIVE_SLOT" ] && [ "$ACTIVE_SLOT" != "$TARGET_SLOT" ]; then
  printf '%s\n' "$ACTIVE_SLOT" > "$STATE_DIR/previous-slot"
fi
printf '%s\n' "$TARGET_SLOT" > "$STATE_DIR/active-slot"

# Gracefully stop the drained slot while keeping its container/image ready for instant rollback.
if [ -n "$ACTIVE_SLOT" ] && [ "$ACTIVE_SLOT" != "$TARGET_SLOT" ]; then
  docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" --profile "$ACTIVE_SLOT" stop \
    "api-${ACTIVE_SLOT}" "worker-${ACTIVE_SLOT}"
fi

echo "EquityLens blue/green switch complete: active=${TARGET_SLOT} (port=${TARGET_PORT}, previous=${ACTIVE_SLOT:-none}, url=${PUBLIC_READINESS_URL})"
