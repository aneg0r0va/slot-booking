#!/usr/bin/env python3
"""Add upstream readiness to the user's existing start script without replacing it."""
import datetime
from pathlib import Path
import re
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
MARKER="# BOOKING_UPSTREAM_READY_V1"
ANCHOR='"${k[@]}" rollout status daemonset/node-exporter --timeout=5m'


def install():
    script=ROOT/"scripts/start.sh"
    helper=ROOT/"scripts/wait-booking-api.sh"
    if not script.is_file() or not helper.is_file():
        raise RuntimeError("Распакуйте пакет в корень проекта, объединив папку scripts")
    content=script.read_text()
    if "# BVS_HOMEWORK_10_WRAPPER" in content:
        refs=re.findall(r'\$ROOT/scripts/(start\.before-hw10-[a-f0-9]+\.sh)',content)
        if len(refs)!=1:
            raise RuntimeError("Не найден однозначный основной start.sh под оберткой этапа 10")
        script=ROOT/"scripts"/refs[0]
        if not script.is_file():
            raise RuntimeError("Не найден файл основного запуска: "+str(script))
        content=script.read_text()
    if MARKER in content:
        print("Ожидание API уже подключено.")
        return
    if content.count(ANCHOR)!=1:
        raise RuntimeError("Основной скрипт отличается от ожидаемого; существующие файлы не изменены")
    updated=content.replace(ANCHOR,ANCHOR+'\n'+MARKER+'\nbash "$ROOT/scripts/wait-booking-api.sh" "$PROFILE"',1)
    stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup=ROOT/".startup-backups"/stamp/script.relative_to(ROOT)
    backup.parent.mkdir(parents=True,exist_ok=False)
    shutil.copy2(script,backup)
    tmp=script.with_name(script.name+".upstream.tmp")
    tmp.write_text(updated)
    tmp.chmod(script.stat().st_mode)
    tmp.replace(script)
    ignore=ROOT/".gitignore"
    text=ignore.read_text() if ignore.exists() else ""
    if "/.startup-backups/" not in text.splitlines():
        ignore.write_text(text.rstrip()+"\n/.startup-backups/\n")
    print("Обновлен "+str(script.relative_to(ROOT)))
    print("Исходный файл: "+str(backup.relative_to(ROOT)))
    print("Обертка этапа 10 и учет файлов фронтенда сохранены.")
    print("Обычный запуск: bash scripts/start.sh")


if __name__=="__main__":
    try:install()
    except (OSError,RuntimeError) as e:
        print("ERROR:",e,file=sys.stderr)
        sys.exit(1)
