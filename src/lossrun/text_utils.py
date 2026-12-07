"""Parsing and normalization helpers shared by extractors, validators and the evaluator."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from lossrun.schemas import money

MONEY_RE = r"\(?\$?\s?\d{1,3}(?:[,.]\d{3})*[.,]\d{2}\)?"
DATE_US_RE = r"\d{2}/\d{2}/\d{4}"
DATE_ISO_RE = r"\d{4}-\d{2}-\d{2}"
DATE_MON_RE = r"\d{2}-[A-Z][a-z]{2}-\d{4}"
ANY_DATE_RE = f"(?:{DATE_US_RE}|{DATE_ISO_RE}|{DATE_MON_RE})"

LOBS = ["Commercial Auto", "General Liability", "Workers Compensation", "Commercial Property"]


def parse_money(s: str) -> Decimal | None:
    """'$1,234.56' -> 1234.56; '(500.00)' -> 500.00 (sign handled by caller); OCR '0,00' -> 0.00."""
    s = s.strip().replace("$", "").replace(" ", "").strip("()")
    if not s:
        return None
    # The last separator before two trailing digits is the decimal point, whatever OCR made of it.
    m = re.fullmatch(r"([\d.,]*?)[.,](\d{2})", s)
    if not m:
        return None
    whole = re.sub(r"[.,]", "", m.group(1)) or "0"
    try:
        return money(Decimal(f"{whole}.{m.group(2)}"))
    except InvalidOperation:
        return None


def parse_date(s: str) -> date | None:
    s = s.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%d-%b-%Y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def match_lob(s: str) -> str | None:
    norm = re.sub(r"[^a-z]", "", s.lower())
    for lob in LOBS:
        if re.sub(r"[^a-z]", "", lob.lower()) in norm:
            return lob
    return None


def norm_text(s: str | None) -> str:
    """Case, punctuation and whitespace-insensitive form for comparing names and descriptions."""
    if s is None:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(s).lower())).strip()


def norm_id(s: str | None) -> str:
    """Identifiers compare without spaces or dashes: 'GL 123 01' == 'GL-123-01'."""
    return re.sub(r"[^A-Z0-9]", "", str(s or "").upper())


def money_variants(v: Decimal) -> list[str]:
    return [f"{v:,.2f}", f"{v:.2f}"]


def date_variants(d: date) -> list[str]:
    return [d.strftime("%m/%d/%Y"), d.isoformat(), d.strftime("%d-%b-%Y"), f"{d:%b} {d.day}, {d.year}",
            f"{d:%B} {d.day}, {d.year}", f"{d.day} {d:%b} {d.year}"]
