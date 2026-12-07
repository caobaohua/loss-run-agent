"""Render a gold LossRun into a PDF in one of three carrier layouts, optionally as a noisy scan."""

from __future__ import annotations

import io
import random
import textwrap
from datetime import date
from decimal import Decimal
from pathlib import Path

from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen.canvas import Canvas

from lossrun.schemas import LossRun

FONT, BOLD = "Helvetica", "Helvetica-Bold"


def usd(v: Decimal, dollar: bool = True) -> str:
    s = f"{abs(v):,.2f}"
    return ("$" if dollar else "") + s


def paren(v: Decimal) -> str:
    """Accounting style: recoveries print as negatives in parentheses."""
    return f"({v:,.2f})" if v else "0.00"


def d_us(d: date) -> str:
    return d.strftime("%m/%d/%Y")


def d_iso(d: date) -> str:
    return d.isoformat()


def d_mon(d: date) -> str:
    return d.strftime("%d-%b-%Y")


class _Writer:
    """Tiny cursor over a ReportLab canvas with automatic page breaks."""

    def __init__(self, path: Path | io.BytesIO, pagesize, size: float, on_new_page=None):
        self.c = Canvas(path if isinstance(path, io.BytesIO) else str(path), pagesize=pagesize)
        self.w, self.h = pagesize
        self.size = size
        self.y = self.h - 40
        self.page = 1
        self.on_new_page = on_new_page

    def need(self, lines: int):
        if self.y - lines * (self.size + 3) < 50:
            self.new_page()

    def new_page(self):
        self.c.setFont(FONT, 7)
        self.c.drawRightString(self.w - 36, 24, f"Page {self.page}")
        self.c.showPage()
        self.page += 1
        self.y = self.h - 40
        if self.on_new_page:
            self.on_new_page(self)

    def text(self, x, s, bold=False, size=None, right=False):
        self.c.setFont(BOLD if bold else FONT, size or self.size)
        (self.c.drawRightString if right else self.c.drawString)(x, self.y, s)

    def nl(self, k: float = 1.0):
        self.y -= k * (self.size + 3)

    def save(self):
        self.c.setFont(FONT, 7)
        self.c.drawRightString(self.w - 36, 24, f"Page {self.page}")
        self.c.save()


# ----------------------------------------------------------------------------- table layout
_T_COLS = [("Claim No.", 36, False), ("Loss Date", 100, False), ("Reported", 152, False), ("Status", 204, False),
           ("Description", 246, False), ("Paid Loss", 500, True), ("Paid Exp.", 562, True), ("Reserve", 624, True),
           ("Recovery", 686, True), ("Total Incurred", 756, True)]


# 2026 format: same report, but "Paid Exp." now comes before "Paid Loss".
_T2_COLS = _T_COLS[:5] + [("Paid Exp.", 500, True), ("Paid Loss", 562, True)] + _T_COLS[7:]


def _table_header(w: _Writer, cols=_T_COLS):
    for name, x, right in cols:
        w.text(x, name, bold=True, right=right)
    w.nl()
    w.c.line(36, w.y + w.size, 756, w.y + w.size)


def render_table(lr: LossRun, out, v2: bool = False) -> None:
    cols = _T2_COLS if v2 else _T_COLS
    w = _Writer(out, landscape(letter), 7.5)
    w.text(36, lr.carrier.upper(), bold=True, size=13)
    w.text(756, "LOSS RUN REPORT", bold=True, size=11, right=True)
    w.nl(2)
    w.text(36, f"Insured: {lr.insured_name}")
    w.nl()
    w.text(36, f"Line of Business: {lr.line_of_business}")
    w.nl()
    w.text(36, f"Valuation Date: {d_us(lr.valuation_date)}")
    w.nl(2)
    claims_by_policy = {p.policy_number: [c for c in lr.claims if c.policy_number == p.policy_number]
                        for p in lr.policy_periods}
    for p in lr.policy_periods:
        w.need(5)
        w.text(36, f"Policy Number: {p.policy_number}    Policy Period: {d_us(p.effective_date)} - "
                   f"{d_us(p.expiration_date)}", bold=True)
        w.nl()
        pcs = claims_by_policy[p.policy_number]
        if not pcs:
            w.text(46, "No losses reported for this policy period.")
            w.nl(2)
            continue
        _table_header(w, cols)
        w.on_new_page = lambda wr, pn=p.policy_number: (wr.text(36, f"Policy Number: {pn} (continued)", bold=True),
                                                         wr.nl(), _table_header(wr, cols))
        for c in pcs:
            desc = textwrap.wrap(c.description, 40)
            w.need(len(desc))
            paid = [usd(c.paid_expense), usd(c.paid_loss)] if v2 else [usd(c.paid_loss), usd(c.paid_expense)]
            vals = [c.claim_number, d_us(c.loss_date), d_us(c.report_date) if c.report_date else "", c.status,
                    desc[0], *paid, usd(c.reserve), usd(c.recovery), usd(c.total_incurred)]
            for (_, x, right), v in zip(cols, vals, strict=True):
                w.text(x, v, right=right)
            for extra in desc[1:]:
                w.nl()
                w.text(246, extra)
            w.nl()
        w.on_new_page = None
        w.c.line(500, w.y + w.size + 1, 756, w.y + w.size + 1)
        w.text(36, f"Period Total: {p.claim_count} claim{'s' if p.claim_count != 1 else ''}", bold=True)
        w.text(756, usd(p.total_incurred), bold=True, right=True)
        w.nl(2)
    w.save()


