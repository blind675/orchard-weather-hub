from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path

from ..datasource import DataSource
from ..models import SourceBatch
from ..normalize import parse_live_payload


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
                    f"from/{int(start.timestamp())}/to/{int(end.timestamp())}")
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
