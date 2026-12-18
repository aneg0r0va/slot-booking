# ДЗ 7. Встроенные меры защиты

Стенд ДЗ 7 разворачивается в namespace `booking-hw7` существующего minikube.
Он использует конфигурацию ДЗ 6, два пода API и свои экземпляры PostgreSQL, Redis
и RabbitMQ. Образ приложения с настройками ДЗ 7 обозначен `slot-booking:homework-7`.

```text
Клиент → HTTPS → HAProxy → mTLS → Go API → PostgreSQL / Redis / RabbitMQ
```

## Роли и пользователи

| Роль | Доступ |
|---|---|
| `admin` | Создаёт пользователей через `POST /users`, меняет их роли через `PUT /users/{name}/role`, управляет всеми бронями |
| `member` | Создаёт бронь от своего имени, читает и отменяет только свои брони |
| `viewer` | Читает брони. Операции записи запрещены |

Администратор при создании пользователя передаёт JSON с полями `name` и `role`.
Сервер выдаёт случайный токен один раз. В PostgreSQL хранится его хеш и роль
учётной записи. Клиент передаёт `Authorization: Bearer <токен>`. Роль читается
на каждом запросе, поэтому смена роли действует на уже выданный токен. При
создании брони API использует ID из проверенной учётной записи. Старые записи
ДЗ 5 имеют свободную строку `user_id` и не привязываются автоматически к новым
пользователям. Они доступны администратору и роли `viewer`.

## ACL и TLS

HAProxy удаляет пользовательское значение `X-Booking-Client-IP` и записывает в
заголовок IP TCP-клиента. API доверяет заголовку только после mTLS-проверки
сертификата HAProxy с именем `booking-gateway`. HAProxy проверяет сертификат
API с именем `booking-api`. Внешний HTTPS слушает порт 8443, минимальная версия
TLS — 1.2. Активные проверки HAProxy тоже идут по mTLS.

IP-фильтрация выполняется в Go. В `kustomization.yaml` задаются
`BOOKING_ALLOW_CIDRS` и `BOOKING_DENY_CIDRS` через запятую. Запрет имеет
приоритет. При пустом allowlist проходят адреса вне denylist, при непустом
проходят только входящие в allowlist. Некорректный адрес отклоняется.
Профиль по умолчанию разрешает `127.0.0.1` и `::1` для `kubectl port-forward`.
В такой схеме HAProxy видит адрес локального туннеля. При прямом доступе в
кластер он видит фактический IP своего TCP-клиента.

TLS защищает путь до Go API. Соединения API с PostgreSQL, Redis и RabbitMQ
используют конфигурацию учебного стенда ДЗ 6.

## Запуск и проверка в WSL

Из корня проекта. Нужны запущенный minikube, Docker, kubectl, OpenSSL, curl и Python 3.
Каталог `~/.slot-booking-hw7` содержит CA, закрытые ключи и токен администратора.

```bash
bash homework-7/deploy.sh ~/.slot-booking-hw7
kubectl --context booking-hw6 -n booking-hw7 port-forward svc/haproxy 18443:8443
```

Во втором терминале, также из корня:

```bash
set -o pipefail
mkdir -p homework-7-results
bash homework-7/verify.sh ~/.slot-booking-hw7 | tee homework-7-results/verification.txt
kubectl --context booking-hw6 -n booking-hw7 get pods -o wide > homework-7-results/pods.txt
```

Для проверки ACL с другого сетевого адреса запустите временный curl-под в
том же namespace. TLS проверяется по CA, а HTTP-заголовок с адресом loopback
позволяет одновременно проверить, что HAProxy подставил адрес пода. Ожидается
`403`:

```bash
kubectl --context booking-hw6 -n booking-hw7 run hw7-acl-check --rm -i \
  --restart=Never --image=curlimages/curl:8.14.1 --command -- sh -c '
  cat > /tmp/ca.crt
  curl -fsS --cacert /tmp/ca.crt \
    --connect-to localhost:8443:haproxy:8443 \
    -H "X-Booking-Client-IP: 127.0.0.1" https://localhost:8443/health
' < ~/.slot-booking-hw7/tls/ca.crt
```

Команда проверки ACL намеренно использует `curl -f`: код процесса будет
ненулевым при ожидаемом HTTP 403. Для разрешённого запроса `verify.sh`
проверяет HTTP 200 через локальный туннель.

## Замена и отзыв сертификатов

Учебная CA выпускает отдельные сертификаты для HTTPS, Go API и клиентской
аутентификации HAProxy. Листовые сертификаты действуют 30 дней.
Проверить сроки можно так:

```bash
openssl x509 -in ~/.slot-booking-hw7/tls/localhost.crt -noout -enddate
```

При плановой замене или компрометации ключа сгенерируйте новый комплект
с новой CA. У этого стенда отзыв реализуется **удалением старой CA из
доверенных** у HAProxy, Go API и клиентов. Одна перевыпущенная запись при
сохранении прежней CA оставила бы старый сертификат действующим.
Переключение ниже предусматривает окно недоступности:

1. Выпустите новый комплект в соседний каталог. Сохраните текущий только в
   защищённом месте, если требуется аудит инцидента.
2. Остановите HAProxy и API. Установите новые Secrets и поднимите оба
   Deployment, чтобы они прочитали новые ключи.
3. Замените старую CA у клиентов. Проверьте успешное соединение с новой CA
   и ошибку проверки цепочки со старой. Внешний HTTPS и mTLS должны работать
   уже с новым комплектом.

```bash
bash homework-7/issue-certs.sh ~/.slot-booking-hw7/tls-next
k=(kubectl --context booking-hw6 -n booking-hw7)
"${k[@]}" scale deploy/haproxy deploy/booking-api --replicas=0
"${k[@]}" rollout status deploy/haproxy --timeout=3m
"${k[@]}" rollout status deploy/booking-api --timeout=3m
bash homework-7/install-tls.sh ~/.slot-booking-hw7/tls-next
"${k[@]}" scale deploy/booking-api --replicas=2
"${k[@]}" rollout status deploy/booking-api --timeout=5m
"${k[@]}" scale deploy/haproxy --replicas=1
"${k[@]}" rollout status deploy/haproxy --timeout=5m
```

Проверьте новую CA через port-forward, затем сделайте её рабочим комплектом
в каталоге `~/.slot-booking-hw7/tls` перед следующим вызовом `deploy.sh`.
Закрытые ключи, CA-ключ и токены хранятся вне репозитория.