# ----------------------------------------------------------------------------- block layout
def render_block(lr: LossRun, out) -> None:
    w = _Writer(out, letter, 8.5)
    w.text(40, lr.carrier.upper(), bold=True, size=13)
    w.nl(1.6)
    w.text(40, "Claims History Report", bold=True, size=10)
    w.nl(1.6)
    w.text(40, f"Named Insured: {lr.insured_name}")
    w.nl()
    w.text(40, f"Coverage: {lr.line_of_business}")
    w.nl()
    w.text(40, f"Values as of: {d_iso(lr.valuation_date)}")
    w.nl(2)
    for p in lr.policy_periods:
        w.need(3)
        w.text(40, f"Policy {p.policy_number}   Term {d_iso(p.effective_date)} to {d_iso(p.expiration_date)}",
               bold=True)
        w.nl(1.4)
        pcs = [c for c in lr.claims if c.policy_number == p.policy_number]
        for c in pcs:
            w.need(5)
            w.text(52, f"Claim Number: {c.claim_number}")
            w.text(300, f"Status: {c.status.upper()}")
            w.nl()
            rd = f"    Date Reported: {d_iso(c.report_date)}" if c.report_date else ""
            w.text(52, f"Date of Loss: {d_iso(c.loss_date)}{rd}")
            w.nl()
            w.text(52, f"Description: {c.description}")
            w.nl()
            w.text(52, f"Indemnity Paid: {usd(c.paid_loss, False)}   Expense Paid: {usd(c.paid_expense, False)}   "
                       f"Outstanding: {usd(c.reserve, False)}   Recovery: {usd(c.recovery, False)}   "
                       f"Total Incurred: {usd(c.total_incurred, False)}")
            w.nl(1.6)
        label = "claim" if p.claim_count == 1 else "claims"
        w.text(52, f"Term Summary: {p.claim_count} {label}, Total Incurred {usd(p.total_incurred, False)}", bold=True)
        w.nl(2.2)
    w.save()


# ----------------------------------------------------------------------------- wide layout
_W_COLS = [("Clm #", 36, False), ("DOL", 96, False), ("Stat", 152, False), ("Cause", 180, False),
           ("Indemnity", 470, True), ("ALAE", 540, True), ("O/S Rsv", 610, True), ("Subro/Salv", 686, True),
           ("Incurred", 756, True)]
_STAT = {"Open": "O", "Closed": "C", "Reopened": "R"}


def _wide_header(w: _Writer):
    for name, x, right in _W_COLS:
        w.text(x, name, bold=True, right=right)
    w.nl()


def render_wide(lr: LossRun, out) -> None:
    w = _Writer(out, landscape(letter), 7.5)
    w.text(36, f"{lr.carrier.upper()}  -  LOSS EXPERIENCE", bold=True, size=11)
    w.nl(2)
    w.text(36, f"Account: {lr.insured_name}")
    w.text(330, f"LOB: {lr.line_of_business.upper()}")
    w.text(560, f"Evaluated: {d_mon(lr.valuation_date)}")
    w.nl(2)
    for p in lr.policy_periods:
        w.need(4)
        w.text(36, f"POLICY {p.policy_number}  EFF {d_mon(p.effective_date)}  EXP {d_mon(p.expiration_date)}",
               bold=True)
        w.nl()
        pcs = [c for c in lr.claims if c.policy_number == p.policy_number]
        if not pcs:
            w.text(36, "*** NO LOSSES REPORTED ***")
            w.nl(2)
            continue
        _wide_header(w)
        w.on_new_page = lambda wr: _wide_header(wr)
        for c in pcs:
            w.need(1)
            vals = [c.claim_number, d_mon(c.loss_date), _STAT[c.status], c.description, usd(c.paid_loss, False),
                    usd(c.paid_expense, False), usd(c.reserve, False), paren(c.recovery),
                    usd(c.total_incurred, False)]
            for (_, x, right), v in zip(_W_COLS, vals, strict=True):
                w.text(x, v, right=right)
            w.nl()
        w.on_new_page = None
        w.text(36, f"POLICY TOTAL   CLAIMS {p.claim_count}   INCURRED {usd(p.total_incurred, False)}", bold=True)
        w.nl(2)
    w.save()


