"""Evidence grounding: every extracted value must be findable in the source document.

Model-reported confidence is poorly calibrated, so confidence here is earned:

* A claim's values are searched for near that claim's own number, and a policy term's values
  inside that term's own section. Finding "12/01/2024" somewhere on the page proves little;
  finding it on the right row proves a lot.
* A value read from an OCR'd page is trusted less than one from a native text layer.
* A value found only elsewhere in the document is trusted less again, and a value that cannot
  be found at all gets a low score and goes to a person.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from lossrun.pdf_io import PageText
from lossrun.schemas import Extraction, FieldEvidence, LossRun
from lossrun.text_utils import date_variants, money_variants, norm_id, norm_text

CONF_TEXT_LAYER = 0.97
CONF_OCR = 0.85
OFF_ANCHOR_FACTOR = 0.9  # found in the document, but not on the row or section it belongs to
CONF_NOT_FOUND = 0.30

Line = tuple[PageText, str]


def _doc_lines(pages: list[PageText]) -> list[Line]:
    return [(p, ln) for p in pages for ln in p.text.splitlines() if ln.strip()]


def _in_order(words: list[str], hay: list[str]) -> bool:
    """True if words appear in hay in order and contiguously, except for one gap of other tokens."""
    for start in range(len(hay)):
        if hay[start] != words[0]:
            continue
        i, j, gaps = 0, start, 0
        while i < len(words) and j < len(hay):
            if hay[j] == words[i]:
                i += 1
            elif i > 0 and hay[j - 1] == words[i - 1]:
                gaps += 1
                if gaps > 1:
                    break
            j += 1
        if i == len(words):
            return True
    return False


def _search(value, lines: list[Line]) -> Line | None:
    if not lines:
        return None
    if isinstance(value, (Decimal, date)):
        variants = money_variants(value) if isinstance(value, Decimal) else date_variants(value)
        for line in lines:
            if any(v in line[1] for v in variants):
                return line
        return None
    target_id, target_txt = norm_id(value), norm_text(value)
    for line in lines:
        if (len(target_id) >= 5 and target_id in norm_id(line[1])) or (target_txt and target_txt in norm_text(line[1])):
            return line
    words = target_txt.split()
    if len(words) >= 3:  # wrapped text: split over two lines, possibly with amounts printed in between
        for a, b in zip(lines, lines[1:] + [lines[-1]], strict=True):
            if _in_order(words, norm_text(a[1] + " " + b[1]).split()):
                return a
    return None


def _window(lines: list[Line], anchor: str, others: list[str], max_lines: int) -> list[Line]:
    """Lines from the one that contains `anchor` up to (not including) the next one with another anchor."""
    a = norm_id(anchor)
    others_n = [o for o in (norm_id(x) for x in others) if o and o != a]
    start = next((i for i, (_, ln) in enumerate(lines) if a and a in norm_id(ln)), None)
    if start is None:
        return []
    out = [lines[start]]
    for line in lines[start + 1:]:
        nid = norm_id(line[1])
        if len(out) >= max_lines or any(o in nid for o in others_n):
            break
        out.append(line)
    return out


def iter_fields(lr: LossRun):
    """Yield (path, value) for every field a reviewer might need to check."""
    yield "carrier", lr.carrier
    yield "insured_name", lr.insured_name
    yield "line_of_business", lr.line_of_business
    yield "valuation_date", lr.valuation_date
    for i, p in enumerate(lr.policy_periods):
        for f in ("policy_number", "effective_date", "expiration_date", "total_incurred"):
            yield f"policy_periods[{i}].{f}", getattr(p, f)
    for i, c in enumerate(lr.claims):
        for f in ("claim_number", "loss_date", "report_date", "status", "description", "paid_loss",
                  "paid_expense", "reserve", "recovery", "total_incurred"):
            v = getattr(c, f)
            if v is not None:
                yield f"claims[{i}].{f}", v


# Fields printed differently from how they are stored (codes, upper case), so a literal search would be unfair.
_SKIP = re.compile(r"(line_of_business|status|carrier)$")
_INDEXED = re.compile(r"^(claims|policy_periods)\[(\d+)\]\.")


def ground(extraction: Extraction, pages: list[PageText]) -> Extraction:
    """Replace evidence with grounded evidence and confidence for every field."""
    lr = extraction.loss_run
    if lr is None:
        return extraction
    lines = _doc_lines(pages)
    claim_ids = [c.claim_number for c in lr.claims]
    policy_ids = [p.policy_number for p in lr.policy_periods]
    windows: dict[str, list[Line]] = {}
    for i, c in enumerate(lr.claims):
        windows[f"claims[{i}]"] = _window(lines, c.claim_number, claim_ids, max_lines=5)
    for i, p in enumerate(lr.policy_periods):
        windows[f"policy_periods[{i}]"] = _window(lines, p.policy_number, policy_ids, max_lines=400)

    stated = {e.path: e for e in extraction.evidence}
    evidence = []
    for path, value in iter_fields(lr):
        if _SKIP.search(path):
            conf = min(stated[path].confidence, CONF_TEXT_LAYER) if path in stated else CONF_TEXT_LAYER
            evidence.append(FieldEvidence(path=path, value=str(value), confidence=conf))
            continue
        m = _INDEXED.match(path)
        factor = 1.0
        if m:
            win = windows.get(f"{m.group(1)}[{m.group(2)}]", [])
            hit = _search(value, win)
            if hit is None and m.group(1) == "policy_periods" and path.endswith("total_incurred") and value == 0:
                # "No losses reported" is how carriers print a zero total
                hit = next((ln for ln in win if re.search(r"no (losses|claims)", ln[1], re.I)), None)
            if hit is None:
                hit, factor = _search(value, lines), OFF_ANCHOR_FACTOR
        else:
            hit = _search(value, lines)
        if hit is None:
            conf = CONF_NOT_FOUND
        else:
            conf = round((CONF_OCR if hit[0].ocr else CONF_TEXT_LAYER) * factor, 3)
        if path in stated:  # the extractor said it was unsure: never raise confidence above that
            conf = min(conf, stated[path].confidence)
        evidence.append(FieldEvidence(path=path, value=str(value), confidence=conf,
                                      source_text=hit[1].strip()[:240] if hit else None,
                                      page=hit[0].page if hit else None))
    return extraction.model_copy(update={"evidence": evidence})
