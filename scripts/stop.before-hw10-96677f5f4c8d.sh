#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROFILE=${MINIKUBE_PROFILE:-booking-hw6}
STATE=${BOOKING_STATE_DIR:-$HOME/.slot-booking-integrated}
mkdir -p "$STATE"
exec 9>"$STATE/start.lock"
flock -n 9 || { echo "Сначала дождитесь завершения start.sh." >&2; exit 1; }
for service in haproxy prometheus grafana; do
 f="$STATE/$service.pid"
 if [[ -f "$f" ]]; then
  pid=$(cat "$f")
  if [[ "$pid" =~ ^[0-9]+$ && -r "/proc/$pid/cmdline" ]] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -Fq -- '-n booking port-forward'; then
   kill "$pid" 2>/dev/null || true
  fi
  rm -f -- "$f"
 fi
done
# Stop the profile, not delete it. Existing historical namespaces also stop.
minikube stop -p "$PROFILE"
docker compose -f "$ROOT/docker-compose.yml" -f "$ROOT/compose.integrated.yml" stop pg-backup postgres redis rabbitmq
printf 'Кластер и слой данных остановлены. Тома, резервные копии и исходники не удалены.\n'
