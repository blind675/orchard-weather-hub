from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from .models import Observation, SourceBatch

HEADER_RE = re.compile(r"^(.*?)\s*\[([^]]+)\]\s*\|\s*([^|]+?)(?:\s*\|\s*ch\s*(\d+))?$")
LIVE_UNIT_RE = re.compile(r"^(.*?)\s*\[([^]]+)\]\s*$")
SUFFIX_AGG = {"a":"avg","mx":"max","mn":"min","s":"sum","t":"time","l":"last"}


def local_to_utc(value: str, timezone_name: str) -> datetime:
    naive = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
    return naive.replace(tzinfo=ZoneInfo(timezone_name)).astimezone(timezone.utc)


def parse_export_header(header: str) -> tuple[str, str, str, str]:
    if header.strip().startswith("ET0"):
        return "ET0", "mm", "derived_hourly", "derived:ET0"
    match = HEADER_RE.match(header.strip())
    if match:
        name, unit, aggregation, channel = match.groups()
        return name.strip(), unit.strip(), aggregation.strip(), f"ch:{channel or 'derived'}:{name.strip()}"
    return header.strip(), "", "unknown", f"column:{header.strip()}"


def live_field_map(headers: list[dict[str, Any]]) -> dict[str, tuple[str,str,str,str]]:
    result: dict[str, tuple[str,str,str,str]] = {}
    for group in headers:
        if group.get("field") == "datetime":
            continue
        label = str(group.get("headerName", "Necunoscut"))
        unit_match = LIVE_UNIT_RE.match(label)
        name = unit_match.group(1).strip() if unit_match else label
        unit = unit_match.group(2).strip() if unit_match else ""
        children = group.get("children") or []
        if children:
            for child in children:
                field = child.get("field")
                if not field:
                    continue
                aggregation = str(child.get("headerName") or SUFFIX_AGG.get(field.rsplit("_",1)[-1], "unknown"))
                group_id = str(group.get("groupId") or field)
                parts = group_id.split("_")
                channel = parts[-2] if len(parts) >= 2 else "unknown"
                result[field] = (name, unit, aggregation, f"ch:{channel}:{name}")
        elif group.get("field"):
            field = str(group["field"])
            result[field] = (name, unit, "derived_hourly", f"derived:{name}")
    return result


def parse_live_payload(payload: dict[str, Any], station_id: str, timezone_name: str,
                       source: str, provenance: str) -> SourceBatch:
    grid = payload.get("grid") or {}
    mapping = live_field_map(grid.get("headers") or [])
    retrieved = datetime.now(timezone.utc)
    observations: list[Observation] = []
    for row in grid.get("data") or []:
        local_ts = row.get("datetime")
        if not local_ts:
            continue
        utc_ts = local_to_utc(str(local_ts), timezone_name)
        for field, info in mapping.items():
            value = row.get(field)
            if value is None or value == "":
                continue
            try:
                numeric = float(value)
            except (TypeError, ValueError):
                continue
            name, unit, aggregation, sensor_key = info
            observations.append(Observation(station_id,sensor_key,name,unit,aggregation,utc_ts,
                str(local_ts),numeric,source,provenance,retrieved))
    return SourceBatch(station_id, observations, {"fields": len(mapping), "rows": len(grid.get("data") or [])}, payload)
