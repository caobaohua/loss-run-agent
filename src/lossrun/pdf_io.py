"""Turn a PDF into page text. Pages without a text layer (scans, faxes) go through OCR."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pdfplumber

MIN_TEXT_CHARS = 25


@dataclass
class PageText:
    page: int  # 1-based
    text: str
    ocr: bool


def _ocr_page(pdf_path: Path, index: int, dpi: int = 300) -> str:
    import pypdfium2 as pdfium
    import pytesseract

    pdf = pdfium.PdfDocument(str(pdf_path))
    from PIL import ImageFilter

    img = pdf[index].render(scale=dpi / 72).to_pil().convert("L")
    img = img.filter(ImageFilter.MedianFilter(3))  # remove speckle noise before OCR
    img = img.point(lambda v: 255 if v > 165 else 0)  # binarize
    # psm 6: treat the page as one uniform block of text, which keeps table rows on one line
    return pytesseract.image_to_string(img, config="--psm 6")


def read_pdf(pdf_path: str | Path, ocr: bool = True) -> list[PageText]:
    pdf_path = Path(pdf_path)
    pages: list[PageText] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            if len(text.strip()) >= MIN_TEXT_CHARS or not ocr:
                pages.append(PageText(i + 1, text, ocr=False))
            else:
                pages.append(PageText(i + 1, _ocr_page(pdf_path, i), ocr=True))
    return pages


def full_text(pages: list[PageText]) -> str:
    return "\n".join(f"--- page {p.page}{' (OCR)' if p.ocr else ''} ---\n{p.text}" for p in pages)
