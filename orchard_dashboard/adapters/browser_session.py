from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from ..datasource import DataSource
from ..models import SourceBatch
from ..normalize import parse_live_payload


def station_bound(instant: datetime, zone: str) -> int:
    # The browser grid uses station wall-clock fields encoded as epoch seconds.
    if instant.utcoffset() is None:
        raise ValueError('Expected an aware datetime')
    return int(instant.astimezone(ZoneInfo(zone)).replace(tzinfo=timezone.utc).timestamp())


class BrowserSessionApi(DataSource):
    """Read-only API bridge using authorization confined to Chromium page memory."""

    name = "browser_session"

    def __init__(self, station_id: str, timezone_name: str, cdp_url: str,
                 target_url_contains: str, page_url: str, script_path: Path):
        self.station_id = station_id
        self.timezone_name = timezone_name
        self.cdp_url = cdp_url
        self.target_url_contains = target_url_contains
        self.page_url = page_url
        self.script_path = script_path

    def fetch(self, start: datetime | None = None, end: datetime | None = None) -> SourceBatch:
        if start is None or end is None:
            raise ValueError("BrowserSessionApi necesită start și end.")
        endpoint = (f"https://api.fieldclimate.com/v2/fc/{self.station_id}/raw/"
                    f"from/{station_bound(start,self.timezone_name)}/to/{station_bound(end,self.timezone_name)}")
        process = subprocess.run(
            ["node", str(self.script_path), self.cdp_url, self.target_url_contains, endpoint, self.page_url],
            capture_output=True, text=True, timeout=90, check=False,
        )
        if process.returncode:
            try:
                message = json.loads(process.stderr).get("error", "Eroare necunoscută.")
            except Exception:
                message = "Colectorul CDP a eșuat fără un diagnostic sigur."
            raise RuntimeError(message)
        payload = json.loads(process.stdout)
        provenance = "https://api.fieldclimate.com/v2/fc/{station}/raw/from/{start}/to/{end} via authorized browser"
        return parse_live_payload(payload,self.station_id,self.timezone_name,self.name,provenance)
