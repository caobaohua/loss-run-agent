"""Score the agent against gold labels.

Accuracy alone is the wrong headline for an insurance workflow. What matters is:
  * straight-through rate:  how much work needs no person at all
  * silent error rate:      documents auto-accepted with a wrong critical value (the number to drive to 0)
  * catch rate:             of the documents extracted wrongly, how many were sent to a person
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from lossrun.pipeline import Agent, PipelineState
from lossrun.schemas import LossRun
from lossrun.text_utils import norm_id, norm_text
from lossrun.validate import validate

HEADER_FIELDS = ["carrier", "insured_name", "line_of_business", "valuation_date"]
PERIOD_FIELDS = ["policy_number", "effective_date", "expiration_date", "claim_count", "total_incurred"]
CLAIM_FIELDS = ["claim_number", "policy_number", "loss_date", "report_date", "status", "description", "paid_loss",
                "paid_expense", "reserve", "recovery", "total_incurred"]
TEXT_FIELDS = {"carrier", "insured_name", "description"}
ID_FIELDS = {"claim_number", "policy_number"}
NON_CRITICAL = {"carrier", "description"}  # wording differences here do not change underwriting numbers


def _eq(name: str, g, e) -> bool:
    name = name.split(".")[-1]  # "claim.paid_loss" -> "paid_loss"
    if g is None or e is None:
        return g is None and e is None
    if name in TEXT_FIELDS:
        return norm_text(g) == norm_text(e)
    if name in ID_FIELDS:
        return norm_id(g) == norm_id(e)
    if isinstance(g, Decimal):
        return abs(g - Decimal(str(e))) <= Decimal("0.01")
    return g == e


@dataclass
class DocScore:
    doc_id: str
    layout: str
    scanned: bool
    route: str
    extractors: list[str]
    fields_total: int = 0
    fields_correct: int = 0
    critical_errors: list[str] = field(default_factory=list)
    text_errors: list[str] = field(default_factory=list)
    gold_claims: int = 0
    found_claims: int = 0
    matched_claims: int = 0
    gold_inconsistent: bool = False
    has_large_loss: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    per_field: dict = field(default_factory=dict)  # field -> [correct, total]

    @property
    def critical_ok(self) -> bool:
        return not self.critical_errors


def score_doc(gold: LossRun, st: PipelineState, meta: dict, seconds: float,
              large_loss: Decimal = Decimal("100000")) -> DocScore:
    ex = st.extraction
    pred = ex.loss_run if ex else None
    s = DocScore(doc_id=st.doc_id, layout=meta["layout"], scanned=meta["scanned"], route=st.decision.route,
                 extractors=st.extractors_used, gold_claims=len(gold.claims),
                 gold_inconsistent=any(f.rule in ("period_total", "period_claim_count") for f in validate(gold)),
                 has_large_loss=any(c.total_incurred >= large_loss for c in gold.claims),
                 input_tokens=ex.input_tokens if ex else 0, output_tokens=ex.output_tokens if ex else 0,
                 seconds=round(seconds, 2))

    def check(name, path, g, e):
        s.fields_total += 1
        pf = s.per_field.setdefault(name, [0, 0])
        pf[1] += 1
        if _eq(name, g, e):
            s.fields_correct += 1
            pf[0] += 1
        else:
            bucket = s.text_errors if name.split(".")[-1] in NON_CRITICAL else s.critical_errors
            bucket.append(f"{path}: gold={g!s} got={e!s}")

    for f in HEADER_FIELDS:
        check(f, f, getattr(gold, f), getattr(pred, f) if pred else None)

    pred_periods = {norm_id(p.policy_number): p for p in (pred.policy_periods if pred else [])}
    for p in gold.policy_periods:
        q = pred_periods.pop(norm_id(p.policy_number), None)
        for f in PERIOD_FIELDS:
            check(f"period.{f}", f"period {p.policy_number}.{f}", getattr(p, f), getattr(q, f) if q else None)
    for extra in pred_periods.values():
        s.critical_errors.append(f"extra period {extra.policy_number}")

    pred_claims = {norm_id(c.claim_number): c for c in (pred.claims if pred else [])}
    s.found_claims = len(pred_claims)
    for c in gold.claims:
        q = pred_claims.pop(norm_id(c.claim_number), None)
        s.matched_claims += q is not None
        for f in CLAIM_FIELDS:
            check(f"claim.{f}", f"claim {c.claim_number}.{f}", getattr(c, f), getattr(q, f) if q else None)
    for extra in pred_claims.values():
        s.critical_errors.append(f"extra claim {extra.claim_number}")
    return s


def _pct(a: float, b: float) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def aggregate(scores: list[DocScore]) -> dict:
    n = len(scores)
    auto = [s for s in scores if s.route == "auto_accept"]
    wrong = [s for s in scores if not s.critical_ok]
    silent = [s for s in auto if not s.critical_ok]
    needed = [s for s in scores if not s.critical_ok or s.gold_inconsistent or s.has_large_loss]
    avoidable = [s for s in scores if s.route == "human_review" and s not in needed]
    per_field = defaultdict(lambda: [0, 0])
    for s in scores:
        for k, (c, t) in s.per_field.items():
            per_field[k][0] += c
            per_field[k][1] += t
    tin, tout = sum(s.input_tokens for s in scores), sum(s.output_tokens for s in scores)
    return {
        "documents": n,
        "field_accuracy_pct": _pct(sum(s.fields_correct for s in scores), sum(s.fields_total for s in scores)),
        "claim_recall_pct": _pct(sum(s.matched_claims for s in scores), sum(s.gold_claims for s in scores)),
        "claim_precision_pct": _pct(sum(s.matched_claims for s in scores), sum(s.found_claims for s in scores)),
        "docs_fully_correct_pct": _pct(n - len(wrong), n),
        "straight_through_pct": _pct(len(auto), n),
        "human_review_pct": _pct(n - len(auto), n),
        "silent_error_docs": len(silent),
        "silent_error_pct": _pct(len(silent), n),
        "catch_rate_pct": _pct(len(wrong) - len(silent), len(wrong)) if wrong else 100.0,
        "avoidable_review_pct": _pct(len(avoidable), n),
        "llm_input_tokens": tin,
        "llm_output_tokens": tout,
        "avg_seconds_per_doc": round(sum(s.seconds for s in scores) / n, 2) if n else 0,
        "per_field_accuracy_pct": {k: _pct(c, t) for k, (c, t) in sorted(per_field.items())},
    }


def by_group(scores: list[DocScore]) -> dict:
    groups = defaultdict(list)
    for s in scores:
        groups[s.layout + (" (scanned)" if s.scanned else "")].append(s)
    return {k: aggregate(v) for k, v in sorted(groups.items())}


def run_eval(agent: Agent, data_dir: str | Path, limit: int | None = None, store=None) -> dict:
    data_dir = Path(data_dir)
    manifest = json.loads((data_dir / "manifest.json").read_text())[:limit]
    scores = []
    for meta in manifest:
        gold = LossRun.model_validate_json((data_dir / meta["gold"]).read_text())
        t0 = time.monotonic()
        st = agent.run(data_dir / meta["pdf"], meta["doc_id"])
        scores.append(score_doc(gold, st, meta, time.monotonic() - t0, agent.s.policy.large_loss_threshold))
        if store is not None:
            store.add(st)
    return {"strategy": agent.s.strategy, "overall": aggregate(scores), "by_layout": by_group(scores),
            "documents": [{k: v for k, v in s.__dict__.items() if k != "per_field"} for s in scores]}


_HEAD = ["documents", "field_accuracy_pct", "claim_recall_pct", "docs_fully_correct_pct", "straight_through_pct",
         "silent_error_pct", "catch_rate_pct", "avoidable_review_pct"]
_LABEL = {"documents": "Docs", "field_accuracy_pct": "Field acc. %", "claim_recall_pct": "Claim recall %",
          "docs_fully_correct_pct": "Docs fully correct %", "straight_through_pct": "Straight-through %",
          "silent_error_pct": "Silent errors %", "catch_rate_pct": "Errors caught %",
          "avoidable_review_pct": "Avoidable reviews %"}


def to_markdown(report: dict) -> str:
    lines = [f"## Strategy: `{report['strategy']}`", "", "| Group | " + " | ".join(_LABEL[h] for h in _HEAD) + " |",
             "|---|" + "---:|" * len(_HEAD)]
    rows = [("**All**", report["overall"])] + list(report["by_layout"].items())
    for name, agg in rows:
        lines.append(f"| {name} | " + " | ".join(str(agg[h]) for h in _HEAD) + " |")
    o = report["overall"]
    lines += ["", (f"LLM tokens: {o['llm_input_tokens']:,} in / {o['llm_output_tokens']:,} out. "
                   f"Average {o['avg_seconds_per_doc']} s per document."), ""]
    worst = sorted(o["per_field_accuracy_pct"].items(), key=lambda kv: kv[1])[:6]
    lines.append("Lowest field accuracy: " + ", ".join(f"`{k}` {v}%" for k, v in worst))
    silent = [d for d in report["documents"] if d["route"] == "auto_accept" and d["critical_errors"]]
    if silent:
        lines += ["", "Silent errors (auto-accepted with a wrong critical value):"]
        for d in silent:
            lines.append(f"- {d['doc_id']} ({d['layout']}): " + "; ".join(d["critical_errors"][:3]))
    return "\n".join(lines) + "\n"
