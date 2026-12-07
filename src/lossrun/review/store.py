"""Human review queue and audit log on SQLite.

Every document the agent processes is recorded with its extraction, the rule failures and the
routing decision. Reviewers approve, correct or reject; every action is written to an
append-only audit log with who did it, when, and the old and new value. Approved and corrected
documents can be exported as new gold labels, so reviewer work grows the evaluation set.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from lossrun.schemas import Extraction, LossRun

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    pdf_path TEXT NOT NULL,
    run_id TEXT NOT NULL,
    layout TEXT,
    extractor TEXT,
    route TEXT NOT NULL,                 -- auto_accept | human_review
    status TEXT NOT NULL,                -- accepted | pending_review | approved | corrected | rejected
    reasons TEXT NOT NULL,               -- JSON list of strings
    failures TEXT NOT NULL,              -- JSON list of RuleFailure
    extraction TEXT NOT NULL,            -- JSON Extraction as produced by the agent
    final TEXT,                          -- JSON LossRun after review (or as accepted)
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    reviewed_by TEXT,
    reviewed_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,                -- processed | approve | correct | reject
    doc_id TEXT NOT NULL,
    path TEXT,
    old_value TEXT,
    new_value TEXT,
    comment TEXT
);
"""

_PATH = re.compile(r"^(?P<list>claims|policy_periods)\[(?P<i>\d+)\]\.(?P<field>\w+)$|^(?P<top>\w+)$")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class ReviewStore:
    def __init__(self, path: str | Path = "review.db"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ------------------------------------------------------------------ write
    def add(self, state, actor: str = "agent") -> None:
        """Record a finished PipelineState."""
        ex: Extraction = state.extraction or Extraction(loss_run=None, extractor="none")
        auto = state.decision.route == "auto_accept"
        final = ex.loss_run.model_dump_json() if (auto and ex.loss_run) else None
        self.db.execute(
            "INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (state.doc_id, state.pdf_path, state.run_id, state.layout, ",".join(state.extractors_used),
             state.decision.route, "accepted" if auto else "pending_review", json.dumps(state.decision.reasons),
             json.dumps([f.model_dump() for f in state.failures]), ex.model_dump_json(), final,
             ex.input_tokens, ex.output_tokens, _now(), None, None))
        self._audit(actor, "processed", state.doc_id, comment=state.decision.route)
        self.db.commit()

    def approve(self, doc_id: str, reviewer: str, comment: str | None = None) -> None:
        row = self.get(doc_id)
        lr = self._current(row)
        if lr is None:
            raise ValueError("nothing to approve: the document has no extraction; correct or reject it")
        self.db.execute("UPDATE documents SET status='approved', final=?, reviewed_by=?, reviewed_at=? "
                        "WHERE doc_id=?", (lr.model_dump_json(), reviewer, _now(), doc_id))
        self._audit(reviewer, "approve", doc_id, comment=comment)
        self.db.commit()

    def correct(self, doc_id: str, path: str, value: str, reviewer: str, comment: str | None = None) -> None:
        """Change one field, e.g. path='claims[3].paid_loss', value='12500.00'. Re-validated by the schema."""
        row = self.get(doc_id)
        lr = self._current(row)
        if lr is None:
            raise ValueError("no extraction to correct")
        data = json.loads(lr.model_dump_json())
        m = _PATH.match(path)
        if not m:
            raise ValueError(f"unsupported path {path!r}")
        if m.group("top"):
            old = data.get(m.group("top"))
            data[m.group("top")] = value
        else:
            items = data[m.group("list")]
            i = int(m.group("i"))
            if i >= len(items):
                raise ValueError(f"{path}: index out of range")
            old = items[i].get(m.group("field"))
            items[i][m.group("field")] = None if value.lower() in ("", "null", "none") else value
        new_lr = LossRun.model_validate(data)  # raises if the correction breaks the schema
        self.db.execute("UPDATE documents SET status='corrected', final=?, reviewed_by=?, reviewed_at=? "
                        "WHERE doc_id=?", (new_lr.model_dump_json(), reviewer, _now(), doc_id))
        self._audit(reviewer, "correct", doc_id, path, old, value, comment)
        self.db.commit()

    def reject(self, doc_id: str, reviewer: str, comment: str) -> None:
        self.get(doc_id)
        self.db.execute("UPDATE documents SET status='rejected', reviewed_by=?, reviewed_at=? WHERE doc_id=?",
                        (reviewer, _now(), doc_id))
        self._audit(reviewer, "reject", doc_id, comment=comment)
        self.db.commit()

    def _audit(self, actor, action, doc_id, path=None, old=None, new=None, comment=None):
        self.db.execute("INSERT INTO audit_log (ts, actor, action, doc_id, path, old_value, new_value, comment) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (_now(), actor, action, doc_id, path, None if old is None else str(old),
                         None if new is None else str(new), comment))

    # ------------------------------------------------------------------ read
    def get(self, doc_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM documents WHERE doc_id=?", (doc_id,)).fetchone()
        if row is None:
            raise KeyError(doc_id)
        return row

    def _current(self, row) -> LossRun | None:
        if row["final"]:
            return LossRun.model_validate_json(row["final"])
        ex = Extraction.model_validate_json(row["extraction"])
        return ex.loss_run

    def current_loss_run(self, doc_id: str) -> LossRun | None:
        return self._current(self.get(doc_id))

    def queue(self, status: str = "pending_review") -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM documents WHERE status=? ORDER BY created_at, doc_id",
                               (status,)).fetchall()

    def all(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM documents ORDER BY doc_id").fetchall()

    def audit(self, doc_id: str | None = None) -> list[sqlite3.Row]:
        if doc_id:
            return self.db.execute("SELECT * FROM audit_log WHERE doc_id=? ORDER BY id", (doc_id,)).fetchall()
        return self.db.execute("SELECT * FROM audit_log ORDER BY id").fetchall()

    def stats(self) -> dict:
        rows = self.db.execute("SELECT status, COUNT(*) n FROM documents GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def export_gold(self, out_dir: str | Path) -> int:
        """Write reviewed documents as gold labels: reviewer work becomes evaluation data."""
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        n = 0
        for row in self.db.execute("SELECT doc_id, final FROM documents WHERE status IN ('approved','corrected')"):
            (out / f"{row['doc_id']}.json").write_text(LossRun.model_validate_json(row["final"]).model_dump_json(
                indent=2))
            n += 1
        return n
