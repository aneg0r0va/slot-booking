#!/usr/bin/env bash
# Recover HAProxy DNS state after node restart, then wait for its real upstream checks.
set -euo pipefail
PROFILE=${1:-${MINIKUBE_PROFILE:-booking-hw6}}
READY_TIMEOUT=${BOOKING_UPSTREAM_TIMEOUT:-120}
[[ "$READY_TIMEOUT" =~ ^[1-9][0-9]*$ ]] || { echo 'BOOKING_UPSTREAM_TIMEOUT должен быть положительным числом секунд.' >&2; exit 1; }
k=(kubectl --context "$PROFILE" -n booking --request-timeout=10s)

printf 'Ожидание CoreDNS перед восстановлением HAProxy…\n'
kubectl --context "$PROFILE" -n kube-system rollout status deployment/coredns --timeout=180s
"${k[@]}" exec deployment/haproxy -- nslookup booking-api-headless.booking.svc.cluster.local >/dev/null

printf 'Обновление DNS-резолвера HAProxy…\n'
"${k[@]}" exec deployment/haproxy -- sh -c 'haproxy -c -f /usr/local/etc/haproxy/haproxy.cfg && kill -USR2 1'

# The monitor frontend is internal and does not spend the public WAF quota.
# TCP readiness of the Pod does not establish that its API backends are healthy.
deadline=$((SECONDS + READY_TIMEOUT))
while (( SECONDS < deadline )); do
 if "${k[@]}" exec deployment/haproxy -- sh -c 'wget -qO- http://127.0.0.1:8404/metrics | awk '\''/^haproxy_server_status\{/ && /proxy="booking_api"/ && /state="UP"/ && $NF == 1 {count++} END {exit (count < 2)}'\''' >/dev/null 2>&1; then
  printf 'HAProxy: доступны обе реплики API.\n'
  exit 0
 fi
 sleep 2
done

printf 'HAProxy не подтвердил готовность двух API за %s с. Запуск остановлен.\n' "$READY_TIMEOUT" >&2
printf 'Диагностика: kubectl --context %s -n booking logs deployment/haproxy --tail=80\n' "$PROFILE" >&2
exit 1
