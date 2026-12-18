#!/usr/bin/env python3
"""Check scrape targets and series through the Prometheus query API."""
import json
import sys
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:19090").rstrip("/")
BASELINE = {
    "booking-api": 2, "notifier": 1, "linux": 1, "postgres": 1, "redis": 1,
    "rabbitmq": 1, "haproxy": 1, "prometheus": 1, "grafana": 1,
}
CHECKS = {
    "Linux CPU": "count(node_cpu_seconds_total)",
    "PostgreSQL": "sum(pg_up)",
    "Redis": "sum(redis_up)",
    "RabbitMQ": "count(rabbitmq_queue_messages_ready)",
    "HAProxy": "count(haproxy_frontend_http_responses_total)",
    "Grafana": "count(grafana_build_info)",
    "Счётчик HTTP": "sum(booking_http_requests_total)",
    "Гистограмма HTTP": "sum(booking_http_request_duration_seconds_count)",
    "Попадания в Redis": 'sum(booking_cache_lookups_total{result="hit"})',
    "Промахи Redis": 'sum(booking_cache_lookups_total{result="miss"})',
    "Подтверждения уведомлений": "sum(booking_notifications_acknowledged_total)",
}
OPENER = build_opener(ProxyHandler({}))


def query(expression):
    address = BASE + "/api/v1/query?" + urlencode({"query": expression})
    with OPENER.open(address, timeout=5) as response:
        value = json.load(response)
    if value["status"] != "success":
        raise RuntimeError(value)
    return value["data"]["result"]


def snapshot():
    sources = {
        "up": {row["metric"]["job"]: int(float(row["value"][1]))
               for row in query("sum by(job) (up)")},
        "total": {row["metric"]["job"]: int(float(row["value"][1]))
                  for row in query("count by(job) (up)")},
    }
    values = {}
    for name, expression in CHECKS.items():
        result = query(expression)
        values[name] = float(result[0]["value"][1]) if result else 0
    return sources, values


def main():
    for _ in range(12):
        try:
            sources, values = snapshot()
        except (OSError, RuntimeError) as exc:
            print(f"Prometheus пока недоступен: {exc}", file=sys.stderr)
            time.sleep(5)
            continue
        healthy = all(sources["up"].get(job, 0) >= minimum
                      and sources["up"].get(job) == sources["total"].get(job)
                      for job, minimum in BASELINE.items())
        if healthy and all(value > 0 for value in values.values()):
            for job in sorted(BASELINE):
                print(f"PASS {job}: {sources['up'][job]}/{sources['total'][job]}")
            for name, value in values.items():
                print(f"PASS {name}: {value:g}")
            return 0
        time.sleep(5)
    if "sources" in locals():
        for job in BASELINE:
            print(f"{job}: {sources['up'].get(job, 0)}/{sources['total'].get(job, 0)}")
        for name, value in values.items():
            print(f"{name}: {value:g}")
    print("Некоторые цели или метрики не прошли проверку.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
