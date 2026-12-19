#!/bin/sh
set -eu
umask 077
file=/atlas-auth/pgpass
secret() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }
if [ ! -s "$file" ]; then
  if [ -s "$PGDATA/PG_VERSION" ]; then
    echo "Restore the PostgreSQL credential volume before starting" >&2
    exit 1
  fi
  printf 'postgres:5432:atlas:atlas:%s\n' "$(secret)" > "$file.new"
  chown 10001:10001 "$file.new"
  mv "$file.new" "$file"
fi
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  export POSTGRES_PASSWORD="$(secret)"
  export ATLAS_APP_PASSWORD="$(cut -d: -f5 "$file")"
fi
exec docker-entrypoint.sh postgres
