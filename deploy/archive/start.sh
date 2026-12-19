#!/bin/sh
set -eu
umask 077
file=/atlas-auth/password
if [ ! -s "$file" ]; then
  if [ -d /var/lib/clickhouse/store ]; then
    echo 'Restore archive credentials before starting' >&2
    exit 1
  fi
  od -An -N32 -tx1 /dev/urandom | tr -d ' \n' > "$file.new"
  chown 10001:10001 "$file.new"
  mv "$file.new" "$file"
fi
export CLICKHOUSE_PASSWORD="$(cat "$file")"
umask 022
exec /entrypoint.sh "$@"
