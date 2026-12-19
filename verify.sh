#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -x .runtime/bin/python ]; then
  python3.12 -m venv .runtime
fi
if ! cmp -s requirements.txt .runtime/installed-requirements.txt; then
  .runtime/bin/python -m pip install -r requirements.txt
  cp requirements.txt .runtime/installed-requirements.txt
fi
if [ ! -x node_modules/.bin/prettier ]; then
  npm ci --ignore-scripts --no-audit --no-fund
fi
if [ -z "${ATLAS_TEST_PG:-}" ]; then
  POSTGRES_PASSWORD=$(.runtime/bin/python -c 'import secrets; print(secrets.token_hex(24))')
  export POSTGRES_PASSWORD
  pgtest=$(docker run --rm -d -e POSTGRES_PASSWORD --tmpfs /var/lib/postgresql/data -p 127.0.0.1::5432 postgres:16-alpine)
  trap 'docker stop "$pgtest" >/dev/null' EXIT
  port=$(docker port "$pgtest" 5432/tcp | head -1 | cut -d: -f2)
  export ATLAS_TEST_PG="postgresql://postgres:$POSTGRES_PASSWORD@127.0.0.1:$port/postgres"
  unset POSTGRES_PASSWORD
  tries=0
  until docker exec "$pgtest" pg_isready -h 127.0.0.1 -U postgres >/dev/null; do
    tries=$((tries+1))
    [ "$tries" -lt 30 ] || exit 1
    sleep 1
  done
fi
sh -n run.sh
sh -n deploy.sh
sh -n deploy/archive/start.sh
docker compose -f compose.yaml -f deploy/archive/compose.yaml config --quiet
sh -n deploy/machine/install.sh
helm lint deploy/helm/atlas-ops
helm lint deploy/helm/atlas-ops -f deploy/values.example.yaml
.runtime/bin/ruff check services tests scripts
.runtime/bin/ruff format --check services tests scripts
.runtime/bin/python -m pytest -q
node_modules/.bin/prettier --check 'web/*.{html,css,js}' tests/ui.mjs
.runtime/bin/python -c 'import csv; rows=list(csv.DictReader(open("web/billing-template.csv"))); assert len(rows)==3 and all(set(r)=={"month","currency","service","cost"} for r in rows)'
npm test
docker compose config --quiet
.runtime/bin/python -m scripts.validate
