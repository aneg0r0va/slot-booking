#!/usr/bin/env python3
"""Preserve current launch scripts, then add monitoring to their normal flow."""
import hashlib
import os
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MARKER = "# BVS_HOMEWORK_10_WRAPPER"


def install():
    # Validate everything before changing either entry point.
    required = ["docker-compose.yml", "compose.integrated.yml", "deploy/integrated/kustomization.yaml",
                "homework-8/haproxy.cfg", "scripts/start.sh", "scripts/stop.sh"]
    missing = [p for p in required if not (ROOT/p).is_file()]
    if missing:
        raise RuntimeError("Пакет нужно распаковать в корень текущего общего стенда. Отсутствуют: "+", ".join(missing))
    replacements = []
    for action in ("start", "stop"):
        path = ROOT/"scripts"/(action+".sh")
        content = path.read_text()
        if MARKER in content:
            print(f"scripts/{action}.sh уже подключает этап 10")
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        backup = path.with_name(f"{action}.before-hw10-{digest}.sh")
        if backup.exists() and backup.read_bytes() != path.read_bytes():
            raise RuntimeError("Конфликт резервной копии: "+str(backup))
        header = '#!/usr/bin/env bash\n'+MARKER+'\nset -euo pipefail\nROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)\n'
        original = f'bash "$ROOT/scripts/{backup.name}" "$@"\n'
        addon = f'python3 "$ROOT/homework-10/hw10.py" {action}\n'
        wrapper = header+(original+addon if action == "start" else addon+original)
        replacements.append((path, backup, wrapper))
    for path, backup, wrapper in replacements:
        if not backup.exists():
            shutil.copy2(path, backup)
        temp = path.with_suffix(".hw10.tmp")
        temp.write_text(wrapper)
        os.chmod(temp, path.stat().st_mode)
        os.replace(temp, path)
        print("Подключен "+str(path.relative_to(ROOT))+"; исходный скрипт сохранен: "+backup.name)
    ignore = ROOT/".gitignore"
    text = ignore.read_text() if ignore.exists() else ""
    if "/homework-10-results/" not in text.splitlines():
        ignore.write_text(text.rstrip()+"\n/homework-10-results/\n")
    print("Установка завершена. Обычный запуск: bash scripts/start.sh")
    print("Для уже работающего стенда: python3 homework-10/hw10.py start")


if __name__ == "__main__":
    try:
        install()
    except (OSError, RuntimeError) as e:
        print("ERROR:", e, file=sys.stderr)
        sys.exit(1)
