#!/usr/bin/env bash
set -euo pipefail
umask 077
directory=${1:?Укажите отдельный каталог для локальных секретов}
cd "$(dirname "${BASH_SOURCE[0]}")/.."
profile=${MINIKUBE_PROFILE:-booking-hw6}
k=(kubectl --context "$profile" -n booking-hw9)

kubectl --context "$profile" create namespace booking-hw9 --dry-run=client -o yaml |
  kubectl --context "$profile" apply -f -
for secret in postgres-monitor grafana-admin; do
  if ! "${k[@]}" get secret "$secret" >/dev/null 2>&1; then
    "${k[@]}" create secret generic "$secret" --from-literal="password=$(openssl rand -hex 24)"
  fi
done

BOOKING_NAMESPACE=booking-hw9 BOOKING_MANIFEST_DIR=homework-9 BOOKING_IMAGE=slot-booking:homework-9 \
  bash homework-7/deploy.sh "$directory"
"${k[@]}" rollout status deploy/prometheus --timeout=5m
"${k[@]}" rollout status deploy/grafana --timeout=5m
"${k[@]}" rollout status daemonset/node-exporter --timeout=5m
