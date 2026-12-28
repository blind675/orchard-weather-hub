from __future__ import annotations

import gzip
import hmac
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

from .config import resolve_project_path
from .models import Observation, SourceBatch

SCHEMA_VERSION = 1
MAX_BATCH_OBSERVATIONS = 10_000


def observation_to_dict(row: Observation) -> dict:
    return {
        "station_id": row.station_id,
        "sensor_key": row.sensor_key,
        "sensor_name": row.sensor_name,
        "unit": row.unit,
        "aggregation": row.aggregation,
        "timestamp_utc": row.timestamp_utc.astimezone(timezone.utc).isoformat(),
        "timestamp_local": row.timestamp_local.isoformat() if isinstance(row.timestamp_local, datetime) else str(row.timestamp_local),
        "value": row.value,
        "source_adapter": row.source_adapter,
        "provenance": row.provenance,
        "retrieved_at": row.retrieved_at.astimezone(timezone.utc).isoformat(),
    }


def enqueue_batch(config: dict, batch: SourceBatch) -> Path | None:
    hybrid = config.get("hybrid", {})
    if not hybrid.get("cloud_ingest_url") or not batch.observations:
        return None
    if len(batch.observations) > MAX_BATCH_OBSERVATIONS:
        raise ValueError(f"Batch-ul depășește limita de {MAX_BATCH_OBSERVATIONS} observații.")
    directory = resolve_project_path(hybrid.get("outbox_dir", "data/outbox"))
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    final_path = directory / f"{stamp}_{uuid.uuid4().hex}.json.gz"
    temporary = final_path.with_suffix(".tmp")
    envelope = {
        "schema_version": SCHEMA_VERSION,
        "station_id": batch.station_id,
        "observations": [observation_to_dict(row) for row in batch.observations],
    }
    try:
        with gzip.open(temporary, "wt", encoding="utf-8") as handle:
            json.dump(envelope, handle, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(final_path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise
    return final_path


def _validate_cloud_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("ORCHARD_CLOUD_INGEST_URL trebuie să fie un URL HTTP(S) valid.")
    if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        if os.getenv("ORCHARD_ALLOW_INSECURE_HTTP") != "1":
            raise ValueError("Ingestia cloud necesită HTTPS (sau ORCHARD_ALLOW_INSECURE_HTTP=1 explicit).")


def flush_outbox(config: dict) -> dict:
    hybrid = config.get("hybrid", {})
    url = str(hybrid.get("cloud_ingest_url") or "").strip()
    if not url:
        return {"enabled": False, "sent": 0, "pending": 0}
    _validate_cloud_url(url)
    token_env = hybrid.get("ingest_token_env", "ORCHARD_INGEST_TOKEN")
    token = os.getenv(token_env, "")
    if not token:
        raise RuntimeError(f"Lipsește secretul de ingestie din variabila {token_env}.")
    directory = resolve_project_path(hybrid.get("outbox_dir", "data/outbox"))
    directory.mkdir(parents=True, exist_ok=True)
    sent = 0
    files = sorted(directory.glob("*.json.gz"))
    timeout = float(hybrid.get("timeout_seconds", 45))
    with httpx.Client(timeout=timeout, follow_redirects=False) as client:
        for path in files:
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                payload = json.load(handle)
            response = client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code not in {200, 201}:
                raise RuntimeError(f"Cloud ingest a răspuns HTTP {response.status_code}.")
            path.unlink()
            sent += 1
    pending = len(list(directory.glob("*.json.gz")))
    return {"enabled": True, "sent": sent, "pending": pending}


def valid_bearer(provided: str | None, expected: str) -> bool:
    if not provided or not provided.startswith("Bearer ") or not expected:
        return False
    return hmac.compare_digest(provided[7:], expected)
