from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from pathlib import Path

from .models import SourceBatch


class DataSource(ABC):
    """Read-only source of normalized station observations."""

    name: str

    @abstractmethod
    def fetch(self, start: datetime | None = None, end: datetime | None = None) -> SourceBatch:
        raise NotImplementedError


class FileDataSource(DataSource, ABC):
    @abstractmethod
    def import_file(self, path: Path) -> SourceBatch:
        raise NotImplementedError
