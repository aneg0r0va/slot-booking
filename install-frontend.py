#!/usr/bin/env python3
"""Install the UI into the existing integrated project; preserve its current files."""
import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent


def transform_routes(text):
    old = '\tmux.HandleFunc("GET /{$}", func(w http.ResponseWriter, r *http.Request) {\n\t\tfmt.Fprint(w, "hello-world")\n\t})'
    new = '\tmux.HandleFunc("GET /{$}", serveFrontend)\n\tmux.HandleFunc("GET /ui/app.js", serveFrontend)\n\tmux.HandleFunc("GET /ui/style.css", serveFrontend)'
    if old in text:
        text = text.replace(old, new, 1)
    elif new not in text:
        raise RuntimeError("handlers.go: главная страница отличается от ожидаемой; файл не изменен")
    health = '\tmux.HandleFunc("GET /health", h.health)'
    routes = '\tmux.HandleFunc("GET /bookings", h.security.require(h.listBookings, "admin", "member", "viewer"))\n\tmux.HandleFunc("GET /session", h.security.require(h.sessionInfo, "admin", "member", "viewer"))'
    if routes not in text:
        if text.count(health) != 1 or '"GET /bookings"' in text or '"GET /session"' in text:
            raise RuntimeError("handlers.go: конфликт новых маршрутов; файл не изменен")
        text = text.replace(health, health+'\n'+routes, 1)
    return text


def transform_docker(text):
    if "COPY frontend/ ./frontend/" in text:
        return text
    anchor = "RUN CGO_ENABLED=0 go build -o /server ."
    if text.count(anchor) != 1:
        raise RuntimeError("Dockerfile: не найден ожидаемый шаг сборки")
    return text.replace(anchor, "COPY frontend/ ./frontend/\n"+anchor, 1)


def transform_waf(text):
    pattern = r"(?m)^(\s*acl read_path path)([^\n]*)$"
    matches = list(re.finditer(pattern,text))
    if len(matches) != 1:
        raise RuntimeError("HAProxy: не найдена единственная read_path ACL")
    m = matches[0]
    paths = m[2].split()
    for path in ["/bookings", "/session", "/ui/app.js", "/ui/style.css"]:
        if path not in paths:
            paths.append(path)
    return text[:m.start()]+m[1]+" "+" ".join(paths)+text[m.end():]


def transform_start(text):
    if "*Path('frontend').glob('*')" in text:
        return text
    anchor = "*Path('.').glob('*.go'),"
    if text.count(anchor) != 1:
        raise RuntimeError("start.sh: не найдена ожидаемая формула тега образа")
    return text.replace(anchor, anchor+"*Path('frontend').glob('*'),", 1)


def install():
    required = ["handlers.go", "Dockerfile", "homework-8/haproxy.cfg", "scripts/start.sh",
                "frontend.go", "frontend/index.html", "frontend/app.js", "frontend/style.css",
                "deploy/integrated/kustomization.yaml"]
    missing = [name for name in required if not (ROOT/name).is_file()]
    if missing:
        raise RuntimeError("Распакуйте пакет в корень общего проекта. Отсутствуют: "+", ".join(missing))
    start = ROOT/"scripts/start.sh"
    text = start.read_text()
    if "# BVS_HOMEWORK_10_WRAPPER" in text:
        refs = re.findall(r'\$ROOT/scripts/(start\.before-hw10-[a-f0-9]+\.sh)',text)
        if len(refs) != 1 or not (ROOT/"scripts"/refs[0]).is_file():
            raise RuntimeError("Не найден основной скрипт запуска под оберткой этапа 10")
        start = ROOT/"scripts"/refs[0]
    specs = [(ROOT/"handlers.go",transform_routes),(ROOT/"Dockerfile",transform_docker),
             (ROOT/"homework-8/haproxy.cfg",transform_waf),(start,transform_start)]
    changes = []
    # Validate all anchors before any mutation.
    for path, transform in specs:
        before = path.read_text()
        after = transform(before)
        if before != after:
            changes.append((path,before,after))
    if not changes:
        print("Фронтенд уже подключен. Запуск: bash scripts/start.sh")
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = ROOT/".frontend-backups"/stamp
    backup.mkdir(parents=True,exist_ok=False)
    manifest = []
    for path,before,after in changes:
        relative = path.relative_to(ROOT)
        copy = backup/relative
        copy.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(path,copy)
        manifest.append({"path":str(relative),"before_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
                         "after_sha256":hashlib.sha256(after.encode()).hexdigest()})
    (backup/"manifest.json").write_text(json.dumps(manifest,indent=2))
    for path,before,after in changes:
        temp = path.with_name(path.name+".frontend.tmp")
        temp.write_text(after)
        temp.chmod(path.stat().st_mode)
        temp.replace(path)
        print("Обновлен "+str(path.relative_to(ROOT)))
    ignore = ROOT/".gitignore"
    old = ignore.read_text() if ignore.exists() else ""
    if "/.frontend-backups/" not in old.splitlines():
        ignore.write_text(old.rstrip()+"\n/.frontend-backups/\n")
    print("Исходные файлы сохранены: "+str(backup.relative_to(ROOT)))
    print("Теперь выполните: bash scripts/start.sh")
    print("Интерфейс: https://localhost:8080/")


if __name__ == "__main__":
    try:
        install()
    except (OSError,RuntimeError) as e:
        print("ERROR:",e,file=sys.stderr)
        sys.exit(1)
