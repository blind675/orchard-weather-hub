# Orchard Weather Hub

A read-only, gap-aware orchard weather platform with a **local authenticated collector** and a **cloud dashboard**. It was designed for iMetos/FieldClimate data, but its `DataSource` interface allows other station providers.

> This project is independent and is not affiliated with or endorsed by METOS or FieldClimate. FieldClimate and METOS are trademarks of their respective owners.

## Why hybrid?

```text
Orchard computer                         Cloud server
┌──────────────────────┐                 ┌────────────────────────┐
│ FieldClimate browser │                 │ Authenticated /ingest  │
│ BrowserSessionApi    │                 │ SQLite persistent disk │
│ Local SQLite backup  │── HTTPS push ──▶│ FastAPI read API       │
│ Durable retry outbox │                 │ Romanian dashboard     │
└──────────────────────┘                 └────────────────────────┘
```

The local computer keeps the fragile authenticated browser integration close to an already-authorized Chromium profile. The cloud receives only normalized measurements over an authenticated HTTPS endpoint. Network/cloud outages do not lose data: batches remain in a compressed local outbox and are retried in order.

## Features

- Three interchangeable sources:
  - `FileImport` for FieldClimate CSV/XLSX exports;
  - `OfficialApi` for METOS API v2 HMAC credentials;
  - `BrowserSessionApi` for an authorized Chromium CDP session.
- SQLite with idempotent deduplication on:

  ```text
  station + sensor + aggregation + timestamp
  ```

- Explicit gap recording; missing values are never silently interpolated.
- Romanian mobile-first dashboard.
- Temperature, relative humidity, wind, rain, ET0, water balance, and three Watermark channels.
- Seven-day hourly and 30-day daily charts with visible gaps.
- Deterministic frost, heat, leaf-wetness, and dry-soil rules.
- Stale data suspends agronomic warnings.
- Thresholds are marked `unconfirmed` until approved by the farm.
- Durable authenticated local-to-cloud delivery.
- Docker deployment and GitHub Actions CI.

## Repository safety

Runtime material is intentionally excluded from Git:

- `config.yaml`;
- `.env` files;
- SQLite databases and WAL files;
- CSV/XLSX exports;
- raw FieldClimate responses;
- browser profiles, cookies, tokens, and credentials.

Start from `config.example.yaml` and `.env.example`. Never commit the resulting private files.

## Cloud dashboard quick start

Requirements: Docker with Compose and an HTTPS reverse proxy or private network.

```bash
git clone https://github.com/blind675/orchard-weather-hub.git
cd orchard-weather-hub
cp .env.example .env
```

Edit `.env` and set:

```dotenv
ORCHARD_STATION_ID=your-station-id
ORCHARD_STATION_NAME=Your Orchard
ORCHARD_INGEST_TOKEN=a-long-random-secret
```

Generate a suitable secret with:

```bash
openssl rand -hex 32
```

Start the cloud service:

```bash
docker compose up -d --build
curl http://127.0.0.1:8765/api/health
```

Compose binds to localhost by default. Put it behind HTTPS using Caddy/Nginx plus Cloudflare Access, Tailscale, or another authentication layer. The dashboard itself does not provide end-user accounts.

The SQLite database is stored in the persistent Docker volume `orchard-data`. Do not deploy it to an ephemeral filesystem.

## Local collector setup

Requirements:

- Python 3.11+;
- Node.js with WebSocket support;
- Chromium running with CDP on `127.0.0.1:9222`;
- an authorized FieldClimate tab or optional login credentials in environment variables.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.yaml config.yaml
```

Edit `config.yaml` with the station ID, time zone, browser URL, and cloud endpoint:

```yaml
hybrid:
  cloud_ingest_url: "https://weather.example.com/api/ingest"
  ingest_token_env: "ORCHARD_INGEST_TOKEN"
  outbox_dir: "data/outbox"
```

Export the **same secret** configured in the cloud:

```bash
export ORCHARD_INGEST_TOKEN='the-cloud-ingest-secret'
python -m orchard_dashboard sync --source browser_session
```

Each sync performs four independent safety steps:

1. fetch a bounded overlapping interval;
2. enqueue the normalized batch locally;
3. insert/deduplicate it in local SQLite;
4. deliver all pending outbox files to the cloud in order.

If cloud delivery fails, local ingestion still succeeds and the queued batch remains for the next run.

Optional browser auto-login reads `FIELDCLIMATE_USERNAME` and `FIELDCLIMATE_PASSWORD` from the process environment. Credentials are not written into the project or SQLite. Stop rather than bypass CAPTCHA or MFA.

## Initial history in the cloud

For a large historical export, copy it directly into the cloud container rather than pushing millions of records through the live endpoint:

```bash
docker compose cp historical.csv dashboard:/tmp/historical.csv
docker compose exec dashboard python -m orchard_dashboard import /tmp/historical.csv
docker compose exec dashboard rm /tmp/historical.csv
```

The live collector can then continue from current measurements. Overlapping records are ignored safely by the unique key.

## Official METOS API

Set these only on the collector:

```bash
export FIELDCLIMATE_PUBLIC_KEY='...'
export FIELDCLIMATE_PRIVATE_KEY='...'
python -m orchard_dashboard sync --source official_api
```

The HMAC adapter stays disabled when either key is missing. The browser frontend never receives API or browser credentials.

## Configuration environment overrides

| Variable | Purpose |
|---|---|
| `ORCHARD_CONFIG` | Path to YAML configuration |
| `ORCHARD_STATION_ID` | Station identifier |
| `ORCHARD_STATION_NAME` | Display name |
| `ORCHARD_STATION_TIMEZONE` | IANA time zone |
| `ORCHARD_DATABASE_PATH` | SQLite path |
| `ORCHARD_RAW_RESPONSE_DIR` | Sanitized raw-response directory |
| `ORCHARD_CLOUD_INGEST_URL` | Full cloud `/api/ingest` URL |
| `ORCHARD_OUTBOX_DIR` | Durable local retry directory |
| `ORCHARD_INGEST_TOKEN` | Shared local/cloud ingestion secret |

Non-local plain HTTP ingestion is refused unless `ORCHARD_ALLOW_INSECURE_HTTP=1` is deliberately set. Use HTTPS in production.

## API security

Public read endpoints:

- `GET /api/health`
- `GET /api/dashboard`
- `GET /api/chart?days=7|30`

Protected write endpoints:

- `POST /api/ingest`
- `POST /api/import`
- `POST /api/sync`

In cloud mode, write endpoints require:

```http
Authorization: Bearer <ORCHARD_INGEST_TOKEN>
```

Cloud mode hides the local sync/import controls in the web interface.

## Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest
python -m pytest -q
python -m compileall -q orchard_dashboard
```

## Limitations

- `BrowserSessionApi` depends on undocumented web behavior and can break when the upstream application changes.
- Browser collection requires a persistent local Chromium profile.
- SQLite is intended for a single cloud application instance with persistent disk. Use PostgreSQL before horizontal scaling.
- Agronomic thresholds are examples, not farm-approved advice.

## License

MIT — see [LICENSE](LICENSE).
