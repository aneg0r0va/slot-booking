#!/usr/bin/env bash
set -euo pipefail
directory=${1:?Укажите каталог, использованный при deploy.sh}
base=${BASE_URL:-https://localhost:18443}
umask 077
body=$(mktemp)
trap 'rm -f "$body"' EXIT

request() {
  local expected=$1 name=$2
  shift 2
  local status
  status=$(curl --noproxy '*' --silent --show-error --max-time 10 --cacert "$directory/tls/ca.crt" \
    -o "$body" -w '%{http_code}' "$@")
  if [[ "$status" != "$expected" ]]; then
    printf 'Ошибка: %s, HTTP %s вместо %s\n' "$name" "$status" "$expected" >&2
    exit 1
  fi
  printf '%s → %s\n' "$name" "$status"
}

json_value() {
  python3 -c 'import json, sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1" < "$body"
}

suffix=$(openssl rand -hex 6)
admin=$(cat "$directory/admin.token")
auth_admin="Authorization: Bearer $admin"
request 200 'HTTPS с проверкой CA' "$base/health"
if curl --noproxy '*' -fsS --max-time 5 "http://${base#https://}/health" >/dev/null 2>&1; then
  printf 'Сервер принял открытый HTTP\n' >&2
  exit 1
fi
printf 'Открытый HTTP отклонён\n'

request 401 'Запись без токена' -H 'Content-Type: application/json' -d '{}' "$base/bookings"

create_user() {
  request 201 "Администратор создаёт $2" -H "$auth_admin" -H 'Content-Type: application/json' \
    -d "{\"name\":\"$1\",\"role\":\"$2\"}" "$base/users"
}

create_user "member-$suffix" member
member="Authorization: Bearer $(json_value token)"
member_id=$(json_value id)
create_user "other-$suffix" member
other="Authorization: Bearer $(json_value token)"
create_user "viewer-$suffix" viewer
viewer="Authorization: Bearer $(json_value token)"
slot=$(date -u -d '+1 hour' +%Y-%m-%dT%H:00:00Z)

request 403 'Viewer не может создать пользователя' -H "$viewer" -H 'Content-Type: application/json' \
  -d '{"name":"forbidden","role":"member"}' "$base/users"
request 403 'Viewer не может создать бронь' -H "$viewer" -H 'Content-Type: application/json' -d '{}' "$base/bookings"
request 201 'Member создаёт бронь от своего имени' -H "$member" -H 'Content-Type: application/json' \
  -d "{\"resource_id\":\"hw7-$suffix\",\"user_id\":\"another-user\",\"slot_start\":\"$slot\"}" "$base/bookings"
if [[ "$(json_value user_id)" != "$member_id" ]]; then
  printf 'Сервер использовал user_id клиента\n' >&2
  exit 1
fi
booking="$base/bookings/$(json_value id)"
request 200 'Member читает свою бронь' -H "$member" "$booking"
request 200 'Viewer читает бронь через HAProxy' -H "$viewer" "$booking"
request 404 'Другой member не может прочитать чужую бронь из кэша' -H "$other" "$booking"
request 404 'Другой member не может отменить чужую бронь' -X DELETE -H "$other" "$booking"
request 204 'Администратор меняет роль member на viewer' -X PUT -H "$auth_admin" \
  -H 'Content-Type: application/json' -d '{"role":"viewer"}' "$base/users/member-$suffix/role"
request 403 'Старый токен применяет новые права' -X DELETE -H "$member" "$booking"
request 200 'Администратор отменяет бронь' -X DELETE -H "$auth_admin" "$booking"
