from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx

from ..datasource import DataSource
from ..models import SourceBatch
from ..normalize import parse_live_payload


class OfficialApi(DataSource):
    name = "official_api"

    def __init__(self, station_id: str, timezone_name: str, base_url: str,
                 public_key_env: str, private_key_env: str):
        self.station_id = station_id
        self.timezone_name = timezone_name
        self.base_url = base_url.rstrip("/")
        self.public_key_env = public_key_env
        self.private_key_env = private_key_env

    @property
    def enabled(self) -> bool:
        return bool(os.getenv(self.public_key_env) and os.getenv(self.private_key_env))

    def _headers(self, method: str, route: str) -> dict[str, str]:
        public = os.getenv(self.public_key_env)
        private = os.getenv(self.private_key_env)
        if not public or not private:
            raise RuntimeError("OfficialApi este dezactivat: lipsesc cheile HMAC din mediu.")
        date_stamp = format_datetime(datetime.now(timezone.utc), usegmt=True)
        message = f"{method}/{route.lstrip('/')}{date_stamp}{public}".encode()
        signature = hmac.new(private.encode(), message, hashlib.sha256).hexdigest()
        return {"Date": date_stamp, "Authorization": f"hmac {public}:{signature}", "Accept": "application/json"}

    def fetch(self, start: datetime | None = None, end: datetime | None = None) -> SourceBatch:
        if start is None or end is None:
            raise ValueError("OfficialApi necesită start și end.")
        route = f"fc/{self.station_id}/raw/from/{int(start.timestamp())}/to/{int(end.timestamp())}"
        with httpx.Client(timeout=60) as client:
            response = client.get(f"{self.base_url}/{route}", headers=self._headers("GET", route))
            response.raise_for_status()
            payload = response.json()
        return parse_live_payload(payload,self.station_id,self.timezone_name,self.name,
                                  f"{self.base_url}/fc/{{station}}/raw/from/{{start}}/to/{{end}}")
