from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True, slots=True)
class Observation:
    station_id: str
    sensor_key: str
    sensor_name: str
    unit: str
    aggregation: str
    timestamp_utc: datetime
    timestamp_local: str
    value: float
    source_adapter: str
    provenance: str
    retrieved_at: datetime


@dataclass(frozen=True, slots=True)
class SourceBatch:
    station_id: str
    observations: list[Observation]
    metadata: dict[str, Any]
    raw_payload: dict[str, Any] | None = None
