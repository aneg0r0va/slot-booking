# ДЗ 9. Технический мониторинг

Prometheus опрашивает цели каждые 10 секунд и сохраняет все серии,
отдаваемые настроенными эндпоинтами. Grafana использует Prometheus как
источник данных и автоматически загружает дашборд «Slot Booking — мониторинг».

| Компонент текущего стенда | Сбор метрик |
| --- | --- |
| Linux-узлы minikube | Node Exporter как DaemonSet |
| PostgreSQL | PostgreSQL Exporter с отдельной ролью `pg_monitor` |
| Redis | Redis Exporter |
| RabbitMQ | Встроенный плагин `rabbitmq_prometheus` |
| HAProxy и WAF | Встроенный Prometheus exporter HAProxy |
| Две реплики Go API | Сбор с каждого пода по DNS headless Service |
| Notifier | Собственный экспортёр Go |
| Prometheus и Grafana | Собственные эндпоинты `/metrics` |

HAProxy обслуживает вход в стенд ДЗ 9. Nginx относится к прежнему
варианту Docker Compose. Linux-метрики относятся к узлам Kubernetes,
которые запускает minikube, и не описывают Windows-хост.

## Метрики приложения

- `booking_http_requests_total` — количество запросов Go API по методу, шаблону маршрута и коду ответа.
- `booking_http_request_duration_seconds` — гистограмма времени обработки запроса. Дашборд считает p95 из её бакетов.
- `booking_cache_lookups_total` — попадания, промахи и ошибки чтения Redis.
- `booking_notifications_acknowledged_total` — события, подтверждённые notifier после обработки.

HTTP-метрики не используют ID брони, IP, токены или исходный URL в метках.
Ответы WAF до Go API видны по отдельным метрикам HAProxy.
Эндпоинты Go на порту 9091 и HAProxy на 8404 доступны через внутренние
сервисы Kubernetes. Внешний HTTPS обслуживается на прежнем порту 8443.

## Запуск в WSL

Из корня распакованного проекта. При необходимости запустите профиль:

```bash
minikube start -p booking-hw6 --driver=docker --cpus=2 --memory=4096 --kubernetes-version=v1.35.0
```

```bash
kubectl --context booking-hw6 wait --for=condition=Ready node/booking-hw6 --timeout=180s
bash homework-9/deploy.sh "$HOME/.slot-booking-hw9"
```

Стенд разворачивается в namespace `booking-hw9`. Секреты генерируются
при развёртывании. На учебном стенде Prometheus хранит метрики до двух
дней в томе `emptyDir`, поэтому при пересоздании его пода история исчезнет.
Дашборд и источник данных восстанавливаются из конфигурации.

Оставьте три команды проброса портов открытыми в отдельных терминалах:

```bash
kubectl --context booking-hw6 -n booking-hw9 port-forward svc/prometheus 19090:9090
kubectl --context booking-hw6 -n booking-hw9 port-forward svc/grafana 13000:3000
kubectl --context booking-hw6 -n booking-hw9 port-forward svc/haproxy 18445:8443
```

- **Prometheus** — `http://localhost:19090/targets`. У задания `booking-api` видны две отдельные цели.
- **Grafana** — `http://localhost:13000/d/slot-booking/slot-booking`. Имя пользователя `admin`. Получите пароль из Kubernetes в своём терминале:

```bash
kubectl --context booking-hw6 -n booking-hw9 get secret grafana-admin \
  -o jsonpath='{.data.password}' | base64 -d
printf '\n'
```

## Проверка

Команда создаёт временную бронь, читает её дважды и отменяет. Обычно
два чтения показывают `X-Cache: MISS`, затем `X-Cache: HIT`. Нотификатор
подтверждает события о создании и отмене.

```bash
set -o pipefail
mkdir -p homework-9-results
bash homework-9/demo.sh "$HOME/.slot-booking-hw9"
python3 homework-9/verify.py http://localhost:19090 | tee homework-9-results/verification.txt
kubectl --context booking-hw6 -n booking-hw9 get pods -o wide > homework-9-results/pods.txt
```

Скрипт проверяет доступность целей, наличие инфраструктурных серий,
увеличение счётчиков приложения и наличие гистограммы. Данные появятся
после очередного опроса целей. Фактический результат облачной проверки
приведён в [RESULTS.md](RESULTS.md).
