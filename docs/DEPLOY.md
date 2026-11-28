# Deploying the engine and console with Docker

Two containers. `engine` runs the Python reader over a SQLite ledger on a named volume. `web` serves
the console and reverse-proxies `/v1/` to the engine from the same origin. Only the console port is
published; the engine is reachable solely through the proxy.

## Start

    cp .env.example .env
    # set SAYONYX_PARTNER_TOKEN, for example:
    #   openssl rand -base64 32 | tr -d '\n=/+'
    docker compose up --build -d

Open `http://localhost:8080`. The console attaches to the engine automatically and opens on the
triage queue. Change the published port with `WEB_PUBLISH_PORT` in `.env` if 8080 is taken.

    docker compose logs -f engine     # seed output and request log
    docker compose ps                 # health of both services
    docker compose down               # stop, keep the ledger
    docker compose down -v            # stop and discard the ledger

## Why a proxy rather than CORS

The engine sends no CORS headers, so a browser may not call it cross-origin. Serving the console and
the API under one origin removes the question entirely — no CORS configuration exists to get wrong.

The proxy also holds the partner token. `docker/nginx.conf.template` sets
`proxy_set_header Authorization "Bearer ${SAYONYX_PARTNER_TOKEN}"`, overwriting whatever the browser
sent, so the real grant is never served to a client. The generated `config.js` carries the
placeholder `"proxy-injected"`.

**The consequence is the deployment's main security property: anyone who can reach the published
port holds the partner's full read access.** That is correct for localhost and a trusted network. Put
real authentication in front of the listener before exposing it further, and terminate TLS there.

## Configuration

| Variable | Default | Effect |
|---|---|---|
| `SAYONYX_PARTNER_TOKEN` | *(required)* | Partner Bearer token. The engine stores only its SHA-256 hash; the proxy holds the plaintext. Compose refuses to start without it. |
| `SAYONYX_PARTNER_ID` | `pilot-erp` | Seeded partner. |
| `SAYONYX_TENANT_ID` | `grasp-electricals` | Seeded supplier tenant, and the tenant the console opens as. |
| `SAYONYX_ASSESS_PROVIDER` | `baseline` | `baseline`, `openrouter`, `gemini-decision-1` or `jev`. Anything but `baseline` makes outbound model calls during seeding and needs the matching API key in the engine environment. |
| `SAYONYX_SEED` | `1` | `0` skips seeding and serves whatever the volume already holds. Set this once a real ledger exists. |
| `SAYONYX_AUTOCONNECT` | `true` | `false` leaves the console in its demo workspace and keeps the manual connection dialog. |
| `SAYONYX_API_BASE` | *(empty)* | Overrides the console's API origin. Empty means "this origin", which is what the bundled proxy wants. |
| `WEB_PUBLISH_PORT` | `8080` | Host port for the console. |

## What seeding does

`docker/seed.py` runs before the reader starts and is safe to re-run on every restart:

1. Ingests 14 fixtures in source order across six origins — `synthetic-boq`, `iitk-gem`,
   `cppp-eprocure`, `assam-ocds`, `iitk-notice-board`, `tender-impulse`. Duplicate bytes at the same
   source revision return the existing cursor, so a restart adds nothing.
2. Creates the partner with the configured token, or resets the token and grants if it already
   exists, so redeploying with a new token does not strand the console.
3. Registers the supplier tenant with `fixtures/catalogue.json` (`INSERT OR REPLACE`).
4. Computes tenant assessments (`INSERT OR REPLACE`).

The result is 14 releases and 14 assessments — 4 `spec_match`, 9 `needs_review`, 1
`withdrawn_cancelled` — which exercises all three assessment states and the canonical breaker
amendment: quantity 24 → 48, rating 63 A → 100 A, deadline extended.

## The engine's bind address

`python3 -m engine serve` still defaults to `127.0.0.1`, matching the README's loopback-only reader.
The container passes `--host 0.0.0.0` explicitly, because a loopback bind is unreachable from another
container. Compose publishes no engine port, so the reader remains reachable only on the internal
network. Do not pass `--host 0.0.0.0` outside a trusted network boundary.

## Auto-connect

`docker/web-config.sh` writes `/usr/share/nginx/html/config.js` at container start with this
deployment's tenant and origin. `Sayonyx_Tender_UI/boot.js` reads it after `app.js` has rendered, then
calls the console's existing `loadLive()`.

If the engine is unreachable, the console keeps its demo workspace and says so in a toast rather than
presenting fixtures as live records. Serving the console without the proxy — a static host or
`file://` — finds the checked-in `config.js` with `autoconnect: false` and behaves the same way.

## Verifying a deployment

    curl -s localhost:8080/v1/portals  | python3 -m json.tool | head
    curl -s localhost:8080/v1/snapshot | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["high_water_cursor"], len(d["records"]))'

Both succeed without an `Authorization` header, because the proxy supplies it. A request carrying a
wrong token also succeeds, for the same reason — the proxy overwrites it. Reaching the engine
directly (`docker compose exec engine python3 /app/docker/healthcheck.py`) still requires the real
token and answers `401` without one.

## Production gaps

The reference reader is a single-threaded `http.server` with no TLS, rate limiting or concurrency. It
is correct for a pilot, a demo and partner integration testing. Before production traffic: replace it
with the planned FastAPI service, move the ledger from SQLite to PostgreSQL, put artifacts in object
storage, and terminate TLS with real authentication at the edge.
