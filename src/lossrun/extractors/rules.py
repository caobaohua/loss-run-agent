"""Deterministic baseline: regular expressions written for the three known carrier layouts.

It is fast, free and exact on clean text, and it breaks on anything it has not seen. That
gap is what the LLM extractor, the validator and the review queue are there to close.
"""

from __future__ import annotations

import re
from decimal import Decimal

from lossrun.extractors.base import Extractor
from lossrun.pdf_io import PageText
from lossrun.schemas import Claim, Extraction, LossRun, PolicyPeriod
from lossrun.text_utils import (
    ANY_DATE_RE,
    DATE_ISO_RE,
    DATE_MON_RE,
    DATE_US_RE,
    MONEY_RE,
    match_lob,
    norm_text,
    parse_date,
    parse_money,
)

STATUS = {"OPEN": "Open", "CLOSED": "Closed", "REOPENED": "Reopened", "O": "Open", "C": "Closed", "R": "Reopened"}


def _clean_ocr(ln: str) -> str:
    """Cheap OCR cleanup: drop stray marks between columns and dots glued to dates."""
    ln = re.sub(r"(?<=\d{4})[.,;]", "", ln)
    ln = re.sub(r"(?<=\s)(?!-\s)[^\w\s$()]+(?=\s)", " ", f" {ln} ")  # keep a lone '-' (date ranges)
    ln = re.sub(r"(?<=\s)[^\w\s$()]{1,3}([A-Za-z])(?=\s)", " ", ln)  # e.g. '—s'
    return re.sub(r"\s+", " ", ln).strip()


def _lines(pages: list[PageText]) -> list[str]:
    out = []
    for p in pages:
        for ln in p.text.splitlines():
            ln = _clean_ocr(ln) if p.ocr else ln.strip()
            if ln:
                out.append(ln)
    return out


def _first(pattern: str, lines: list[str], group: int = 1) -> str | None:
    for ln in lines:
        m = re.search(pattern, ln)
        if m:
            return m.group(group).strip()
    return None


class _Builder:
    """Collects periods and claims, then assembles a LossRun and keeps notes on what it skipped."""

    def __init__(self):
        self.periods: list[dict] = []
        self.claims: list[dict] = []
        self.notes: list[str] = []

    def period(self, number, eff, exp):
        self.periods.append({"policy_number": number, "effective_date": eff, "expiration_date": exp,
                             "claim_count": 0, "total_incurred": Decimal("0")})

    def close_period(self, count, total):
        if self.periods:
            self.periods[-1].update(claim_count=count, total_incurred=total)

    def build(self, header: dict) -> LossRun | None:
        claims = []
        for c in self.claims:
            try:
                claims.append(Claim(**c))
            except Exception as e:  # noqa: BLE001 - record and keep going
                self.notes.append(f"dropped claim {c.get('claim_number')}: {type(e).__name__}")
        periods = []
        for p in self.periods:
            try:
                periods.append(PolicyPeriod(**p))
            except Exception as e:  # noqa: BLE001
                self.notes.append(f"dropped period {p.get('policy_number')}: {type(e).__name__}")
        try:
            return LossRun(policy_periods=periods, claims=claims, **header)
        except Exception as e:  # noqa: BLE001
            self.notes.append(f"header incomplete: {e.__class__.__name__}")
            return None


def _money_tail(line: str, n: int) -> list[str]:
    found = re.findall(MONEY_RE, line)
    return found[-n:] if len(found) >= n else []


TABLE_HEADER = "Claim No. Loss Date Reported Status Description Paid Loss Paid Exp. Reserve Recovery Total Incurred"


