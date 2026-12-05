"""Append-only JSONL trajectory writer."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping


class JsonlTrace:
    """Write one flushed JSON object per event for inspection and replay."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._sequence = 0

    def emit(
        self,
        *,
        run_id: str,
        event_type: str,
        model: str,
        data: Mapping[str, object],
    ) -> None:
        self._sequence += 1
        event = {
            "run_id": run_id,
            "seq": self._sequence,
            "ts": datetime.now(timezone.utc).isoformat(),
            "type": event_type,
            "model": model,
            "data": data,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
            stream.flush()
