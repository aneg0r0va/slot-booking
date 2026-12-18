#!/usr/bin/env bash
# WAF и RBAC через общий HTTPS-вход без отключения ограничений.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
STATE=${BOOKING_STATE_DIR:-$HOME/.slot-booking-integrated}
export BASE_URL=${BASE_URL:-https://localhost:8080}
OUT="integration-results/security-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$OUT"
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
[[ -s "$STATE/tls/ca.crt" && -s "$STATE/admin.token" ]] || {
 echo 'Нет сертификата CA или токена администратора общего стенда.' >&2; exit 1;
}
# Source test remains unchanged; create a temporary throttled copy.
python3 - "$TMP/verify-rbac.sh" <<'PY'
from pathlib import Path
import sys
s=Path('homework-7/verify.sh').read_text()
marker='request() {\n'
if s.count(marker)!=1:
 raise SystemExit('Неожиданный исходный verify.sh; подготовка остановлена.')
s=s.replace(marker,'''request_count=0
request() {
  if (( request_count >= 8 )); then
    printf 'Пауза 61 с перед следующей группой проверок RBAC.\n'
    sleep 61
    request_count=0
  fi
  request_count=$((request_count + 1))
''',1)
Path(sys.argv[1]).write_text(s)
PY
bash -n "$TMP/verify-rbac.sh"
exec > >(tee "$OUT/full.txt") 2>&1
printf 'Проверяем общий вход: %s\n' "$BASE_URL"
echo 'Не обращайтесь к API из браузера/другого теста до завершения.'
echo 'Ожидаемые паузы по 61 секунде: перед началом, в проверке WAF и между группами RBAC.'
echo 'Подготовка свободной квоты: ожидание 61 с.'
sleep 61
bash homework-8/verify.sh "$STATE/tls/ca.crt" --wait-window 2>&1 | tee "$OUT/waf.txt"
# WAF ends with one accepted health request. Groups of <=8 RBAC requests
# fit into the remaining quota; later groups wait for a fresh window.
bash "$TMP/verify-rbac.sh" "$STATE" 2>&1 | tee "$OUT/rbac.txt"
echo 'RESULT: INTEGRATED_WAF_AND_RBAC_PASSED'
printf 'Отчеты: %s\n' "$OUT"
echo 'Проверены правила WAF и сценарии ролей; это не тест failover БД/брокера.'
