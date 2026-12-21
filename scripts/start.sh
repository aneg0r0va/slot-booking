#!/usr/bin/env bash
# BVS_HOMEWORK_10_WRAPPER
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
bash "$ROOT/scripts/start.before-hw10-4d4e2e53f0c5.sh" "$@"
python3 "$ROOT/homework-10/hw10.py" start
