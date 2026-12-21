#!/usr/bin/env bash
# BVS_HOMEWORK_10_WRAPPER
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
python3 "$ROOT/homework-10/hw10.py" stop
bash "$ROOT/scripts/stop.before-hw10-96677f5f4c8d.sh" "$@"
