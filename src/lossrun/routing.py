"""Decide whether an extraction can flow straight through or needs a person."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from lossrun.schemas import Extraction, RoutingDecision, RuleFailure


@dataclass(frozen=True)
class RoutingPolicy:
    confidence_threshold: float = 0.80
    large_loss_threshold: Decimal = Decimal("100000")
    max_reasons: int = 8


def route(ex: Extraction, failures: list[RuleFailure], policy: RoutingPolicy | None = None) -> RoutingDecision:
    policy = policy or RoutingPolicy()
    reasons: list[str] = []
    for f in failures:
        if f.severity == "error":
            reasons.append(f"rule {f.rule}: {f.message}")
    low = [e for e in ex.evidence if e.confidence < policy.confidence_threshold]
    if low:
        shown = ", ".join(e.path for e in low[:5])
        more = f" and {len(low) - 5} more" if len(low) > 5 else ""
        reasons.append(f"low confidence on {len(low)} field(s): {shown}{more}")
    if ex.loss_run is not None:
        for c in ex.loss_run.claims:
            if c.total_incurred >= policy.large_loss_threshold:
                reasons.append(f"large loss: {c.claim_number} incurred {c.total_incurred:,.2f}")
    if not reasons:
        return RoutingDecision(route="auto_accept", reasons=["all checks passed"])
    return RoutingDecision(route="human_review", reasons=reasons[: policy.max_reasons])
