#!/usr/bin/env bash
set -euo pipefail
umask 077
profile=${MINIKUBE_PROFILE:-booking-hw6}
export KUBE_CONTEXT=$profile
export BOOKING_NAMESPACE=${BOOKING_NAMESPACE:-booking-hw7}
manifest_dir=${BOOKING_MANIFEST_DIR:-homework-7}
image=${BOOKING_IMAGE:-slot-booking:homework-7}
directory=${1:?Укажите выделенный каталог за пределами репозитория}
mkdir -p "$directory"
directory=$(cd "$directory" && pwd)
cd "$(dirname "${BASH_SOURCE[0]}")/.."
k=(kubectl --context "$profile" -n "$BOOKING_NAMESPACE")

docker build --target kubernetes -t "$image" .
minikube image load -p "$profile" "$image"

kubectl --context "$profile" create namespace "$BOOKING_NAMESPACE" --dry-run=client -o yaml |
  kubectl --context "$profile" apply -f -
if ! "${k[@]}" get secret booking-credentials >/dev/null 2>&1; then
  "${k[@]}" create secret generic booking-credentials \
    --from-literal=POSTGRES_USER=slotuser \
    --from-literal=POSTGRES_DB=slotdb \
    --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
    --from-literal=REDIS_PASSWORD="$(openssl rand -hex 24)" \
    --from-literal=RABBITMQ_USER=slotmq \
    --from-literal=RABBITMQ_PASSWORD="$(openssl rand -hex 24)"
fi

if ! "${k[@]}" get secret booking-admin >/dev/null 2>&1; then
  if [[ ! -s "$directory/admin.token" ]]; then
    openssl rand -hex 32 | tr -d '\n' > "$directory/admin.token"
  fi
  "${k[@]}" create secret generic booking-admin --from-file="token=$directory/admin.token"
fi

if [[ ! -d "$directory/tls" ]]; then
  bash homework-7/issue-certs.sh "$directory/tls"
fi
bash homework-7/install-tls.sh "$directory/tls"
"${k[@]}" apply -k "$manifest_dir"
"${k[@]}" rollout status deploy/booking-api --timeout=5m
"${k[@]}" rollout status deploy/haproxy --timeout=5m
"${k[@]}" get pods -o wide
