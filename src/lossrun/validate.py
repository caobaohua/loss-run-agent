"""Business-rule validation for an extracted loss run.

These checks are what an experienced underwriting assistant does by eye: do the amounts add
up, do the totals match the claims, does every loss fall inside its policy term. A failure
does not always mean the extraction is wrong (carriers misprint totals too); it means a
person should look before the numbers are used for pricing.
"""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from itertools import pairwise

from lossrun.schemas import Extraction, LossRun, RuleFailure

TOL = Decimal("0.01")


def validate(lr: LossRun) -> list[RuleFailure]:
    out: list[RuleFailure] = []
    periods = {p.policy_number: (i, p) for i, p in enumerate(lr.policy_periods)}

    for i, c in enumerate(lr.claims):
        path = f"claims[{i}]"
        for f in ("paid_loss", "paid_expense", "reserve", "recovery", "total_incurred"):
            if getattr(c, f) < 0:
                out.append(RuleFailure(rule="non_negative", path=f"{path}.{f}",
                                       message=f"{c.claim_number}: {f} is negative"))
        expected = c.paid_loss + c.paid_expense + c.reserve - c.recovery
        if abs(expected - c.total_incurred) > TOL:
            out.append(RuleFailure(rule="claim_arithmetic", path=f"{path}.total_incurred",
                                   message=f"{c.claim_number}: paid {c.paid_loss} + expense {c.paid_expense} + "
                                           f"reserve {c.reserve} - recovery {c.recovery} = {expected}, "
                                           f"but total incurred reads {c.total_incurred}"))
        if c.status == "Closed" and c.reserve > 0:
            out.append(RuleFailure(rule="closed_with_reserve", path=f"{path}.reserve",
                                   message=f"{c.claim_number}: closed claim still carries a {c.reserve} reserve"))
        if c.loss_date > lr.valuation_date:
            out.append(RuleFailure(rule="loss_after_valuation", path=f"{path}.loss_date",
                                   message=f"{c.claim_number}: loss date {c.loss_date} is after the valuation date"))
        if c.report_date and c.report_date < c.loss_date:
            out.append(RuleFailure(rule="reported_before_loss", path=f"{path}.report_date",
                                   message=f"{c.claim_number}: reported {c.report_date} before loss {c.loss_date}"))
        if c.policy_number not in periods:
            out.append(RuleFailure(rule="unknown_policy", path=f"{path}.policy_number",
                                   message=f"{c.claim_number}: policy {c.policy_number} is not in the document"))
        else:
            _, p = periods[c.policy_number]
            if not (p.effective_date <= c.loss_date < p.expiration_date):
                out.append(RuleFailure(rule="loss_outside_term", path=f"{path}.loss_date",
                                       message=f"{c.claim_number}: loss {c.loss_date} is outside policy term "
                                               f"{p.effective_date} to {p.expiration_date}"))

    for number, n in Counter(c.claim_number for c in lr.claims).items():
        if n > 1:
            out.append(RuleFailure(rule="duplicate_claim", path="claims",
                                   message=f"claim {number} appears {n} times"))

    for number, (i, p) in periods.items():
        mine = [c for c in lr.claims if c.policy_number == number]
        if len(mine) != p.claim_count:
            out.append(RuleFailure(rule="period_claim_count", path=f"policy_periods[{i}].claim_count",
                                   message=f"policy {number}: totals line says {p.claim_count} claims, "
                                           f"{len(mine)} were extracted"))
        total = sum((c.total_incurred for c in mine), Decimal("0"))
        if abs(total - p.total_incurred) > TOL:
            out.append(RuleFailure(rule="period_total", path=f"policy_periods[{i}].total_incurred",
                                   message=f"policy {number}: claims sum to {total}, totals line reads "
                                           f"{p.total_incurred}"))
        if p.expiration_date <= p.effective_date:
            out.append(RuleFailure(rule="term_dates", path=f"policy_periods[{i}].expiration_date",
                                   message=f"policy {number}: expiration is not after effective date"))

    ordered = sorted(lr.policy_periods, key=lambda p: p.effective_date)
    for a, b in pairwise(ordered):
        if b.effective_date < a.expiration_date:
            out.append(RuleFailure(rule="overlapping_terms", path="policy_periods", severity="warning",
                                   message=f"terms {a.policy_number} and {b.policy_number} overlap"))
    return out


def validate_extraction(ex: Extraction) -> list[RuleFailure]:
    if ex.loss_run is None:
        return [RuleFailure(rule="no_extraction", path="", message="; ".join(ex.notes) or "nothing extracted")]
    failures = [RuleFailure(rule="extractor_note", path="", message=n) for n in ex.notes]
    return failures + validate(ex.loss_run)
