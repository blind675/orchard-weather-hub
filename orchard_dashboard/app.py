from __future__ import annotations

import math
import os
import shutil
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .analytics import chart_series, dashboard_snapshot
from .cli import run_import, run_sync
from .config import ROOT, load_config, resolve_project_path
from .db import connect, insert_observations, record_gaps, upsert_station
from .hybrid import MAX_BATCH_OBSERVATIONS, SCHEMA_VERSION, valid_bearer
from .models import Observation

config = load_config()
db_path = resolve_project_path(config["storage"]["sqlite_path"])
app = FastAPI(title="Orchard Weather Hub", docs_url="/api/docs", redoc_url=None)


def get_db():
    return connect(db_path)


def _ingest_secret() -> str:
    env_name = config.get("hybrid", {}).get("ingest_token_env", "ORCHARD_INGEST_TOKEN")
    return os.getenv(env_name, "")


def require_ingest_auth(authorization: str | None = Header(default=None)) -> None:
    expected = _ingest_secret()
    if not expected:
        raise HTTPException(503, "Cloud ingestion is disabled until an ingest secret is configured.")
    if not valid_bearer(authorization, expected):
        raise HTTPException(401, "Invalid ingest authorization.", headers={"WWW-Authenticate": "Bearer"})


def require_admin_write(request: Request, authorization: str | None = Header(default=None)) -> None:
    expected = _ingest_secret()
    if expected:
        if not valid_bearer(authorization, expected):
            raise HTTPException(401, "Invalid write authorization.", headers={"WWW-Authenticate": "Bearer"})
        return
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost", "testclient"}:
        raise HTTPException(403, "Remote writes require an ingest secret.")


class ObservationPayload(BaseModel):
    station_id: str = Field(min_length=1, max_length=100)
    sensor_key: str = Field(min_length=1, max_length=300)
    sensor_name: str = Field(min_length=1, max_length=300)
    unit: str = Field(max_length=50)
    aggregation: str = Field(min_length=1, max_length=100)
    timestamp_utc: datetime
    timestamp_local: str = Field(min_length=1, max_length=100)
    value: float
    source_adapter: str = Field(min_length=1, max_length=100)
    provenance: str = Field(max_length=500)
    retrieved_at: datetime


class IngestEnvelope(BaseModel):
    schema_version: int
    station_id: str = Field(min_length=1, max_length=100)
    observations: list[ObservationPayload]


@app.get("/api/health")
def health():
    db = get_db()
    try:
        row = db.execute("SELECT MAX(timestamp_utc) latest,COUNT(*) count FROM measurements").fetchone()
        return {"status": "ok", "measurements": row["count"], "latest": row["latest"]}
    finally:
        db.close()


@app.get("/api/capabilities")
def capabilities():
    return {"manual_writes": not bool(_ingest_secret()), "cloud_ingest": bool(_ingest_secret())}


@app.get("/api/dashboard")
def dashboard():
    db = get_db()
    try:
        return dashboard_snapshot(db, config)
    finally:
        db.close()


@app.get("/api/chart")
def chart(days: int = 7):
    if days not in (7, 30):
        raise HTTPException(400, "Sunt permise doar 7 sau 30 de zile.")
    db = get_db()
    try:
        return chart_series(db, config["station"]["id"], days)
    finally:
        db.close()


@app.post("/api/ingest", dependencies=[Depends(require_ingest_auth)], status_code=201)
def ingest(envelope: IngestEnvelope):
    station_id = config["station"]["id"]
    if envelope.schema_version != SCHEMA_VERSION:
        raise HTTPException(400, "Unsupported ingestion schema version.")
    if envelope.station_id != station_id:
        raise HTTPException(409, "Station ID does not match the configured cloud station.")
    if not envelope.observations or len(envelope.observations) > MAX_BATCH_OBSERVATIONS:
        raise HTTPException(413, f"A batch must contain 1–{MAX_BATCH_OBSERVATIONS} observations.")
    rows: list[Observation] = []
    for item in envelope.observations:
        if item.station_id != station_id:
            raise HTTPException(409, "Observation station ID mismatch.")
        if not math.isfinite(item.value):
            raise HTTPException(422, "Observation values must be finite numbers.")
        rows.append(Observation(**item.model_dump()))
    db = get_db()
    try:
        upsert_station(db, config["station"])
        received, inserted = insert_observations(db, rows)
        gaps = record_gaps(db, station_id, int(config["collection"]["gap_after_minutes"]))
        return {"received": received, "inserted": inserted, "new_gaps": gaps}
    finally:
        db.close()


@app.post("/api/sync", dependencies=[Depends(require_admin_write)])
def sync():
    try:
        return run_sync(config)
    except Exception as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/api/import", dependencies=[Depends(require_admin_write)])
def upload(file: UploadFile = File(...)):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in {".csv", ".xlsx", ".xlsm"}:
        raise HTTPException(400, "Sunt acceptate doar CSV/XLSX.")
    if file.size is not None and file.size > 100 * 1024 * 1024:
        raise HTTPException(413, "Fișierul depășește limita de 100 MB.")
    with NamedTemporaryFile(suffix=suffix, delete=False) as handle:
        shutil.copyfileobj(file.file, handle)
        path = Path(handle.name)
    try:
        return run_import(config, path)
    except Exception as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        path.unlink(missing_ok=True)


startup_db = get_db()
try:
    upsert_station(startup_db, config["station"])
finally:
    startup_db.close()

static = ROOT / "static"
app.mount("/static", StaticFiles(directory=static), name="static")


@app.get("/")
def index():
    return FileResponse(static / "index.html")
