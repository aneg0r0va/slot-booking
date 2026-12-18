# ДЗ 6. Балансировка API бронирования

Клиент → HAProxy → два пода Go API → общие PostgreSQL, Redis и RabbitMQ.

HAProxy распределяет HTTP-запросы по Round Robin и проверяет каждую реплику через `/health`. Headless Service публикует IP готовых подов через DNS. В логе HAProxy поле `booking_api/appN` показывает, какой бэкенд принял запрос. Прокси не повторяет запросы при ошибке соединения, чтобы не дублировать операции записи.

Для стенда используются отдельный профиль minikube и namespace `booking-hw6`. База и брокер хранят тестовые данные в пределах жизненного цикла своих подов. Сегментация на основе IP и резервное копирование ДЗ 5 относятся к прежнему стенду Docker Compose.

## Запуск из WSL 2

Нужны Docker, minikube, kubectl, OpenSSL и k6. Выполняйте команды из корня проекта. Образ API собирается из того же Go-кода, что и для Compose.

```bash
docker info
minikube start -p booking-hw6 --driver=docker --cpus=2 --memory=4096
docker build --target kubernetes -t slot-booking:homework-6 .
minikube image load -p booking-hw6 slot-booking:homework-6

kubectl --context booking-hw6 apply -f homework-6/namespace.yaml
if ! kubectl --context booking-hw6 -n booking-hw6 get secret booking-credentials >/dev/null 2>&1; then
  kubectl --context booking-hw6 -n booking-hw6 create secret generic booking-credentials \
    --from-literal=POSTGRES_USER=slotuser \
    --from-literal=POSTGRES_DB=slotdb \
    --from-literal=POSTGRES_PASSWORD="$(openssl rand -hex 24)" \
    --from-literal=REDIS_PASSWORD="$(openssl rand -hex 24)" \
    --from-literal=RABBITMQ_USER=slotmq \
    --from-literal=RABBITMQ_PASSWORD="$(openssl rand -hex 24)"
fi
kubectl --context booking-hw6 apply -k homework-6
kubectl --context booking-hw6 -n booking-hw6 rollout status deploy/booking-api --timeout=5m
kubectl --context booking-hw6 -n booking-hw6 rollout status deploy/haproxy --timeout=5m
kubectl --context booking-hw6 -n booking-hw6 port-forward svc/haproxy 18080:8080
```

## Нагрузочный тест

Во втором терминале запустите команды из корня проекта. Тест создаёт бронь, прогревает кэш, читает бронь через HAProxy с целевой скоростью 50 запросов/с в течение 30 секунд и отменяет бронь. Путь чтения преимущественно проходит через Redis.

```bash
set -o pipefail
mkdir -p homework-6-results
kubectl --context booking-hw6 -n booking-hw6 get pods -o wide | tee homework-6-results/pods.txt
k6 run --summary-export homework-6-results/load.json homework-6/load.js 2>&1 | tee homework-6-results/load.txt
kubectl --context booking-hw6 -n booking-hw6 logs deploy/haproxy > homework-6-results/haproxy.log
```

Возьмите ID брони из вывода k6. Подставьте его вместо `123`, чтобы посчитать распределение запросов теста. Сценарий делает один прогревочный GET в дополнение к нагрузочным GET.

```bash
id=123
awk -v id="$id" '$0 ~ "\"GET /bookings/" id " HTTP/" {print $4}' homework-6-results/haproxy.log \
  | sort | uniq -c
```

Для отчёта запишите фактический RPS, p95 и долю ошибок из вывода k6. Сверьте, что есть записи для двух разных `booking_api/appN`. Порог p95 взят из описания SLO проекта. Порог ошибок для этого короткого прогона задан на уровне 1%.
