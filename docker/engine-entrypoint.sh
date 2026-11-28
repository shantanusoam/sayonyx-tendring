#!/bin/sh
# Seed the ledger, then serve the partner reader. A seed failure must not start an empty workspace silently.
set -eu

: "${SAYONYX_DB:=/data/tenders.sqlite}"
: "${SAYONYX_PORT:=8765}"
: "${SAYONYX_BIND:=0.0.0.0}"

mkdir -p "$(dirname "$SAYONYX_DB")"

python3 /app/docker/seed.py

echo "engine: serving ${SAYONYX_BIND}:${SAYONYX_PORT} from ${SAYONYX_DB}"
exec python3 -m engine --db "$SAYONYX_DB" serve \
  --host "$SAYONYX_BIND" \
  --port "$SAYONYX_PORT" \
  --require-auth
