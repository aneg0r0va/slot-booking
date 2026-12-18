# Результаты проверки ДЗ 9

Интеграционный прогон выполнен в Docker. Использовались конфигурация
Prometheus из проекта, две реплики Go API, notifier, HAProxy с WAF и mTLS,
PostgreSQL, Redis, RabbitMQ, Node Exporter и Grafana.

Prometheus достиг состояния UP для 10 целей в 9 заданиях сбора.
У booking-api было две отдельные активные цели. PostgreSQL Exporter
подключился под ролью booking_monitor, Redis Exporter получил метрики
из Redis, RabbitMQ отдал встроенные метрики через свой плагин.

При проверке создали одну тестовую бронь, прочитали её дважды и отменили.
В ответах получены X-Cache: MISS и HIT. Prometheus увидел по одному
промаху и попаданию, счётчик HTTP, гистограмму задержки и два
подтверждённых события в notifier.

Grafana 12.1.1 загрузила дашборд с 11 панелями и подключилась к Prometheus.
Запрос каждой панели вернул серии. Запрос из Grafana к метрике up
подтвердил наличие двух реплик Go API.

Также прошли go test ./..., promtool check config, haproxy -c и валидация
27 объектов по схемам Kubernetes 1.35. Фактический прогон в minikube
пользователя выполняется по инструкции.
