from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from openpyxl import load_workbook

from ..datasource import FileDataSource
from ..models import Observation, SourceBatch
from ..normalize import local_to_utc, parse_export_header


class FileImport(FileDataSource):
    name = "file_import"

    def __init__(self, station_id: str, timezone_name: str, path: Path | None = None):
        self.station_id = station_id
        self.timezone_name = timezone_name
        self.path = path

    def fetch(self, start: datetime | None = None, end: datetime | None = None) -> SourceBatch:
        if self.path is None:
            raise ValueError("FileImport necesită o cale de fișier.")
        return self.import_file(self.path)

    def _rows_csv(self, path: Path) -> Iterable[list]:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            yield from csv.reader(handle)

    def _rows_xlsx(self, path: Path) -> Iterable[list]:
        book = load_workbook(path, read_only=True, data_only=True)
        candidates = ["Raw Data", "Hourly Data", "Data"]
        sheet = next((book[n] for n in candidates if n in book.sheetnames), book.active)
        try:
            for row in sheet.iter_rows(values_only=True):
                yield list(row)
        finally:
            book.close()

    def import_file(self, path: Path) -> SourceBatch:
        path = path.resolve()
        if path.suffix.lower() == ".csv":
            rows = iter(self._rows_csv(path))
        elif path.suffix.lower() in {".xlsx", ".xlsm"}:
            rows = iter(self._rows_xlsx(path))
        else:
            raise ValueError("Sunt acceptate doar fișiere CSV/XLSX.")
        try:
            headers = [str(x or "").strip() for x in next(rows)]
        except StopIteration as exc:
            raise ValueError("Fișierul este gol.") from exc
        if not headers or not headers[0].lower().startswith(("timestamp", "date")):
            raise ValueError("Prima coloană trebuie să fie Timestamp/Date-Time.")
        fields = [parse_export_header(h) for h in headers[1:]]
        retrieved = datetime.now(timezone.utc)
        observations: list[Observation] = []
        row_count = 0
        for row in rows:
            if not row or not row[0]:
                continue
            local_ts = row[0].strftime("%Y-%m-%d %H:%M:%S") if isinstance(row[0], datetime) else str(row[0]).strip()
            try:
                utc_ts = local_to_utc(local_ts, self.timezone_name)
            except (ValueError, TypeError):
                continue
            row_count += 1
            for index, info in enumerate(fields, start=1):
                value = row[index] if index < len(row) else None
                if value is None or value == "":
                    continue
                try:
                    numeric = float(value)
                except (TypeError, ValueError):
                    continue
                name, unit, aggregation, sensor_key = info
                observations.append(Observation(self.station_id,sensor_key,name,unit,aggregation,utc_ts,
                    local_ts,numeric,self.name,str(path),retrieved))
        return SourceBatch(self.station_id,observations,{"path":str(path),"rows":row_count,"columns":len(headers)})
