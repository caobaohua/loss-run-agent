"""Typed data model for a commercial-insurance loss run.

A loss run is the claims history a carrier issues for an insured account. Underwriters
read it to price renewals, so every number here has to be right or be flagged.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

LineOfBusiness = Literal[
    "Commercial Auto",
    "General Liability",
    "Workers Compensation",
    "Commercial Property",
]
ClaimStatus = Literal["Open", "Closed", "Reopened"]

CENT = Decimal("0.01")


def money(value: Decimal | float | int | str) -> Decimal:
    """Normalize any numeric input to a Decimal rounded to cents."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Claim(_Model):
    claim_number: str = Field(description="Carrier claim number exactly as printed")
    policy_number: str = Field(description="Policy the claim was reported under")
    loss_date: date = Field(description="Date of loss")
    report_date: date | None = Field(default=None, description="Date the claim was reported")
    status: ClaimStatus
    description: str = Field(description="Short cause or description of loss")
    paid_loss: Decimal = Field(description="Indemnity paid to date")
    paid_expense: Decimal = Field(description="Allocated loss adjustment expense (ALAE) paid to date")
    reserve: Decimal = Field(description="Outstanding reserve (case reserve)")
    recovery: Decimal = Field(default=Decimal("0"),
                              description="Subrogation or salvage recovered, as a positive number")
    total_incurred: Decimal = Field(description="Paid loss + paid expense + reserve - recovery, as printed")

    @field_validator("paid_loss", "paid_expense", "reserve", "recovery", "total_incurred", mode="before")
    @classmethod
    def _money(cls, v):
        return money(v)


class PolicyPeriod(_Model):
    policy_number: str
    effective_date: date
    expiration_date: date
    claim_count: int = Field(description="Claim count printed on the totals line for this period")
    total_incurred: Decimal = Field(description="Total incurred printed on the totals line for this period")

    @field_validator("total_incurred", mode="before")
    @classmethod
    def _money(cls, v):
        return money(v)


class LossRun(_Model):
    carrier: str
    insured_name: str
    line_of_business: LineOfBusiness
    valuation_date: date = Field(description="Date the loss run values are as of")
    policy_periods: list[PolicyPeriod]
    claims: list[Claim]


class FieldEvidence(_Model):
    """Where a value came from, so a reviewer can check it in seconds."""

    path: str
    value: str
    confidence: float = Field(ge=0.0, le=1.0)
    source_text: str | None = None
    page: int | None = None


class Extraction(_Model):
    loss_run: LossRun | None
    extractor: str
    evidence: list[FieldEvidence] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0

    def confidence(self, path: str, default: float = 1.0) -> float:
        for ev in self.evidence:
            if ev.path == path:
                return ev.confidence
        return default


class RuleFailure(_Model):
    rule: str
    path: str
    message: str
    severity: Literal["error", "warning"] = "error"


class RoutingDecision(_Model):
    route: Literal["auto_accept", "human_review"]
    reasons: list[str]
