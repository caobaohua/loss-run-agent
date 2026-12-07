"""Append-only JSONL trace: one line per pipeline step, so every decision can be replayed and audited."""

from __future__ import annotations

import json
import time
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path


class Tracer:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.events: list[dict] = []
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def span(self, run_id: str, doc_id: str, node: str):
        event = {"run_id": run_id, "doc_id": doc_id, "node": node,
                 "ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "summary": {}}
        start = time.monotonic()
        try:
            yield event["summary"]
        except Exception as e:
            event["error"] = f"{type(e).__name__}: {e}"
            raise
        finally:
            event["ms"] = round((time.monotonic() - start) * 1000, 1)
            self.events.append(event)
            if self.path:
                with self.path.open("a") as f:
                    f.write(json.dumps(event, default=str) + "\n")


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]