def _parse_table(lines: list[str]) -> tuple[LossRun | None, list[str]]:
    b = _Builder()
    # These rules read amounts by position, so they are only safe on the exact header they were written for.
    headers = {norm_text(ln) for ln in lines if norm_text(ln).startswith("claim no")}
    if headers and headers != {norm_text(TABLE_HEADER)}:
        b.notes.append("layout drift: table header differs from the one these rules were written for")
    header = {
        "carrier": (_first(r"^(.*?)\s+LOSS RUN REPORT", lines) or "").title(),
        "insured_name": _first(r"Insured:\s*(.+)", lines),
        "line_of_business": match_lob(_first(r"Line of Business:\s*(.+)", lines) or ""),
        "valuation_date": parse_date(_first(rf"Valuation Date:\s*({DATE_US_RE})", lines) or ""),
    }
    current_policy, last_claim = None, None
    for ln in lines:
        m = re.search(rf"Policy Number:\s*(\S+)\s+Policy Period:\s*({DATE_US_RE})\s*-\s*({DATE_US_RE})", ln)
        if m:
            current_policy, last_claim = m.group(1), None
            b.period(current_policy, parse_date(m.group(2)), parse_date(m.group(3)))
            continue
        if "(continued)" in ln or ln.startswith("Claim No.") or re.fullmatch(r"Page \d+", ln):
            continue
        m = re.search(rf"Period Total:\s*(\d+)\s+claims?\s+({MONEY_RE})", ln)
        if m:
            b.close_period(int(m.group(1)), parse_money(m.group(2)))
            last_claim = None
            continue
        if "No losses reported" in ln:
            last_claim = None
            continue
        m = re.match(rf"(BH\d{{8}})\s+({DATE_US_RE})\s+({DATE_US_RE})?\s*(Open|Closed|Reopened)\s+(.*)$", ln)
        if m:
            amounts = _money_tail(m.group(5), 5)
            desc = re.split(r"\s*\$", m.group(5))[0].strip()
            if len(amounts) != 5:
                b.notes.append(f"could not read amounts for {m.group(1)}")
                continue
            paid, exp_, res, rec, inc = (parse_money(a) for a in amounts)
            last_claim = {"claim_number": m.group(1), "policy_number": current_policy,
                          "loss_date": parse_date(m.group(2)),
                          "report_date": parse_date(m.group(3)) if m.group(3) else None,
                          "status": m.group(4), "description": desc, "paid_loss": paid, "paid_expense": exp_,
                          "reserve": res, "recovery": rec, "total_incurred": inc}
            b.claims.append(last_claim)
            continue
        if last_claim is not None and re.fullmatch(r"[A-Za-z0-9 ,.\-'/]+", ln) and not re.search(MONEY_RE, ln):
            last_claim["description"] += " " + ln  # wrapped description line
    return b.build(header), b.notes


def _parse_block(lines: list[str]) -> tuple[LossRun | None, list[str]]:
    b = _Builder()
    header = {
        "carrier": (lines[0] if lines else "").title(),
        "insured_name": _first(r"Named Insured:\s*(.+)", lines),
        "line_of_business": match_lob(_first(r"Coverage:\s*(.+)", lines) or ""),
        "valuation_date": parse_date(_first(rf"Values as of:\s*({DATE_ISO_RE})", lines) or ""),
    }
    current_policy, claim = None, None
    for ln in lines:
        m = re.search(rf"^Policy\s+(.+?)\s+Term\s+({DATE_ISO_RE})\s+to\s+({DATE_ISO_RE})", ln)
        if m:
            current_policy = m.group(1).strip()
            b.period(current_policy, parse_date(m.group(2)), parse_date(m.group(3)))
            continue
        m = re.search(r"Claim Number:\s*(\S+)\s+Status:\s*(\w+)", ln)
        if m:
            claim = {"claim_number": m.group(1), "policy_number": current_policy,
                     "status": STATUS.get(m.group(2).upper(), m.group(2).title()), "report_date": None}
            b.claims.append(claim)
            continue
        if claim is None:
            continue
        m = re.search(rf"Date of Loss:\s*({DATE_ISO_RE})(?:\s+Date Reported:\s*({DATE_ISO_RE}))?", ln)
        if m and "loss_date" in claim:
            # A second loss date before a new claim header: a header was unreadable. Never overwrite.
            b.notes.append(f"unreadable claim header after {claim['claim_number']}; following claim skipped")
            claim = None
            continue
        if m:
            claim["loss_date"] = parse_date(m.group(1))
            claim["report_date"] = parse_date(m.group(2)) if m.group(2) else None
            continue
        m = re.search(r"Description:\s*(.+)", ln)
        if m:
            claim["description"] = m.group(1).strip()
            continue
        if "Indemnity Paid" in ln:
            for key, label in (("paid_loss", "Indemnity Paid"), ("paid_expense", "Expense Paid"),
                               ("reserve", "Outstanding"), ("recovery", "Recovery"),
                               ("total_incurred", "Total Incurred")):
                mm = re.search(rf"{label}:\s*({MONEY_RE})", ln)
                if mm:
                    claim[key] = parse_money(mm.group(1))
            continue
        m = re.search(rf"Term Summary:\s*(\d+)\s+claims?,\s*Total Incurred\s+({MONEY_RE})", ln)
        if m:
            b.close_period(int(m.group(1)), parse_money(m.group(2)))
            claim = None
    return b.build(header), b.notes


