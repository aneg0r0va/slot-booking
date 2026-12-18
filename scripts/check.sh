#!/usr/bin/env bash
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROFILE=${MINIKUBE_PROFILE:-booking-hw6}
STATE=${BOOKING_STATE_DIR:-$HOME/.slot-booking-integrated}
RUN_DIR="integration-results/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN_DIR"
# Local test reports may contain identifiers; not staged automatically.
kubectl --context "$PROFILE" -n booking get pods -o wide | tee "$RUN_DIR/pods.txt"
BASE_URL=https://localhost:8080 bash homework-9/demo.sh "$STATE" 2>&1 | tee "$RUN_DIR/demo.txt"
python3 homework-9/verify.py http://localhost:9090 2>&1 | tee "$RUN_DIR/metrics.txt"
docker exec booking-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT count(*) FROM bookings"' > "$RUN_DIR/compose-booking-count.txt"
printf 'Проверки завершены. Отчеты: %s\n' "$RUN_DIR"
printf 'Проверены прикладной сценарий и сбор метрик; полный аудит заданий 1–10 этим не заменяется.\n'
