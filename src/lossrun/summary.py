"""Underwriting summary of a loss run: what an underwriter looks at first."""

from __future__ import annotations

from decimal import Decimal

from lossrun.schemas import LossRun


def summarize(lr: LossRun, large_loss: Decimal = Decimal("100000")) -> dict:
    by_term = []
    for p in sorted(lr.policy_periods, key=lambda p: p.effective_date):
        cs = [c for c in lr.claims if c.policy_number == p.policy_number]
        by_term.append({
            "policy_number": p.policy_number,
            "term": f"{p.effective_date} to {p.expiration_date}",
            "claims": len(cs),
            "open_claims": sum(c.status != "Closed" for c in cs),
            "paid": str(sum((c.paid_loss + c.paid_expense - c.recovery for c in cs), Decimal("0"))),
            "reserves": str(sum((c.reserve for c in cs), Decimal("0"))),
            "incurred": str(sum((c.total_incurred for c in cs), Decimal("0"))),
        })
    total = sum((c.total_incurred for c in lr.claims), Decimal("0"))
    n = len(lr.claims)
    largest = max(lr.claims, key=lambda c: c.total_incurred, default=None)
    return {
        "insured": lr.insured_name,
        "carrier": lr.carrier,
        "line_of_business": lr.line_of_business,
        "valued_as_of": str(lr.valuation_date),
        "terms": len(lr.policy_periods),
        "claim_count": n,
        "total_incurred": str(total),
        "average_severity": str((total / n).quantize(Decimal("0.01"))) if n else "0.00",
        "open_claims": sum(c.status != "Closed" for c in lr.claims),
        "open_reserves": str(sum((c.reserve for c in lr.claims), Decimal("0"))),
        "large_losses": [{"claim_number": c.claim_number, "loss_date": str(c.loss_date),
                          "incurred": str(c.total_incurred), "description": c.description}
                         for c in lr.claims if c.total_incurred >= large_loss],
        "largest_loss": None if largest is None else {"claim_number": largest.claim_number,
                                                      "incurred": str(largest.total_incurred)},
        "by_term": by_term,
    }
