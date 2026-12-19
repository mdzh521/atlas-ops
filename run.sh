#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -f .env ]; then
  set -a
  . ./.env
  set +a
fi
 : "${ATLAS_DATABASE_URL:?请配置 PostgreSQL 连接，或使用 ./deploy.sh compose}"
if [ ! -x .runtime/bin/python ]; then
  python3.12 -m venv .runtime
fi
if ! cmp -s requirements.txt .runtime/installed-requirements.txt; then
  .runtime/bin/python -m pip install -r requirements.txt
  cp requirements.txt .runtime/installed-requirements.txt
fi
exec .runtime/bin/python scripts/serve.py