def _parse_wide(lines: list[str]) -> tuple[LossRun | None, list[str]]:
    b = _Builder()
    header = {
        "carrier": (_first(r"^(.*?)\s+-\s+LOSS EXPERIENCE", lines) or "").title(),
        "insured_name": _first(r"Account:\s*(.+?)\s+LOB:", lines),
        "line_of_business": match_lob(_first(r"LOB:\s*(.+?)\s+Evaluated:", lines) or ""),
        "valuation_date": parse_date(_first(rf"Evaluated:\s*({DATE_MON_RE})", lines) or ""),
    }
    current_policy = None
    for ln in lines:
        m = re.search(rf"^POLICY\s+(\S+)\s+EFF\s+({DATE_MON_RE})\s+EXP\s+({DATE_MON_RE})", ln)
        if m:
            current_policy = m.group(1)
            b.period(current_policy, parse_date(m.group(2)), parse_date(m.group(3)))
            continue
        m = re.search(rf"POLICY TOTAL\s+CLAIMS\s+(\d+)\s+INCURRED\s+({MONEY_RE})", ln)
        if m:
            b.close_period(int(m.group(1)), parse_money(m.group(2)))
            continue
        m = re.match(rf"(L\d{{7}})\s+({DATE_MON_RE})\s+([OCR])\s+(.*)$", ln)
        if m:
            amounts = _money_tail(m.group(4), 5)
            if len(amounts) != 5:
                b.notes.append(f"could not read amounts for {m.group(1)}")
                continue
            desc = re.split(rf"\s+{MONEY_RE}", m.group(4))[0].strip()
            paid, exp_, res, rec, inc = (parse_money(a) for a in amounts)
            b.claims.append({"claim_number": m.group(1), "policy_number": current_policy,
                             "loss_date": parse_date(m.group(2)), "report_date": None,
                             "status": STATUS[m.group(3)], "description": desc, "paid_loss": paid,
                             "paid_expense": exp_, "reserve": res, "recovery": rec, "total_incurred": inc})
    return b.build(header), b.notes


PARSERS = {"table": _parse_table, "block": _parse_block, "wide": _parse_wide}


class RulesExtractor(Extractor):
    name = "rules"

    def extract(self, pages: list[PageText], layout: str) -> Extraction:
        parser = PARSERS.get(layout)
        if parser is None:
            return Extraction(loss_run=None, extractor=self.name, notes=[f"no rules for layout '{layout}'"])
        loss_run, notes = parser(_lines(pages))
        return Extraction(loss_run=loss_run, extractor=self.name, notes=notes)


__all__ = ["RulesExtractor", "ANY_DATE_RE"]
