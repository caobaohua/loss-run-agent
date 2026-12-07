import random
import shutil

import pytest

from lossrun.synth.generator import generate_doc
from lossrun.synth.render import render

LAYOUTS = {
    "table": "Blue Heron Casualty Company",
    "table_v2": "Blue Heron Casualty Company",
    "block": "Granite Ridge Mutual Insurance",
    "wide": "Lakeshore Specialty Insurance Co.",
    "ledger": "Copperline Indemnity Corp.",
}


@pytest.fixture(scope="session")
def docs(tmp_path_factory):
    """One clean document per layout: {layout: (pdf_path, gold LossRun)}."""
    out = tmp_path_factory.mktemp("docs")
    rng = random.Random(11)
    made = {}
    for layout, carrier in LAYOUTS.items():
        doc = generate_doc(rng, f"T-{layout}", carrier=carrier, printed_total_error_rate=0.0)
        path = out / f"T-{layout}.pdf"
        render(doc.gold, layout, path)
        made[layout] = (path, doc.gold)
    return made


@pytest.fixture(scope="session")
def scanned_doc(tmp_path_factory):
    if shutil.which("tesseract") is None:
        pytest.skip("tesseract is not installed")
    out = tmp_path_factory.mktemp("scan")
    doc = generate_doc(random.Random(5), "T-scan", carrier="Granite Ridge Mutual Insurance",
                       printed_total_error_rate=0.0)
    path = out / "T-scan.pdf"
    render(doc.gold, "block", path, scanned=True, seed=1)
    return path, doc.gold


def payload(gold, uncertain=None):
    """What a well-behaved LLM tool call would return for this gold document."""
    import json

    return {"loss_run": json.loads(gold.model_dump_json()), "uncertain_fields": uncertain or [], "notes": []}
