#!/bin/sh
# Execute from the repository root on Docker Desktop with a locally built image.
set -eu
mkdir -p .check
POSTGRES_PASSWORD=$(.runtime/bin/python -c 'import secrets;print(secrets.token_hex(24))')
export POSTGRES_PASSWORD
PG_CONTAINER=$(docker run --rm -d --network none --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD postgres:16-alpine)
export PG_CONTAINER
trap 'docker stop "$PG_CONTAINER" >/dev/null' EXIT
export ATLAS_DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@127.0.0.1/postgres"
tries=0
until docker exec "$PG_CONTAINER" pg_isready -h 127.0.0.1 -U postgres >/dev/null; do
  tries=$((tries+1))
  [ "$tries" -lt 30 ] || exit 1
  sleep 1
done
.runtime/bin/python - <<'PY'
import tempfile,subprocess,os
from pathlib import Path
with tempfile.TemporaryDirectory(dir=".check") as parent, tempfile.TemporaryDirectory(dir=parent) as tmp:
 d=Path(tmp).resolve()
 (d/'conf').write_text('[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=IP:127.0.0.1\n')
 subprocess.run(['openssl','req','-x509','-nodes','-newkey','rsa:2048','-keyout','key','-out','crt','-config','conf','-days','1'],cwd=tmp,check=True,stderr=subprocess.DEVNULL)
 (d/'key').chmod(0o644)
 d.chmod(0o755)
 with open("scripts/live_sensor.py") as f:
  subprocess.run(["docker","run","--pull=never","-i","--rm","--network","container:"+os.environ["PG_CONTAINER"],"-e","ATLAS_DATABASE_URL","-v",str(d)+":/tls:ro","-v",str(d/"crt")+":/usr/local/lib/python3.12/site-packages/certifi/cacert.pem:ro","atlas-ops:0.1.0","python","-u","-"],stdin=f,check=True)
PY
