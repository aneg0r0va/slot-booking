#!/usr/bin/env bash
# Общий запуск: Compose data plane + Kubernetes API/gateway/monitoring.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROFILE=${MINIKUBE_PROFILE:-booking-hw6}
STATE=${BOOKING_STATE_DIR:-$HOME/.slot-booking-integrated}
mkdir -p "$STATE"
STATE=$(cd "$STATE" && pwd)
case "$STATE/" in "$ROOT/"*) echo 'Каталог секретов должен быть вне репозитория.' >&2; exit 1;; esac
for tool in docker kubectl minikube python3 openssl curl flock ss; do
  command -v "$tool" >/dev/null || { echo "Не найдена программа: $tool" >&2; exit 1; }
done
exec 9>"$STATE/start.lock"
flock -n 9 || { echo 'Другой запуск еще выполняется.' >&2; exit 1; }
docker info >/dev/null
[[ -f .env ]] || { echo 'Нужен существующий .env основного Compose-проекта. Не копируйте пустой шаблон поверх него.' >&2; exit 1; }
compose=(docker compose -f "$ROOT/docker-compose.yml" -f "$ROOT/compose.integrated.yml")
k=(kubectl --context "$PROFILE" -n booking)
"${compose[@]}" config --quiet
for legacy in booking-apigw booking-app-1 booking-app-2 booking-notifier; do
 if [[ "$(docker inspect --format '{{.State.Running}}' "$legacy" 2>/dev/null || true)" == true ]]; then
  echo "Старый сервис $legacy еще работает. Остановите его перед общим запуском; автоматически не останавливаем." >&2
  exit 1
 fi
done
# Deterministic tag prevents stale image reuse without accumulating images on every start.
TAG="integrated-$(python3 - <<'PY'
import hashlib
from pathlib import Path
h=hashlib.sha256()
for p in sorted([*Path('.').glob('*.go'),*Path('frontend').glob('*'),Path('go.mod'),Path('go.sum'),Path('Dockerfile'),Path('schema.sql')]):
 h.update(str(p).encode());h.update(p.read_bytes())
print(h.hexdigest()[:12])
PY
)"
# Provisioning minikube expects only its primary Docker network.
BRIDGE_WAS_CONNECTED=false
BRIDGE_ATTACHED=$(docker inspect "$PROFILE" --format '{{if index .NetworkSettings.Networks "booking-data-net"}}yes{{end}}' 2>/dev/null || true)
if [[ "$BRIDGE_ATTACHED" == yes ]]; then
 BRIDGE_STATIC=$(docker inspect "$PROFILE" --format '{{with index .NetworkSettings.Networks "booking-data-net"}}{{with .IPAMConfig}}{{.IPv4Address}}{{end}}{{end}}' 2>/dev/null || true)
 BRIDGE_RUNNING=$(docker inspect "$PROFILE" --format '{{.State.Running}}')
 BRIDGE_ADDR=$(docker inspect "$PROFILE" --format '{{with index .NetworkSettings.Networks "booking-data-net"}}{{.IPAddress}}{{end}}')
 # A stopped Docker container may report an empty address or "invalid IP".
 # Use its configured static address, not the absent runtime address.
 if [[ -n "$BRIDGE_STATIC" && "$BRIDGE_STATIC" != 10.1.3.7 ]]; then
  echo "Неожиданный статический адрес data-net: $BRIDGE_STATIC. Сеть не меняем." >&2
  exit 1
 fi
 if [[ "$BRIDGE_RUNNING" == true && "$BRIDGE_ADDR" != 10.1.3.7 ]]; then
  echo "Неожиданный действующий адрес data-net: $BRIDGE_ADDR. Сеть не меняем." >&2
  exit 1
 fi
 docker network disconnect booking-data-net "$PROFILE"
 BRIDGE_WAS_CONNECTED=true
fi
if minikube start -p "$PROFILE"; then
 if [[ "$BRIDGE_WAS_CONNECTED" == true ]]; then
  docker network connect --ip 10.1.3.7 booking-data-net "$PROFILE"
 fi
else
 if [[ "$BRIDGE_WAS_CONNECTED" == true ]]; then
  docker network connect --ip 10.1.3.7 booking-data-net "$PROFILE" || true
 fi
 echo 'minikube не запустился; профиль и тома не удалены.' >&2
 exit 1
fi
kubectl --context "$PROFILE" wait --for=condition=Ready "node/$PROFILE" --timeout=180s
# Existing homework namespaces retain their own data but cannot reach Compose data.
for ns in booking-hw6 booking-hw7 booking-hw8 booking-hw9; do
 if kubectl --context "$PROFILE" get namespace "$ns" >/dev/null 2>&1; then
  kubectl --context "$PROFILE" -n "$ns" apply -f - <<'YAML'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: isolate-compose-data
spec:
  podSelector: {}
  policyTypes: [Egress]
  egress:
    - to:
        - ipBlock:
            cidr: 0.0.0.0/0
            except: [10.1.3.0/28]
        - ipBlock:
            cidr: ::/0
YAML
 fi
done
"${compose[@]}" up -d --no-deps postgres redis rabbitmq pg-backup
for container in booking-postgres booking-redis booking-rabbitmq; do
  ready=false
  for attempt in $(seq 1 90); do
    health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container")
    if [[ "$health" == healthy ]]; then ready=true; break; fi
    sleep 2
  done
  [[ "$ready" == true ]] || { echo "$container не достиг healthy. Старые Kubernetes-данные не изменены." >&2; exit 1; }
