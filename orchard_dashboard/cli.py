from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .adapters import BrowserSessionApi, FileImport, OfficialApi
from .config import ROOT, load_config, resolve_project_path
from .db import connect, insert_observations, record_gaps, upsert_station
from .hybrid import enqueue_batch, flush_outbox


def latest_timestamp(db, station_id: str) -> datetime | None:
    row = db.execute("SELECT MAX(timestamp_utc) AS ts FROM measurements WHERE station_id=?", (station_id,)).fetchone()
    return datetime.fromisoformat(row["ts"]) if row and row["ts"] else None


def save_raw(config: dict, payload: dict, source: str) -> Path:
    directory = resolve_project_path(config["storage"]["raw_response_dir"])
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"{source}_{stamp}.json"
    path.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    return path


def source_from_config(config: dict, source_name: str):
    station = config["station"]
    collection = config["collection"]
    if source_name == "official_api":
        api = collection["official_api"]
        return OfficialApi(station["id"],station["timezone"],api["base_url"],api["public_key_env"],api["private_key_env"])
    if source_name == "browser_session":
        browser = collection["browser"]
        return BrowserSessionApi(station["id"],station["timezone"],browser["cdp_url"],
            browser["target_url_contains"],browser["page_url"],ROOT/"scripts/cdp_fieldclimate_fetch.cjs")
    raise ValueError(f"Sursă necunoscută: {source_name}")


def ingest_batch(db, config: dict, batch, source_name: str) -> dict:
    if batch.raw_payload is not None:
        raw_path = save_raw(config,batch.raw_payload,source_name)
        batch.metadata["raw_response"] = str(raw_path)
    received, inserted = insert_observations(db,batch.observations)
    gaps = record_gaps(db,config["station"]["id"],int(config["collection"]["gap_after_minutes"]))
    timestamps = [o.timestamp_utc for o in batch.observations]
    return {"source":source_name,"received":received,"inserted":inserted,"new_gaps":gaps,
            "first":min(timestamps).isoformat() if timestamps else None,
            "last":max(timestamps).isoformat() if timestamps else None,"metadata":batch.metadata}


def run_sync(config: dict, source_name: str | None = None) -> dict:
    source_name = source_name or config["collection"]["preferred_source"]
    db_path = resolve_project_path(config["storage"]["sqlite_path"])
    db = connect(db_path)
    upsert_station(db,config["station"])
    started = datetime.now(timezone.utc)
    cursor = db.execute("INSERT INTO sync_runs(source_adapter,started_at,status) VALUES(?,?,?)",
                        (source_name,started.isoformat(),"running"))
    run_id = cursor.lastrowid
    db.commit()
    try:
        latest = latest_timestamp(db,config["station"]["id"])
        overlap = timedelta(hours=float(config["collection"]["overlap_hours"]))
        lookback = timedelta(hours=float(config["collection"]["initial_lookback_hours"]))
        end = datetime.now(timezone.utc)
        start = (latest - overlap) if latest else (end - lookback)
        source = source_from_config(config,source_name)
        batch = source.fetch(start,end)
        outbox_path = None
        outbox_error = None
        try:
            outbox_path = enqueue_batch(config, batch)
        except Exception as exc:
            outbox_error = str(exc)[:300]
        result = ingest_batch(db,config,batch,source_name)
        if outbox_path:
            result["metadata"]["cloud_outbox"] = outbox_path.name
        if outbox_error:
            result["cloud_push"] = {"enabled": True, "sent": 0, "error": outbox_error}
        else:
            try:
                result["cloud_push"] = flush_outbox(config)
            except Exception as exc:
                pending_dir = resolve_project_path(config.get("hybrid", {}).get("outbox_dir", "data/outbox"))
                result["cloud_push"] = {
                    "enabled": True,
                    "sent": 0,
                    "pending": len(list(pending_dir.glob("*.json.gz"))) if pending_dir.exists() else 0,
                    "error": str(exc)[:300],
                }
        db.execute("""UPDATE sync_runs SET completed_at=?,status='ok',observations_received=?,
            observations_inserted=?,first_timestamp=?,last_timestamp=?,message=? WHERE id=?""",
            (datetime.now(timezone.utc).isoformat(),result["received"],result["inserted"],
             result["first"],result["last"],json.dumps(result["metadata"],ensure_ascii=False),run_id))
        db.commit()
        return result
    except Exception as exc:
        db.execute("UPDATE sync_runs SET completed_at=?,status='error',message=? WHERE id=?",
                   (datetime.now(timezone.utc).isoformat(),str(exc)[:500],run_id))
        db.commit()
        raise
    finally:
        db.close()


def run_import(config: dict, path: Path) -> dict:
    db = connect(resolve_project_path(config["storage"]["sqlite_path"]))
    upsert_station(db,config["station"])
    try:
        source = FileImport(config["station"]["id"],config["station"]["timezone"],path)
        return ingest_batch(db,config,source.fetch(),source.name)
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Orchard Weather Hub collector")
    parser.add_argument("--config",type=Path)
    sub = parser.add_subparsers(dest="command",required=True)
    sub.add_parser("init")
    sync = sub.add_parser("sync")
    sync.add_argument("--source",choices=["browser_session","official_api"])
    imp = sub.add_parser("import")
    imp.add_argument("path",type=Path)
    sub.add_parser("status")
    args = parser.parse_args()
    config = load_config(args.config)
    if args.command == "init":
        db = connect(resolve_project_path(config["storage"]["sqlite_path"]));upsert_station(db,config["station"]);db.close()
        result = {"status":"initialized"}
    elif args.command == "sync":
        result = run_sync(config,args.source)
    elif args.command == "import":
        result = run_import(config,args.path)
    else:
        db=connect(resolve_project_path(config["storage"]["sqlite_path"]))
        result={"measurements":db.execute("SELECT COUNT(*) FROM measurements").fetchone()[0],
                "latest":latest_timestamp(db,config["station"]["id"]).isoformat() if latest_timestamp(db,config["station"]["id"]) else None,
                "gaps":db.execute("SELECT COUNT(*) FROM gaps").fetchone()[0]};db.close()
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))


if __name__ == "__main__":
    main()
