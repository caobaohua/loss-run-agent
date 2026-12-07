"""Parsing, synthetic data, validation, grounding and routing."""

import random
from datetime import date
from decimal import Decimal

from lossrun.classify import classify
from lossrun.extractors.rules import RulesExtractor
from lossrun.grounding import CONF_NOT_FOUND, ground
from lossrun.pdf_io import read_pdf
from lossrun.routing import RoutingPolicy, route
from lossrun.schemas import Extraction
from lossrun.synth.generator import generate_dataset, generate_doc
from lossrun.text_utils import norm_id, parse_date, parse_money
from lossrun.validate import validate


def test_parse_money_formats():
    assert parse_money("$1,234.56") == Decimal("1234.56")
    assert parse_money("(2,500.00)") == Decimal("2500.00")
    assert parse_money("0,00") == Decimal("0.00")  # OCR misread of 0.00
    assert parse_money("12.345,67") == Decimal("12345.67")
    assert parse_money("abc") is None


def test_parse_date_formats():
    for s in ("03/14/2024", "2024-03-14", "14-Mar-2024", "Mar 14, 2024", "March 14, 2024", "14 Mar 2024"):
        assert parse_date(s) == date(2024, 3, 14), s


def test_norm_id_ignores_separators():
    assert norm_id("GL 1234567 01") == norm_id("GL-1234567-01")


def test_generator_is_deterministic_and_consistent():
    a = generate_dataset(n=6, seed=3)
    b = generate_dataset(n=6, seed=3)
    assert [d.gold for d in a] == [d.gold for d in b]
    for d in a:
        # gold claims always add up; only printed period totals are ever wrong on purpose
        assert not [f for f in validate(d.gold) if f.rule == "claim_arithmetic"]


def test_printed_total_errors_are_injected():
    rng = random.Random(1)
    docs = [generate_doc(rng, f"X{i}", printed_total_error_rate=1.0) for i in range(5)]
    assert any(f.rule == "period_total" for d in docs for f in validate(d.gold))


def test_validator_catches_common_misreads(docs):
    _, gold = docs["block"]
    c = gold.claims[0]
    bad = gold.model_copy(update={"claims": [c.model_copy(update={"paid_loss": c.paid_loss + 100})] + gold.claims[1:]})
    assert "claim_arithmetic" in {f.rule for f in validate(bad)}
    dropped = gold.model_copy(update={"claims": gold.claims[1:]})
    assert "period_claim_count" in {f.rule for f in validate(dropped)}
    moved = gold.model_copy(update={"claims": [c.model_copy(update={"loss_date": date(1999, 1, 1)})] +
                                    gold.claims[1:]})
    assert "loss_outside_term" in {f.rule for f in validate(moved)}


def test_classifier(docs):
    for layout, (path, _) in docs.items():
        c = classify("\n".join(p.text for p in read_pdf(path)))
        assert c.is_loss_run
        expected = {"table_v2": "table", "ledger": "unknown"}.get(layout, layout)
        assert c.layout == expected, layout


def test_rules_exact_on_known_layouts(docs):
    for layout in ("table", "block", "wide"):
        path, gold = docs[layout]
        ex = RulesExtractor().extract(read_pdf(path), layout)
        assert ex.notes == [], layout
        assert ex.loss_run.model_dump(exclude={"carrier"}) == gold.model_dump(exclude={"carrier"}), layout


def test_rules_flag_format_drift_instead_of_failing_silently(docs):
    path, _ = docs["table_v2"]
    ex = RulesExtractor().extract(read_pdf(path), "table")
    assert any("layout drift" in n for n in ex.notes)


def test_rules_decline_unknown_layout(docs):
    path, _ = docs["ledger"]
    ex = RulesExtractor().extract(read_pdf(path), "unknown")
    assert ex.loss_run is None


def test_grounding_confidence(docs):
    path, gold = docs["table"]
    pages = read_pdf(path)
    ex = ground(Extraction(loss_run=gold, extractor="test"), pages)
    assert min(e.confidence for e in ex.evidence) > 0.8  # everything is findable, wrapped text included
    c = gold.claims[0]
    invented = gold.model_copy(update={"claims": [c.model_copy(update={"paid_loss": Decimal("98765.43")})] +
                                       gold.claims[1:]})
    ex2 = ground(Extraction(loss_run=invented, extractor="test"), pages)
    assert ex2.confidence("claims[0].paid_loss") == CONF_NOT_FOUND


def test_routing_large_loss_and_clean(docs):
    _, gold = docs["wide"]
    clean = Extraction(loss_run=gold, extractor="test")
    huge = gold.model_copy(update={"claims": [gold.claims[0].model_copy(
        update={"paid_loss": Decimal("500000"), "total_incurred": gold.claims[0].total_incurred + 500000
                - gold.claims[0].paid_loss})] + gold.claims[1:]})
    policy = RoutingPolicy(large_loss_threshold=Decimal("400000"))
    small_enough = all(c.total_incurred < 400000 for c in gold.claims)
    if small_enough:
        assert route(clean, [], policy).route == "auto_accept"
    assert route(Extraction(loss_run=huge, extractor="t"), [], policy).route == "human_review"


def test_ocr_path(scanned_doc):
    path, gold = scanned_doc
    pages = read_pdf(path)
    assert all(p.ocr for p in pages)
    ex = RulesExtractor().extract(pages, "block")
    assert ex.loss_run is not None
    found = {c.claim_number for c in ex.loss_run.claims}
    assert len(found & {c.claim_number for c in gold.claims}) >= 0.8 * len(gold.claims)


def test_block_parser_never_overwrites_a_claim_after_an_unreadable_header(docs):
    """OCR once turned 'Claim Number' into 'Ctaim Number'; the next claim's values must not land on the previous."""
    from lossrun.pdf_io import PageText

    path, gold = docs["block"]
    text = "\n".join(p.text for p in read_pdf(path))
    second = gold.claims[1].claim_number
    broken = text.replace(f"Claim Number: {second}", f"Ctaim Number: {second}")
    ex = RulesExtractor().extract([PageText(1, broken, ocr=True)], "block")
    assert any("unreadable claim header" in n for n in ex.notes)
    first = next(c for c in ex.loss_run.claims if c.claim_number == gold.claims[0].claim_number)
    assert first == gold.claims[0]
