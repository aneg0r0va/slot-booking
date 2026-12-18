#!/usr/bin/env bash
# Проверка сетевых правил общего стенда на реальных портах Compose.
# Пробные поды получают те же app-метки, но никогда не становятся Ready:
# они не включаются в endpoints рабочего API/HAProxy и не получают запросов.
set -euo pipefail
umask 077
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
PROFILE=${MINIKUBE_PROFILE:-booking-hw6}
RUN_ID="$(date +%s)-$RANDOM"
RUN_DIR="integration-results/network-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$RUN_DIR"
exec > >(tee "$RUN_DIR/verification.txt") 2>&1
k=(kubectl --context "$PROFILE" -n booking)
names=()
for role in api notifier gateway guest; do names+=("netprobe-$role-$RUN_ID"); done
cleanup() {
 "${k[@]}" delete pod "${names[@]}" --ignore-not-found --wait=false >/dev/null 2>&1 ||
  printf 'Не удалось удалить тестовые поды; их имена: %s\n' "${names[*]}" >&2
}
trap cleanup EXIT
"${k[@]}" get namespace booking >/dev/null
python3 - "$RUN_ID" <<'PY' | "${k[@]}" apply -f -
import json,sys
run=sys.argv[1]
items=[]
for role,app in [('api','booking-api'),('notifier','notifier'),('gateway','haproxy'),('guest','netprobe-guest')]:
 items.append({'apiVersion':'v1','kind':'Pod','metadata':{'name':f'netprobe-{role}-{run}','labels':{'app':app,'booking-netprobe':run}},'spec':{'automountServiceAccountToken':False,'restartPolicy':'Never','containers':[{'name':'probe','image':'python:3.12-alpine','imagePullPolicy':'IfNotPresent','command':['python3','-c','import time;time.sleep(600)'],'readinessProbe':{'exec':{'command':['python3','-c','raise SystemExit(1)']},'periodSeconds':2},'resources':{'requests':{'cpu':'10m','memory':'16Mi'},'limits':{'memory':'64Mi'}}}]}})
print(json.dumps({'apiVersion':'v1','kind':'List','items':items}))
PY
for pod in "${names[@]}"; do
 if ! "${k[@]}" wait --for=jsonpath='{.status.phase}'=Running "pod/$pod" --timeout=180s; then
  "${k[@]}" get pods -l "booking-netprobe=$RUN_ID" -o wide
  echo 'Тест не выполнен: тестовый контейнер не запущен.' >&2
  exit 1
 fi
done
# Confirm that no test pod can be used as a production Service endpoint.
"${k[@]}" get pods -l "booking-netprobe=$RUN_ID" -o json | python3 -c '
import json,sys
for pod in json.load(sys.stdin)["items"]:
 if any(c["type"]=="Ready" and c["status"]=="True" for c in pod["status"].get("conditions",[])):
  raise SystemExit("Остановка: пробный под неожиданно стал Ready")
'
check_role() {
 local role=$1
 "${k[@]}" exec -i "netprobe-$role-$RUN_ID" -- python3 - "$role" <<'PY'
import socket,sys,time
role=sys.argv[1]
targets=[('PostgreSQL','10.1.3.10',5432),('Redis','10.1.3.11',6379),('RabbitMQ','10.1.3.12',5672)]
allowed={'api':{5432,6379,5672},'notifier':{5672},'gateway':set(),'guest':set()}[role]
for name,host,port in targets:
 want=port in allowed
 reached=False
 # Allow time for policy programming on newly created pods.
 for attempt in range(4 if want else 1):
  try:
   with socket.create_connection((host,port),timeout=2):pass
   reached=True
   break
  except OSError:
   if want and attempt<3:time.sleep(1)
 if reached!=want:
  print(f'FAIL {role} -> {name}:{port}: '+('связь открыта, ожидался запрет' if reached else 'связь закрыта, ожидалось разрешение'),flush=True)
  sys.exit(1)
 print(f'PASS {role} -> {name}:{port}: '+('разрешено' if want else 'запрещено'),flush=True)
PY
}
check_role api
check_role notifier
check_role gateway
check_role guest
# Repeat positive checks so outages are not mistaken for successful isolation.
echo 'Повторная проверка доступности сервисов:'
check_role api
"${k[@]}" get networkpolicy > "$RUN_DIR/policies.txt"
echo 'RESULT: INTEGRATED_NETWORK_RULES_PASSED'
printf 'Отчеты: %s\n' "$RUN_DIR"
echo 'Проверено разграничение доступа в namespace booking; аудит всех namespaces и учетных прав этим не заменяется.'
