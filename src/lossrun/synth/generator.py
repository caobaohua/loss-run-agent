"""Generate synthetic loss runs with gold labels.

All carriers, insureds, people and numbers are fictional. Nothing here is real
policyholder data, so the dataset is safe to publish.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from lossrun.schemas import Claim, LossRun, PolicyPeriod, money

# carrier name -> layout family it prints in
CARRIERS = {
    "Blue Heron Casualty Company": "table",
    "Granite Ridge Mutual Insurance": "block",
    "Lakeshore Specialty Insurance Co.": "wide",
    # No rules were written for this carrier: it tests generalization to an unseen layout.
    "Copperline Indemnity Corp.": "ledger",
}
# Share of Blue Heron documents printed in its newer format, with the paid columns swapped.
# The amounts still add up, so a parser that trusts column positions fails silently.
TABLE_V2_SHARE = 0.4

_PREFIX = ["Pacific", "Sierra", "Golden", "Harbor", "Summit", "Redwood", "Mesa", "Canyon", "Cedar", "Bayview",
           "Ironwood", "Silver Creek", "Twin Oaks", "Prairie", "Coastal", "Northgate", "Valley", "Riverside"]
_CORE = {
    "Commercial Auto": ["Freight", "Logistics", "Hauling", "Transport", "Express Lines", "Delivery"],
    "General Liability": ["Bakery", "Fitness Studio", "Hardware", "Market", "Coffee Roasters", "Event Rentals"],
    "Workers Compensation": ["Builders", "Landscaping", "Roofing", "Packaging", "Staffing", "Warehousing"],
    "Commercial Property": ["Properties", "Self Storage", "Plaza Partners", "Manufacturing", "Cold Storage",
                            "Holdings"],
}
_SUFFIX = ["LLC", "Inc.", "Co.", "Corp.", "Group LLC"]

DESCRIPTIONS = {
    "Commercial Auto": [
        "Insured rear-ended third party at signal", "Backing incident at customer loading dock",
        "Trailer swing struck parked vehicle", "Cargo shifted causing rollover on ramp",
        "Third party sideswiped insured tractor on I-5", "Windshield struck by debris",
        "Insured vehicle hit while legally parked", "Jackknife on wet pavement, bodily injury to claimant",
    ],
    "General Liability": [
        "Customer slip and fall on wet floor", "Product caused allergic reaction",
        "Trip over extension cord at event", "Damage to client property during install",
        "Falling shelf item struck customer", "Food borne illness complaint",
    ],
    "Workers Compensation": [
        "Lower back strain lifting boxes", "Fall from ladder, fractured wrist",
        "Laceration from box cutter", "Repetitive motion injury, right shoulder",
        "Struck by forklift in aisle 4", "Heat exhaustion on job site",
    ],
    "Commercial Property": [
        "Water damage from burst pipe", "Roof damage from wind storm", "Kitchen fire, smoke damage",
        "Vandalism to storefront glass", "Theft of tools from secured unit", "Hail damage to rooftop units",
    ],
}

_LOB_CODE = {"Commercial Auto": "CA", "General Liability": "GL", "Workers Compensation": "WC",
             "Commercial Property": "CP"}


@dataclass
class GeneratedDoc:
    doc_id: str
    layout: str  # table | table_v2 | block | wide | ledger
    scanned: bool
    gold: LossRun


def _insured(rng: random.Random, lob: str) -> str:
    return f"{rng.choice(_PREFIX)} {rng.choice(_CORE[lob])} {rng.choice(_SUFFIX)}"


def _policy_number(rng: random.Random, carrier: str, lob: str, term: int) -> str:
    code = _LOB_CODE[lob]
    base = rng.randint(1000000, 9999999)
    if carrier.startswith("Blue Heron"):
        return f"{code}-{base}-{term:02d}"
    if carrier.startswith("Granite"):
        return f"{code} {base} {term:02d}"
    if carrier.startswith("Copperline"):
        return f"CI/{code}/{base}/{term}"
    return f"LSI{code}{base}{term}"


def _claim_number(rng: random.Random, carrier: str, loss: date) -> str:
    if carrier.startswith("Blue Heron"):
        return f"BH{loss.year % 100:02d}{rng.randint(100000, 999999)}"
    if carrier.startswith("Granite"):
        return f"GRM-{loss.year}-{rng.randint(10000, 99999)}"
    if carrier.startswith("Copperline"):
        return f"CI-{rng.randint(10000, 99999)}-{rng.choice('ABCDEFGH')}"
    return f"L{rng.randint(1000000, 9999999)}"


def _amount(rng: random.Random, median: float, sigma: float = 1.0) -> Decimal:
    return money(round(rng.lognormvariate(0, sigma) * median, 2))


def _make_claim(rng: random.Random, carrier: str, lob: str, policy: PolicyPeriod, valuation: date,
                with_report_date: bool) -> Claim:
    span = (min(policy.expiration_date, valuation) - policy.effective_date).days
    loss = policy.effective_date + timedelta(days=rng.randint(0, max(span - 1, 0)))
    report = min(loss + timedelta(days=rng.choice([0, 1, 2, 3, 5, 7, 14, 30, 45])), valuation)
    age_days = (valuation - loss).days
    p_open = 0.65 if age_days < 365 else 0.15
    roll = rng.random()
    status = "Open" if roll < p_open else ("Reopened" if roll < p_open + 0.05 else "Closed")

    severity = {"Commercial Auto": 9000, "General Liability": 7000, "Workers Compensation": 6000,
                "Commercial Property": 11000}[lob]
    large = rng.random() < 0.06
    paid_loss = _amount(rng, severity * (12 if large else 1))
    if rng.random() < 0.12:  # record-only or denied claim
        paid_loss = money(0)
    if paid_loss:
        paid_expense = money(paid_loss * Decimal(str(round(rng.uniform(0.04, 0.25), 3))))
    else:
        paid_expense = _amount(rng, 400)
    reserve = money(0) if status == "Closed" else _amount(rng, severity * (6 if large else 0.8))
    recovery = money(0)
    if lob in ("Commercial Auto", "Commercial Property") and status == "Closed" and rng.random() < 0.18:
        recovery = money(paid_loss * Decimal(str(round(rng.uniform(0.2, 0.9), 2))))
    total = paid_loss + paid_expense + reserve - recovery
    return Claim(
        claim_number=_claim_number(rng, carrier, loss),
        policy_number=policy.policy_number,
        loss_date=loss,
        report_date=report if with_report_date else None,
        status=status,
        description=rng.choice(DESCRIPTIONS[lob]),
        paid_loss=paid_loss,
        paid_expense=paid_expense,
        reserve=reserve,
        recovery=recovery,
        total_incurred=total,
    )


def generate_doc(rng: random.Random, doc_id: str, carrier: str | None = None,
                 scanned: bool = False, printed_total_error_rate: float = 0.06) -> GeneratedDoc:
    carrier = carrier or rng.choice(list(CARRIERS))
    layout = CARRIERS[carrier]
    if layout == "table" and rng.random() < TABLE_V2_SHARE:
        layout = "table_v2"
    lob = rng.choice(list(DESCRIPTIONS))
    valuation = date(2026, 1, 1) + timedelta(days=rng.randint(0, 300))
    n_terms = rng.randint(3, 5)
    first_eff = date(valuation.year - n_terms, rng.randint(1, 12), 1)
    with_report = layout != "wide"  # the wide carrier does not print report dates

    periods: list[PolicyPeriod] = []
    claims: list[Claim] = []
    for t in range(n_terms):
        eff = date(first_eff.year + t, first_eff.month, 1)
        exp = date(eff.year + 1, eff.month, 1)
        if eff >= valuation:
            break
        placeholder = PolicyPeriod(policy_number=_policy_number(rng, carrier, lob, t + 1), effective_date=eff,
                                   expiration_date=exp, claim_count=0, total_incurred=0)
        k = rng.choices([0, 1, 2, 3, 4, 5, 6], weights=[14, 22, 22, 16, 12, 8, 6])[0]
        pc = sorted((_make_claim(rng, carrier, lob, placeholder, valuation, with_report) for _ in range(k)),
                    key=lambda c: c.loss_date)
        total = sum((c.total_incurred for c in pc), Decimal("0"))
        if pc and rng.random() < printed_total_error_rate:
            # Carriers occasionally print a stale or wrong period total. Gold keeps what is printed;
            # the validator must catch the mismatch and send the document to a person.
            total = total + money(rng.choice([-1, 1]) * rng.randint(250, 5000))
        periods.append(placeholder.model_copy(update={"claim_count": len(pc), "total_incurred": money(total)}))
        claims.extend(pc)

    gold = LossRun(carrier=carrier, insured_name=_insured(rng, lob), line_of_business=lob,
                   valuation_date=valuation, policy_periods=periods, claims=claims)
    return GeneratedDoc(doc_id=doc_id, layout=layout, scanned=scanned, gold=gold)


def generate_dataset(n: int = 60, seed: int = 7, scanned_share: float = 0.17) -> list[GeneratedDoc]:
    rng = random.Random(seed)
    docs = []
    carriers = list(CARRIERS)
    for i in range(n):
        carrier = carriers[i % len(carriers)]
        scanned = CARRIERS[carrier] in ("table", "block") and rng.random() < scanned_share * 2
        docs.append(generate_doc(rng, f"LR-{i + 1:04d}", carrier=carrier, scanned=scanned))
    return docs
