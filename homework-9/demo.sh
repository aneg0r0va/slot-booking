#!/usr/bin/env bash
set -euo pipefail
directory=${1:?Укажите каталог с локальными сертификатами и admin.token}
base=${BASE_URL:-https://localhost:18445}
auth="Authorization: Bearer $(cat "$directory/admin.token")"
curl_common=(curl --noproxy '*' -fsS --max-time 10 --cacert "$directory/tls/ca.crt" -H "$auth")
slot=$(date -u -d '+1 hour' +%Y-%m-%dT%H:00:00Z)
resource="monitoring-$(openssl rand -hex 6)"
booking=$("${curl_common[@]}" -H 'Content-Type: application/json' \
  -d "{\"resource_id\":\"$resource\",\"slot_start\":\"$slot\"}" "$base/bookings")
id=$(python3 -c 'import json,sys; print(int(json.load(sys.stdin)["id"]))' <<< "$booking")
printf 'Создана тестовая бронь %s\n' "$id"
for _ in 1 2; do
  "${curl_common[@]}" -D - -o /dev/null "$base/bookings/$id" | tr -d '\r' | awk 'tolower($1)=="x-cache:" {print $1, $2}'
done
"${curl_common[@]}" -X DELETE -o /dev/null "$base/bookings/$id"
printf 'Тестовая бронь отменена. Prometheus получит новые значения при следующем сборе.\n'
