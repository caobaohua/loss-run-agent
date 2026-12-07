"""Write the synthetic evaluation set to disk: PDFs, gold JSON and a manifest."""

from __future__ import annotations

import json
from pathlib import Path

from lossrun.synth.generator import generate_dataset
from lossrun.synth.render import render


def build(out_dir: Path, n: int = 60, seed: int = 7) -> list[dict]:
    pdf_dir, gold_dir = out_dir / "pdfs", out_dir / "gold"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    gold_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for i, doc in enumerate(generate_dataset(n=n, seed=seed)):
        pdf_path = pdf_dir / f"{doc.doc_id}.pdf"
        render(doc.gold, doc.layout, pdf_path, scanned=doc.scanned, seed=seed * 1000 + i)
        (gold_dir / f"{doc.doc_id}.json").write_text(doc.gold.model_dump_json(indent=2))
        manifest.append({"doc_id": doc.doc_id, "carrier": doc.gold.carrier, "layout": doc.layout,
                         "scanned": doc.scanned, "claims": len(doc.gold.claims),
                         "pdf": f"pdfs/{doc.doc_id}.pdf", "gold": f"gold/{doc.doc_id}.json"})
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest
