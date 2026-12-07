"""Review queue, audit log, web UI, MCP server, evaluator and the optional LangGraph runner."""

import asyncio
import json
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from conftest import payload
from pydantic import ValidationError

from lossrun.evaluate import aggregate, run_eval, score_doc
from lossrun.extractors.llm import LLMExtractor
from lossrun.llm_clients import FakeClient
from lossrun.pipeline import Agent, Settings
from lossrun.review.server import make_handler
from lossrun.review.store import ReviewStore


@pytest.fixture
def store_with_docs(docs, tmp_path):
    store = ReviewStore(tmp_path / "r.db")
    agent = Agent(Settings(strategy="rules"))
    states = {k: agent.run(docs[k][0]) for k in ("block", "ledger")}
    for st in states.values():
        store.add(st)
    return store, states


def test_queue_and_audit(store_with_docs):
    store, states = store_with_docs
    pending = {r["doc_id"] for r in store.queue()}
    assert states["ledger"].doc_id in pending  # rules cannot read it, so a person must
    assert len(store.audit()) == 2


def test_correct_approve_export(store_with_docs, docs, tmp_path):
    store, states = store_with_docs
    doc_id = states["block"].doc_id
    old = store.current_loss_run(doc_id).claims[0].reserve
    store.correct(doc_id, "claims[0].reserve", "123.45", reviewer="ana", comment="per adjuster note")
    assert str(store.current_loss_run(doc_id).claims[0].reserve) == "123.45"
    log = store.audit(doc_id)[-1]
    assert (log["actor"], log["action"], log["old_value"], log["new_value"]) == ("ana", "correct", str(old), "123.45")
    store.approve(doc_id, reviewer="ana")
    assert store.export_gold(tmp_path / "gold") == 1


def test_corrections_are_schema_checked(store_with_docs):
    store, states = store_with_docs
    doc_id = states["block"].doc_id
    with pytest.raises(ValidationError):
        store.correct(doc_id, "claims[0].loss_date", "not a date", reviewer="ana")
    with pytest.raises(ValueError):
        store.correct(doc_id, "claims[999].reserve", "1", reviewer="ana")


def test_approve_without_extraction_is_refused(store_with_docs):
    store, states = store_with_docs
    with pytest.raises(ValueError):
        store.approve(states["ledger"].doc_id, reviewer="ana")
    store.reject(states["ledger"].doc_id, reviewer="ana", comment="send to LLM extractor")
    assert store.get(states["ledger"].doc_id)["status"] == "rejected"


def test_web_ui_round_trip(store_with_docs):
    store, states = store_with_docs
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        doc_id = states["block"].doc_id
        page = urllib.request.urlopen(f"{base}/doc/{doc_id}").read().decode()
        assert 'name="f:claims[0].paid_loss"' in page
        form = {"reviewer": "ana", "action": "approve"}
        urllib.request.urlopen(urllib.request.Request(f"{base}/doc/{doc_id}/submit",
                                                      urllib.parse.urlencode(form).encode(), method="POST"))
        assert store.get(doc_id)["status"] == "approved"
        assert b"%PDF" in urllib.request.urlopen(f"{base}/pdf/{doc_id}").read()[:10]
    finally:
        server.shutdown()


def test_mcp_tools_are_read_only_and_respect_review(store_with_docs):
    from lossrun.mcp_server import build_server

    store, states = store_with_docs
    srv = build_server(store)

    async def go():
        tools = await srv.list_tools()
        assert {t.name for t in tools} == {"list_documents", "get_loss_run", "loss_summary", "search_claims"}
        res = await srv.call_tool("loss_summary", {"doc_id": states["ledger"].doc_id})
        return json.dumps(res, default=str)

    assert "not reviewed yet" in asyncio.run(go())


def test_scoring_perfect_and_imperfect(docs):
    path, gold = docs["ledger"]
    meta = {"layout": "ledger", "scanned": False}
    good = Agent(Settings(), llm=LLMExtractor(FakeClient([payload(gold)]))).run(path)
    s = score_doc(gold, good, meta, 0.1)
    assert s.critical_ok and s.fields_correct == s.fields_total
    bad = payload(gold)
    bad["loss_run"]["claims"][0]["reserve"] = 7.0
    c0 = gold.claims[0]
    bad["loss_run"]["claims"][0]["total_incurred"] = float(c0.total_incurred - c0.reserve) + 7.0
    st = Agent(Settings(max_repair_attempts=0), llm=LLMExtractor(FakeClient([bad]))).run(path)
    s2 = score_doc(gold, st, meta, 0.1)
    assert not s2.critical_ok
    agg = aggregate([s, s2])
    assert agg["documents"] == 2 and agg["docs_fully_correct_pct"] == 50.0


def test_run_eval_end_to_end(tmp_path):
    from lossrun.synth.build import build

    build(tmp_path / "set", n=6, seed=2)
    report = run_eval(Agent(Settings(strategy="rules", ocr=False)), tmp_path / "set")
    assert report["overall"]["documents"] == 6
    assert report["overall"]["silent_error_pct"] == 0.0


def test_langgraph_runner_matches_builtin(docs):
    pytest.importorskip("langgraph")
    from lossrun.graph_langgraph import run_with_langgraph

    path, gold = docs["table_v2"]
    a = Agent(Settings(), llm=LLMExtractor(FakeClient([payload(gold)])))
    b = Agent(Settings(), llm=LLMExtractor(FakeClient([payload(gold)])))
    s1, s2 = a.run(path), run_with_langgraph(b, path)
    assert s1.extractors_used == s2.extractors_used and s1.decision == s2.decision
    assert s1.extraction.loss_run == s2.extraction.loss_run
