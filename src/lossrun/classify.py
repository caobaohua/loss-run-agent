"""Decide what kind of document this is before trying to extract anything from it."""

from __future__ import annotations

from dataclasses import dataclass

# keyword -> layout family. Scores are summed; the best layout wins if it clears the bar.
_SIGNALS = {
    "table": ["LOSS RUN REPORT", "Period Total", "Policy Period:", "Paid Exp."],  # also matches the 2026 format
    "block": ["Claims History Report", "Term Summary", "Named Insured:", "Indemnity Paid:"],
    "wide": ["LOSS EXPERIENCE", "POLICY TOTAL", "NO LOSSES REPORTED", "Subro/Salv"],
}
_LOSS_RUN_WORDS = ["loss run", "loss experience", "claims history", "loss history", "incurred", "claim", "reserve",
                   "policy", "date of loss", "paid"]


@dataclass
class Classification:
    is_loss_run: bool
    layout: str  # table | block | wide | unknown
    score: float


def classify(text: str) -> Classification:
    upper = text.upper()
    scores = {k: sum(sig.upper() in upper for sig in sigs) / len(sigs) for k, sigs in _SIGNALS.items()}
    layout, best = max(scores.items(), key=lambda kv: kv[1])
    lower = text.lower()
    generic = sum(w in lower for w in _LOSS_RUN_WORDS) / len(_LOSS_RUN_WORDS)
    is_loss_run = best >= 0.5 or generic >= 0.5
    return Classification(is_loss_run=is_loss_run, layout=layout if best >= 0.5 else "unknown",
                          score=round(max(best, generic), 2))
