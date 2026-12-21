#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

HOST="${LETTERAI_HOST:-127.0.0.1}"
PORT="${LETTERAI_PORT:-8765}"

exec uv run --quiet \
  --with fastapi \
  --with 'uvicorn[standard]' \
  --with imap-tools \
  --with httpx \
  --with python-dateutil \
  --with lxml \
  --with openpyxl \
  --with xlrd \
  --with pillow \
  python -m uvicorn webapp.app:app --host "$HOST" --port "$PORT"
