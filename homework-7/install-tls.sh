#!/usr/bin/env bash
set -euo pipefail
context=${KUBE_CONTEXT:-booking-hw6}
directory=${1:?Укажите каталог сертификатов}
k=(kubectl --context "$context" -n "${BOOKING_NAMESPACE:-booking-hw7}")

"${k[@]}" create secret generic booking-api-tls \
  --from-file="ca.crt=$directory/ca.crt" \
  --from-file="tls.crt=$directory/booking-api.crt" \
  --from-file="tls.key=$directory/booking-api.key" --dry-run=client -o yaml |
  "${k[@]}" apply --server-side -f -

"${k[@]}" create secret generic booking-gateway-tls \
  --from-file="ca.crt=$directory/ca.crt" \
  --from-file="server.pem=$directory/server.pem" \
  --from-file="client.pem=$directory/client.pem" --dry-run=client -o yaml |
  "${k[@]}" apply --server-side -f -
