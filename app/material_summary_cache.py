from collections import OrderedDict
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Any


class MaterialSummaryCache:
    def __init__(self, path: Path):
        self.path = path
        self._reader: sqlite3.Connection | None = None
        self._cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._version: int | None = None
        self._lock = Lock()

    def _read_version(self) -> int:
        if self._reader is None:
            self._reader = sqlite3.connect(
                f"{self.path.resolve().as_uri()}?mode=ro",
                uri=True, check_same_thread=False, timeout=0.2, isolation_level=None,
            )
        # data_version is only comparable on the same physical SQLite connection.
        return self._reader.execute("PRAGMA data_version").fetchone()[0]

    def get(self, key: str, load: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            try:
                version = self._read_version()
            except sqlite3.Error:
                version = None
            if version is not None and version != self._version:
                self._cache.clear()
                self._version = version
            if version is not None and key in self._cache:
                self._cache.move_to_end(key)
                return deepcopy(self._cache[key])
        result = load()
        if version is None:
            return result
        with self._lock:
            try:
                if self._read_version() == version == self._version:
                    self._cache[key] = deepcopy(result)
                    self._cache.move_to_end(key)
                    if len(self._cache) > 16:
                        self._cache.popitem(last=False)
            except sqlite3.Error:
                pass
        return result

    def close(self) -> None:
        with self._lock:
            if self._reader is not None:
                self._reader.close()
                self._reader = None
            self._version = None
            self._cache.clear()
