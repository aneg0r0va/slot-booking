#!/usr/bin/env bash
# Изолированный тест фактического исполнения NetworkPolicy.
# Не меняет приложение, файрвол Docker, данные и настройки CNI.
set -euo pipefail
context=${KUBE_CONTEXT:-booking-hw6}
namespace="booking-netcheck-$(date +%s)-$RANDOM"
k=(kubectl --context "$context" -n "$namespace")
created=false
cleanup() {
  if [[ "$created" == true ]]; then
    kubectl --context "$context" delete namespace "$namespace" --wait=false >/dev/null 2>&1 ||
      printf 'Не удалось удалить тестовый namespace: %s\n' "$namespace" >&2
  fi
}
trap cleanup EXIT
kubectl --context "$context" create namespace "$namespace" >/dev/null
created=true
printf 'Тестовая область: %s\n' "$namespace"
"${k[@]}" apply -f - <<'YAML'
apiVersion: v1
kind: Pod
metadata:
  name: server
  labels:
    app: netcheck-server
spec:
  automountServiceAccountToken: false
  containers:
    - name: server
      image: python:3.12-alpine
      imagePullPolicy: IfNotPresent
      command: [python3, -u, -m, http.server, "8080", --bind, "0.0.0.0", --directory, /tmp]
      readinessProbe:
        httpGet:
          path: /
          port: 8080
        initialDelaySeconds: 1
        periodSeconds: 1
        timeoutSeconds: 2
        failureThreshold: 30
      resources:
        requests: {cpu: 10m, memory: 16Mi}
        limits: {memory: 64Mi}
---
apiVersion: v1
kind: Pod
metadata:
  name: client
spec:
  automountServiceAccountToken: false
  containers:
    - name: client
      image: curlimages/curl:8.14.1
      imagePullPolicy: IfNotPresent
      command: [sh, -c, 'sleep 600']
      resources:
        requests: {cpu: 10m, memory: 16Mi}
        limits: {memory: 64Mi}
YAML
if ! "${k[@]}" wait --for=condition=Ready pod/server pod/client --timeout=180s; then
  "${k[@]}" get pods -o wide
  "${k[@]}" get events --sort-by=.metadata.creationTimestamp
  "${k[@]}" describe pod server || true
  "${k[@]}" logs server --tail=30 || true
  "${k[@]}" logs server --previous --tail=30 || true
  printf 'Тест не выполнен: тестовые контейнеры не готовы.\n' >&2
  exit 1
fi
server_ip=$("${k[@]}" get pod server -o jsonpath='{.status.podIP}')
probe() {
  "${k[@]}" exec client -- curl --noproxy '*' --silent --show-error \
    --connect-timeout 2 --max-time 3 -o /dev/null -w '%{http_code}' \
    "http://$server_ip:8080/"
}
if ! status=$(probe) || [[ "$status" != 200 ]]; then
  printf 'Тест не выполнен: исходное соединение не работает (HTTP %s).\n' "${status:-unknown}" >&2
  exit 1
fi
printf 'PASS: до запрета соединение работает (HTTP 200).\n'
"${k[@]}" apply -f - <<'YAML'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: deny-test-server
spec:
  podSelector:
    matchLabels:
      app: netcheck-server
  policyTypes: [Ingress]
  ingress: []
YAML
# Даем контроллеру время применить политику; каждый curl создает новое соединение.
blocked=false
for attempt in $(seq 1 10); do
  sleep 2
  if status=$(probe 2>/dev/null); then
    if [[ "$status" != 200 ]]; then
      printf 'Неожиданный HTTP %s: не считаем его доказательством сетевого запрета.\n' "$status" >&2
      exit 1
    fi
  else
    blocked=true
    break
  fi
done
"${k[@]}" delete networkpolicy deny-test-server >/dev/null
restored=false
for attempt in $(seq 1 10); do
  if status=$(probe 2>/dev/null) && [[ "$status" == 200 ]]; then
    restored=true
    break
  fi
  sleep 2
done
if [[ "$restored" != true ]]; then
  printf 'НЕОПРЕДЕЛЕННЫЙ РЕЗУЛЬТАТ: после удаления политики связь не восстановилась.\n' >&2
  "${k[@]}" get pods -o wide
  exit 1
fi
if [[ "$blocked" == true ]]; then
  printf 'PASS: с политикой соединение заблокировано, после удаления восстановлено.\n'
  printf 'RESULT: NETWORK_POLICY_ENFORCED\n'
else
  printf 'RESULT: NETWORK_POLICY_NOT_ENFORCED\n'
  printf 'Политика создана, но тестовый запрос продолжал получать HTTP 200.\n'
  exit 2
fi
