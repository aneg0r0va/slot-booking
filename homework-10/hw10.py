#!/usr/bin/env python3
"""Start/stop/prove the security-monitoring addon for the integrated booking stand."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from graylog_api import API, PREFIX, provision, search
from logs import collect, epoch, now, run

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATE = Path(os.environ.get("BOOKING_STATE_DIR", str(Path.home()/".slot-booking-integrated"))).expanduser().resolve()
SEC = STATE / "security"
PROFILE = os.environ.get("MINIKUBE_PROFILE", "booking-hw6")
NAMESPACE = "booking"


def prepare():
    if STATE == ROOT or ROOT in STATE.parents:
        raise RuntimeError("BOOKING_STATE_DIR должен находиться вне репозитория")
    SEC.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(SEC, 0o700)


@contextlib.contextmanager
def lock():
    prepare()
    with (SEC/"lifecycle.lock").open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Другой запуск/остановка мониторинга еще выполняется") from None
        yield


def private_file(path, content):
    with open(path, "x", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(content)


def credentials():
    prepare()
    paths = [SEC/"graylog.password", SEC/"compose.env"]
    if any(p.exists() for p in paths) and not all(p.exists() for p in paths):
        raise RuntimeError("Неполный комплект секретов Graylog; сохраненные секреты автоматически не заменяем")
    if not paths[0].exists():
        password = secrets.token_urlsafe(24)
        private_file(paths[0], password+"\n")
        private_file(paths[1], "GRAYLOG_PASSWORD_SECRET="+secrets.token_hex(48)+"\n"
                     "GRAYLOG_ROOT_PASSWORD_SHA2="+hashlib.sha256(password.encode()).hexdigest()+"\n")
    return paths[0].read_text().strip()


def compose(*args):
    env = os.environ.copy()
    # Keep only values from our private env file, even if caller exported older Graylog variables.
    for key in ("GRAYLOG_PASSWORD_SECRET", "GRAYLOG_ROOT_PASSWORD_SHA2"):
        env.pop(key, None)
    subprocess.run(["docker", "compose", "--env-file", str(SEC/"compose.env"),
                    "-f", str(HERE/"compose.yml"), *args], env=env, check=True)


def api():
    return API((SEC/"graylog.password").read_text().strip())


def check_tools():
    for tool in ("docker", "kubectl", "python3"):
        if not shutil.which(tool):
            raise RuntimeError("Не найдена программа: "+tool)
    run(["docker", "info"])
    run(["docker", "compose", "version"])
    run(["kubectl", "--context", PROFILE, "-n", NAMESPACE, "get", "deployment", "notifier"])


def collector_running():
    pid_file = SEC/"collector.pid"
    try:
        pid = int(pid_file.read_text())
        args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        expected = [sys.executable.encode(), str(HERE/"hw10.py").encode(), b"collect"]
        return pid if args[:3] == expected else None
    except (ValueError, FileNotFoundError, ProcessLookupError):
        return None


def start():
    with lock():
        check_tools()
        password = credentials()
        # Existing containers already holding our own ports are valid for repeat start.
        raw, _ = run(["docker", "compose", "--env-file", str(SEC/"compose.env"),
                      "-f", str(HERE/"compose.yml"), "ps", "--format", "json"])
        existing = bool(raw.strip() and raw.strip() != "[]")
        if not existing:
            for port in (19000, 12202, 18025):
                with socket.socket() as sock:
                    try:
                        sock.bind(("127.0.0.1", port))
                    except OSError:
                        raise RuntimeError(f"Порт {port} занят; чужой процесс не останавливаем") from None
        compose("config", "--quiet")
        print("Запуск Graylog, его хранилищ и локальной почты…", flush=True)
        compose("up", "-d")
        client = API(password)
        deadline = time.monotonic()+600
        last_report = 0
        while True:
            try:
                client.call("GET", "/system")
                break
            except (OSError, RuntimeError):
                if time.monotonic() > deadline:
                    raise RuntimeError("Graylog не стал доступен за 10 минут. См. команду logs в README; тома сохранены") from None
                if time.monotonic()-last_report > 30:
                    print("Ожидание API Graylog…", flush=True)
                    last_report = time.monotonic()
                time.sleep(3)
        configured = provision(client)
        (SEC/"configuration.json").write_text(json.dumps(configured, indent=2))
        if not collector_running():
            with (SEC/"collector.log").open("ab") as logfile:
                p = subprocess.Popen([sys.executable, str(HERE/"hw10.py"), "collect"],
                                     stdin=subprocess.DEVNULL, stdout=logfile, stderr=logfile,
                                     start_new_session=True, close_fds=True)
            (SEC/"collector.pid").write_text(str(p.pid))
        time.sleep(1)
        if not collector_running():
            raise RuntimeError("Сборщик завершился; журнал: "+str(SEC/"collector.log"))
        # Confirm actual ingestion, not merely a listening web port.
        deadline = time.monotonic()+120
        while True:
            try:
                if search(client, "bvs_project:slot-booking AND event_type:collector_heartbeat", 180)["total_results"] > 0:
                    break
            except (OSError, RuntimeError):
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("Сборщик запущен, но heartbeat не найден в Graylog. Проверьте collector.log и System / Inputs")
            time.sleep(3)
        print("Graylog: http://localhost:19000/ (admin)")
        print("Пароль: "+str(SEC/"graylog.password"))
        print("Уведомления: http://localhost:18025/")
        print("Проверка: python3 homework-10/hw10.py verify")


def stop():
    with lock():
        pid = collector_running()
        if pid:
            os.kill(pid, signal.SIGTERM)
            deadline = time.monotonic()+40
            while collector_running() and time.monotonic() < deadline:
                time.sleep(0.2)
            if collector_running():
                raise RuntimeError("Сборщик еще завершает чтение; повторите остановку через несколько секунд")
        (SEC/"collector.pid").unlink(missing_ok=True)
        if (SEC/"compose.env").exists():
            compose("stop")
        print("Мониторинг ИБ остановлен. Журналы, секреты и тома сохранены.")


def mail_messages():
    with urllib.request.urlopen("http://127.0.0.1:18025/api/v1/messages", timeout=10) as r:
        return json.load(r)["messages"]


def verify():
    client = api()
    failures = []
    report = []

    def check(name, ok):
        line = ("PASS " if ok else "FAIL ")+name
        print(line, flush=True)
        report.append(line)
        if not ok:
            failures.append(name)

    check("Collector process", bool(collector_running()))
    status_path = SEC/"collector-status.json"
    status = json.loads(status_path.read_text()) if status_path.exists() else {}
    check("Collector status updated in last 90s", time.time()-epoch(status.get("timestamp", "1970-01-01T00:00:00Z")) < 90)
    check("All discovered log sources readable", bool(status) and not status.get("read_errors"))
    check("Outbox has fewer than 100 pending messages", status.get("pending", 100000) < 100)
    check("Required application components available", bool(status.get("components")) and all(status["components"].values()))
    expected = ["booking-api", "notifier", "haproxy", "postgres", "redis", "rabbitmq", "pg-backup",
                "prometheus", "grafana", "node-exporter", "postgres-exporter", "redis-exporter",
                "graylog", "opensearch", "mongodb", "mailpit", "log-collector"]
    for component in expected:
        count = search(client, f'bvs_project:slot-booking AND component:"{component}"', 0)["total_results"]
        check(f"Logs / {component} ({count})", count > 0)
    defs = client.call("GET", "/events/definitions?page=1&per_page=100")["event_definitions"]
    ours = [d for d in defs if d["title"].startswith(PREFIX)]
    check("Exactly two enabled rules with notifications",
          len(ours) == 2 and all(d.get("notifications") and d.get("state") == "ENABLED" for d in ours))
    config = json.loads((SEC/"configuration.json").read_text())
    stream_id = config["stream_id"]
    streams = client.call("GET", "/streams")["streams"]
    s = next((x for x in streams if x["id"] == stream_id), {})
    check("Project log stream active", bool(s) and not s.get("disabled", True))
    index = client.call("GET", "/system/indices/index_sets/"+s["index_set_id"]) if s else {}
    check("Retention: three indexes, 100 MiB rotation", index.get("retention_strategy", {}).get("max_number_of_indices") == 3
          and index.get("rotation_strategy", {}).get("max_size") == 100*1024*1024)
    messages = mail_messages()
    for label in ("ALERT - component failure", "WARNING - repeated access rejection"):
        check("Delivered email / "+label, any(m.get("Subject") == PREFIX+label for m in messages))
    results = ROOT/"homework-10-results"
    results.mkdir(exist_ok=True)
    file = results/(dt.datetime.now().strftime("%Y%m%d-%H%M%S")+"-verification.txt")
    file.write_text("\n".join(report)+"\n")
    if failures:
        raise RuntimeError("Не пройдены проверки: "+", ".join(failures)+". Выполните demo и повторите verify")


def wait_mail(client, subject, seen, timeout=180):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        for m in mail_messages():
            if m.get("Subject") == PREFIX+subject and m.get("ID") not in seen:
                print("PASS delivered: "+m["Subject"], flush=True)
                return
        time.sleep(3)
    raise RuntimeError("Новое письмо не доставлено: "+subject+". Проверьте Alerts / Events и journal Graylog")


def demo():
    if not collector_running():
        raise RuntimeError("Сначала запустите мониторинг")
    client = api()
    def terminate(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    # Required prerequisites are checked before changing the notifier replica count.
    dep = json.loads(run(["kubectl", "--context", PROFILE, "-n", NAMESPACE,
                          "get", "deployment", "notifier", "-o", "json"])[0])
    replicas = dep["spec"].get("replicas", 1)
    if replicas < 1:
        raise RuntimeError("Notifier уже остановлен; сначала восстановите обычное состояние")
    status = json.loads((SEC/"collector-status.json").read_text())
    if not all(status["components"].values()):
        raise RuntimeError("В стенде уже есть недоступные компоненты; сначала устраните их сбои")
    # Do not let a previous demo's grace period make repeated demonstrations misleading.
    print("Повторный demo запускайте через 3 минуты после предыдущего; дубликаты подавляются на 120 с.", flush=True)
    before = {m["ID"] for m in mail_messages()}
    print("ALERT: временно останавливаем notifier; число реплик восстановится в finally.", flush=True)
    k = ["kubectl", "--context", PROFILE, "-n", NAMESPACE]
    try:
        run(k+["scale", "deployment/notifier", "--replicas=0"])
        wait_mail(client, "ALERT - component failure", before)
    finally:
        run(k+["scale", "deployment/notifier", f"--replicas={replicas}"])
        run(k+["rollout", "status", "deployment/notifier", "--timeout=180s"], timeout=190)
        print("Notifier восстановлен.", flush=True)
    # SIGINT and SIGTERM go through finally. SIGKILL / host shutdown cannot be handled.
    ca = STATE/"tls"/"ca.crt"
    import ssl
    context = ssl.create_default_context(cafile=str(ca))
    before = {m["ID"] for m in mail_messages()}
    print("WARNING: три GET /bookings/1 без токена через штатный TLS/WAF-вход.", flush=True)
    for _ in range(3):
        req = urllib.request.Request("https://localhost:8080/bookings/1")
        try:
            with urllib.request.urlopen(req, context=context, timeout=10) as response:
                code = response.status
        except urllib.error.HTTPError as e:
            code = e.code
        print("HTTP", code, flush=True)
        if code not in (401, 403, 429):
            raise RuntimeError(f"Ожидался отказ доступа или rate limit, получен HTTP {code}")
    wait_mail(client, "WARNING - repeated access rejection", before)
    results = ROOT/"homework-10-results"
    results.mkdir(exist_ok=True)
    (results/"demo.json").write_text(json.dumps({
        "completed_at": now(), "notifier_replicas_restored": replicas,
        "emails": [{"id": m["ID"], "subject": m["Subject"]} for m in mail_messages()
                   if m.get("Subject", "").startswith(PREFIX)],
    }, ensure_ascii=False, indent=2))
    print("Оба новых уведомления подтверждены в Mailpit. Теперь выполните verify.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "collect", "verify", "demo", "status", "logs"])
    action = parser.parse_args().action
    os.umask(0o077)
    prepare()
    if action == "collect":
        with (SEC/"collector.lock").open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            stopped = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: stopped.set())
            signal.signal(signal.SIGINT, lambda *_: stopped.set())
            collect(ROOT, STATE, PROFILE, NAMESPACE, stopped)
    elif action == "start":
        start()
    elif action == "stop":
        stop()
    elif action == "verify":
        verify()
    elif action == "demo":
        demo()
    elif action == "logs":
        compose("logs", "--tail=100", "graylog", "opensearch")
    else:
        print("Collector:", "running" if collector_running() else "stopped")
        p = SEC/"collector-status.json"
        if p.exists():
            print(p.read_text())


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
