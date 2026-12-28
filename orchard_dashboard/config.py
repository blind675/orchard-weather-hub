from __future__ import annotations

import os
from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _set(data: dict[str, Any], path: tuple[str, ...], value: str, cast=str) -> None:
    target = data
    for key in path[:-1]:
        target = target.setdefault(key, {})
    target[path[-1]] = cast(value)


def load_config(path: Path | None = None) -> dict[str, Any]:
    configured = os.getenv("ORCHARD_CONFIG")
    config_path = path or (Path(configured) if configured else ROOT / "config.yaml")
    if not config_path.exists():
        config_path = ROOT / "config.example.yaml"
    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, dict):
        raise ValueError("Configurația trebuie să fie un obiect YAML.")
    data = deepcopy(raw)
    overrides: tuple[tuple[str, tuple[str, ...], Any], ...] = (
        ("ORCHARD_STATION_ID", ("station", "id"), str),
        ("ORCHARD_STATION_NAME", ("station", "name"), str),
        ("ORCHARD_STATION_TIMEZONE", ("station", "timezone"), str),
        ("ORCHARD_DATABASE_PATH", ("storage", "sqlite_path"), str),
        ("ORCHARD_RAW_RESPONSE_DIR", ("storage", "raw_response_dir"), str),
        ("ORCHARD_CLOUD_INGEST_URL", ("hybrid", "cloud_ingest_url"), str),
        ("ORCHARD_OUTBOX_DIR", ("hybrid", "outbox_dir"), str),
    )
    for env_name, key_path, cast in overrides:
        if value := os.getenv(env_name):
            _set(data, key_path, value, cast)
    return data


def resolve_project_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path
