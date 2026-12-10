#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/smoke.sh [--api-only] [--help]

Fixed smoke verification contract for EquityLens web + API deployments.
Reads WEB_BASE_URL, API_BASE_URL, and optional EXPECTED_API_VERSION (defaults
to the version pinned in contracts/openapi.json).
EOF
}

API_ONLY=false
while [ "$#" -gt 0 ]; do
  case "$1" in
    --api-only)
      API_ONLY=true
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

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
ROOT_DIR="$(CDPATH= cd -- "${SCRIPT_DIR}/.." && pwd)"
OPENAPI_FILE="${ROOT_DIR}/contracts/openapi.json"

WEB_BASE_URL="${WEB_BASE_URL:-http://localhost:3000}"
API_BASE_URL="${API_BASE_URL:-http://localhost:8000}"

if [ -z "${EXPECTED_API_VERSION:-}" ] && [ -f "${OPENAPI_FILE}" ]; then
  EXPECTED_API_VERSION="$(sed -n 's/.*"x-api-version": "\([^"]*\)".*/\1/p' "${OPENAPI_FILE}" | head -n 1)"
fi

header_file="$(mktemp)"
trap 'rm -f "${header_file}"' EXIT

version_header_args=()
if [ -n "${EXPECTED_API_VERSION:-}" ]; then
  version_header_args=(-H "EquityLens-Version: ${EXPECTED_API_VERSION}")
fi

api_response="$(curl --fail --silent --show-error --dump-header "${header_file}" \
  "${version_header_args[@]}" "${API_BASE_URL}/api/v1/health")"
test "${api_response}" = '{"status":"ok"}'

if [ -n "${EXPECTED_API_VERSION:-}" ]; then
  actual_version="$(tr -d '\r' < "${header_file}" | awk -F': *' 'tolower($1)=="equitylens-version"{print $2}' | tail -n 1)"
  if [ "${actual_version}" != "${EXPECTED_API_VERSION}" ]; then
    echo "API version mismatch: expected '${EXPECTED_API_VERSION}', got '${actual_version}'" >&2
    exit 1
  fi
fi

ready_response="$(curl --fail --silent --show-error \
  "${version_header_args[@]}" "${API_BASE_URL}/api/v1/health/ready")"
case "${ready_response}" in
  *'"status":"ready"'*) ;;
  *)
    echo "API readiness response invalid: ${ready_response}" >&2
    exit 1
    ;;
esac

if [ "${API_ONLY}" = "true" ]; then
  echo "API smoke checks passed for ${API_BASE_URL} (version ${EXPECTED_API_VERSION:-default})"
  exit 0
fi

web_response="$(curl --fail --silent --show-error "${WEB_BASE_URL}/api/health")"
curl --fail --silent --show-error --output /dev/null \
  "${WEB_BASE_URL}/en-US/dashboard"
search_response="$(curl --fail --silent --show-error \
  "${WEB_BASE_URL}/api/research/companies/search?q=AAPL")"

test "${web_response}" = '{"status":"ok"}'
case "${search_response}" in
  *'"symbol":"AAPL"'*) ;;
  *)
    echo "Company search smoke check did not return AAPL" >&2
    exit 1
    ;;
esac

echo "Health, version (${EXPECTED_API_VERSION:-default}), dashboard, and company search checks passed for ${WEB_BASE_URL} and ${API_BASE_URL}"