# ----------------------------------------------------------------------------- ledger layout (unseen)
def _d_short(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


def _d_day(d: date) -> str:
    return f"{d.day} {d:%b} {d.year}"


def render_ledger(lr: LossRun, out) -> None:
    w = _Writer(out, letter, 8.5)
    w.text(40, lr.carrier.upper(), bold=True, size=13)
    w.nl(1.6)
    w.text(40, "Loss History \u00b7 prepared for underwriting review", size=9)
    w.nl(2)
    w.text(40, "Account")
    w.text(150, lr.insured_name)
    w.nl()
    w.text(40, "Coverage line")
    w.text(150, lr.line_of_business)
    w.nl()
    w.text(40, "Valued through")
    w.text(150, f"{lr.valuation_date:%B} {lr.valuation_date.day}, {lr.valuation_date.year}")
    w.nl(2)
    for p in lr.policy_periods:
        w.need(4)
        label = "claim" if p.claim_count == 1 else "claims"
        term = f"{_d_short(p.effective_date)} \u2013 {_d_short(p.expiration_date)}"
        w.text(40, f"Policy {p.policy_number}  |  {term}  |  "
                   f"{p.claim_count} {label}  |  Incurred {usd(p.total_incurred)}", bold=True)
        w.nl(1.4)
        pcs = [c for c in lr.claims if c.policy_number == p.policy_number]
        if not pcs:
            w.text(56, "No claims.")
            w.nl(1.8)
            continue
        for n, c in enumerate(pcs, 1):
            w.need(4)
            rep = f", reported {_d_day(c.report_date)}" if c.report_date else ""
            w.text(52, f"{n}. {c.claim_number}   {c.status.upper()}   loss {_d_day(c.loss_date)}{rep}")
            w.nl()
            w.text(64, c.description)
            w.nl()
            rec = f"({usd(c.recovery)})" if c.recovery else usd(c.recovery)
            w.text(64, f"Loss paid {usd(c.paid_loss)} \u00b7 Expense paid {usd(c.paid_expense)} \u00b7 "
                       f"Reserve {usd(c.reserve)} \u00b7 Recovered {rec} \u00b7 Incurred {usd(c.total_incurred)}")
            w.nl(1.6)
        w.nl(0.6)
    w.save()


RENDERERS = {"table": render_table, "table_v2": lambda lr, out: render_table(lr, out, v2=True),
             "block": render_block, "wide": render_wide, "ledger": render_ledger}


def make_scan(pdf_bytes: bytes, out_path: Path, seed: int, dpi: int = 200) -> None:
    """Rasterize a PDF and degrade it like a fax or office scan; the result has no text layer."""
    import pypdfium2 as pdfium
    from PIL import Image, ImageFilter

    rng = random.Random(seed)
    pdf = pdfium.PdfDocument(pdf_bytes)
    pages = []
    for i in range(len(pdf)):
        img = pdf[i].render(scale=dpi / 72).to_pil().convert("L")
        img = img.rotate(rng.uniform(-0.35, 0.35), resample=Image.BICUBIC, expand=False, fillcolor=255)
        img = img.filter(ImageFilter.GaussianBlur(radius=0.6))
        px = img.load()
        for _ in range(img.width * img.height // 2500):  # speckle noise
            x, y = rng.randrange(img.width), rng.randrange(img.height)
            px[x, y] = rng.choice([0, 90, 160])
        pages.append(img)
    pages[0].save(out_path, "PDF", resolution=dpi, save_all=True, append_images=pages[1:])


def render(lr: LossRun, layout: str, out_path: Path, scanned: bool = False, seed: int = 0) -> None:
    buf = io.BytesIO()
    RENDERERS[layout](lr, buf)
    if scanned:
        make_scan(buf.getvalue(), out_path, seed)
    else:
        out_path.write_bytes(buf.getvalue())