done
node_addr=$(docker inspect "$PROFILE" --format '{{with index .NetworkSettings.Networks "booking-data-net"}}{{.IPAddress}}{{end}}')
if [[ -z "$node_addr" ]]; then
  docker network connect --ip 10.1.3.7 booking-data-net "$PROFILE"
elif [[ "$node_addr" != 10.1.3.7 ]]; then
  echo "Узел подключен к data-net с другим адресом: $node_addr. Автоматически не меняем." >&2; exit 1
fi
# Prometheus plugin is re-enabled after a possible broker container recreation.
docker exec booking-rabbitmq rabbitmq-plugins enable rabbitmq_prometheus >/dev/null
kubectl --context "$PROFILE" create namespace booking --dry-run=client -o yaml | kubectl --context "$PROFILE" apply -f -
python3 scripts/integrated-secrets.py "$PROFILE" "$STATE"
if [[ ! -d "$STATE/tls" ]]; then bash homework-7/issue-certs.sh "$STATE/tls" >"$STATE/certificates.log" 2>&1; fi
BOOKING_NAMESPACE=booking KUBE_CONTEXT="$PROFILE" bash homework-7/install-tls.sh "$STATE/tls"
if ! docker image inspect "slot-booking:$TAG" >/dev/null 2>&1; then
 docker build --target kubernetes -t "slot-booking:$TAG" .
fi
minikube image load -p "$PROFILE" "slot-booking:$TAG"
kubectl --context "$PROFILE" kustomize deploy/integrated | sed "s|slot-booking:integrated|slot-booking:$TAG|g" | kubectl --context "$PROFILE" apply -f -
# Roll workloads when credentials/certificates change; values are never printed.
SECRET_HASH=$(python3 - "$PROFILE" <<'PYHASH'
import hashlib,json,subprocess,sys
names=['booking-credentials','booking-admin','booking-api-tls','booking-gateway-tls','postgres-monitor','grafana-admin']
h=hashlib.sha256()
for name in names:
 value=json.loads(subprocess.check_output(['kubectl','--context',sys.argv[1],'-n','booking','get','secret',name,'-o','json']))
 h.update(json.dumps(value['data'],sort_keys=True).encode())
print(h.hexdigest())
PYHASH
)
for deploy in booking-api notifier haproxy postgres-exporter redis-exporter grafana; do
 "${k[@]}" patch deployment "$deploy" --type=merge -p "{\"spec\":{\"template\":{\"metadata\":{\"annotations\":{\"booking/credentials-hash\":\"$SECRET_HASH\"}}}}}"
done
for deploy in booking-api notifier haproxy postgres-exporter redis-exporter prometheus grafana; do
 "${k[@]}" rollout status "deployment/$deploy" --timeout=5m
done
"${k[@]}" rollout status daemonset/node-exporter --timeout=5m
# BOOKING_UPSTREAM_READY_V1
bash "$ROOT/scripts/wait-booking-api.sh" "$PROFILE"
forward() {
 local service=$1 local_port=$2 remote_port=$3 pid_file="$STATE/$1.pid"
 if [[ -f "$pid_file" ]]; then
  local pid; pid=$(cat "$pid_file")
  if kill -0 "$pid" 2>/dev/null && [[ -r "/proc/$pid/cmdline" ]] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -Fq -- '-n booking port-forward'; then
   echo "Доступ к $service уже открыт."; return
  fi
 fi
 if [[ -n "$(ss -H -ltn "sport = :$local_port")" ]]; then
  echo "Порт $local_port занят. Не завершаем чужой процесс. Освободите порт и повторите запуск." >&2; exit 1
 fi
 nohup kubectl --context "$PROFILE" -n booking port-forward --address 127.0.0.1 "svc/$service" "$local_port:$remote_port" >"$STATE/$service-forward.log" 2>&1 < /dev/null 9>&- &
 echo "$!" > "$pid_file"
 sleep 1
 kill -0 "$(cat "$pid_file")" 2>/dev/null || { cat "$STATE/$service-forward.log" >&2; exit 1; }
}
forward haproxy 8080 8443
forward prometheus 9090 9090
forward grafana 13000 3000
sleep 2
HEALTH_CODE=$(curl --noproxy '*' -sS --max-time 10 --cacert "$STATE/tls/ca.crt" -o "$STATE/health.json" -w '%{http_code}' https://localhost:8080/health)
if [[ "$HEALTH_CODE" == 429 ]]; then
 echo 'Вход доступен, квота WAF исчерпана. Перед проверками выдержать 60 секунд без запросов.'
elif [[ "$HEALTH_CODE" == 200 ]]; then
 python3 - "$STATE/health.json" <<'PYHEALTH'
import json,sys
v=json.load(open(sys.argv[1]))
if any(v.get(k)!='ok' for k in ['postgres','redis','rabbitmq']):raise SystemExit('API доступен, но одна из зависимостей не готова: '+str(v))
print('PostgreSQL, Redis, RabbitMQ: ok')
PYHEALTH
else
 echo "API вернул HTTP $HEALTH_CODE. Детали в $STATE/health.json" >&2
 exit 1
fi
printf '\nЗапуск завершен.\nAPI: https://localhost:8080\nGrafana: http://localhost:13000/d/slot-booking/slot-booking\nPrometheus: http://localhost:9090/targets\nЛогин Grafana: admin. Пароль — в локальном файле %s/grafana.password\n' "$STATE"
printf 'Проверка: bash scripts/check.sh\nОстановка: bash scripts/stop.sh\n'
