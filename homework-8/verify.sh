#!/usr/bin/env bash
set -euo pipefail
ca=${1:?Укажите путь к файлу ca.crt}
base=${BASE_URL:-https://localhost:18444}
headers=$(mktemp)
trap 'rm -f "$headers"' EXIT

expect() {
  local name=$1 wanted_status=$2 wanted_rule=$3 status rule
  shift 3
  status=$(curl --noproxy '*' --silent --show-error --max-time 10 --cacert "$ca" \
    -D "$headers" -o /dev/null -w '%{http_code}' "$@")
  rule=$(awk 'tolower($1) == "x-waf-rule:" {sub(/\r$/, "", $2); print $2}' "$headers")
  if [[ "$status" != "$wanted_status" || "$rule" != "$wanted_rule" ]]; then
    printf 'FAIL %s: HTTP %s, правило %s. Ожидалось HTTP %s, правило %s.\n' \
      "$name" "$status" "${rule:--}" "$wanted_status" "${wanted_rule:--}" >&2
    exit 1
  fi
  printf 'PASS %s → HTTP %s, правило %s\n' "$name" "$status" "${rule:--}"
}

expect '01 GET /health' 200 '' "$base/health"
expect '02 HEAD /health' 200 '' -I "$base/health"
expect '03 PUT на маршруте чтения' 403 route-policy -X PUT "$base/health"
expect '04 Незарегистрированный маршрут' 403 route-policy "$base/waf-test-missing"
expect '05 Запись без Content-Type' 415 content-type -X POST "$base/bookings"
expect '06 Запись с text/plain' 415 content-type -H 'Content-Type: text/plain' -d '{}' "$base/bookings"
expect '07 JSON дошёл до проверки токена в API' 401 '' \
  -H 'Content-Type: application/json; charset=utf-8' -d '{}' "$base/bookings"
expect '08 Запись с двумя Content-Type' 415 content-type -X PUT \
  -H 'Content-Type: application/json' -H 'Content-Type: text/plain' "$base/users/test-waf/role"
expect '09 GET /health' 200 '' "$base/health"
expect '10 GET /health' 200 '' "$base/health"
expect '11 Лимит исчерпан' 429 rate-limit "$base/health"
expect '12 X-Forwarded-For не меняет лимит' 429 rate-limit \
  -H 'X-Forwarded-For: 192.0.2.5' "$base/health"

if [[ "${2:-}" == "--wait-window" ]]; then
  printf 'Ждём 61 секунду до освобождения квоты.\n'
  sleep 61
  expect '13 Квота восстановилась' 200 '' "$base/health"
fi
