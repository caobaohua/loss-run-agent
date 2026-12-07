"""The agent loop with a scripted LLM: escalation, repair, schema retry and its guardrails."""

import json
from decimal import Decimal

import pytest
from conftest import payload

from lossrun.extractors.llm import REPAIR_PROMPT, TOOL_SCHEMA, LLMExtractor
from lossrun.llm_clients import AnthropicClient, BedrockClient, FakeClient, LLMError
from lossrun.pipeline import Agent, Settings


def _agent(responses, strategy="hybrid", **kw):
    client = FakeClient(responses)
    return Agent(Settings(strategy=strategy, **kw), llm=LLMExtractor(client)), client


def test_hybrid_escalates_unknown_layout_to_llm(docs):
    path, gold = docs["ledger"]
    agent, client = _agent([payload(gold)])
    st = agent.run(path)
    assert st.extractors_used == ["llm"]  # unknown layout goes straight to the LLM
    assert st.extraction.loss_run == gold
    assert len(client.calls) == 1


def test_hybrid_escalates_when_rules_detect_drift(docs):
    path, gold = docs["table_v2"]
    agent, _ = _agent([payload(gold)])
    st = agent.run(path)
    assert st.extractors_used == ["rules", "llm"]
    assert st.escalated and st.extraction.loss_run == gold


def test_hybrid_skips_llm_when_rules_pass(docs):
    path, _ = docs["block"]
    agent, client = _agent([])
    st = agent.run(path)
    assert st.extractors_used == ["rules"] and client.calls == []


def test_repair_loop_fixes_a_misread(docs):
    path, gold = docs["ledger"]
    wrong = payload(gold)
    wrong["loss_run"]["claims"][0]["paid_loss"] = float(gold.claims[0].paid_loss) + 1000  # arithmetic breaks
    agent, client = _agent([wrong, payload(gold)])
    st = agent.run(path)
    assert st.repair_attempts == 1
    assert st.extraction.loss_run == gold
    assert REPAIR_PROMPT.splitlines()[0] in client.calls[1]["user"]
    assert "claim_arithmetic" in client.calls[1]["user"]


def test_repair_budget_is_enforced(docs):
    path, gold = docs["ledger"]
    wrong = payload(gold)
    wrong["loss_run"]["claims"][0]["paid_loss"] = float(gold.claims[0].paid_loss) + 1000
    agent, client = _agent([wrong, wrong, wrong], max_repair_attempts=2)
    st = agent.run(path)
    assert st.repair_attempts == 2 and len(client.calls) == 3
    assert st.decision.route == "human_review"


def test_printed_total_mismatch_is_not_sent_for_repair(docs):
    """If the carrier printed a wrong total, the model must not be asked to make the numbers agree."""
    path, gold = docs["ledger"]
    p = payload(gold)
    p["loss_run"]["policy_periods"][0]["total_incurred"] = float(gold.policy_periods[0].total_incurred) + 999
    agent, client = _agent([p])
    st = agent.run(path)
    assert st.repair_attempts == 0 and len(client.calls) == 1
    assert st.decision.route == "human_review"
    assert any("period_total" in r for r in st.decision.reasons)


def test_schema_retry(docs):
    path, gold = docs["ledger"]
    broken = payload(gold)
    del broken["loss_run"]["valuation_date"]
    agent, client = _agent([broken, payload(gold)])
    st = agent.run(path)
    assert st.extraction.loss_run == gold
    assert "did not match the schema" in client.calls[1]["user"]


def test_uncertain_fields_lower_confidence(docs):
    path, gold = docs["ledger"]
    agent, _ = _agent([payload(gold, uncertain=["claims[0].reserve"])])
    st = agent.run(path)
    assert st.extraction.confidence("claims[0].reserve") <= 0.5
    assert st.decision.route == "human_review"


def test_tool_schema_is_self_contained():
    text = json.dumps(TOOL_SCHEMA)
    assert "$ref" not in text and "$defs" not in text
    assert TOOL_SCHEMA["properties"]["loss_run"]["properties"]["claims"]["items"]["properties"]["paid_loss"][
        "type"] == "number"


def test_anthropic_client_request_and_parse():
    seen = {}

    def transport(url, headers, body, timeout):
        seen.update(url=url, headers=headers, body=body)
        return {"model": "m", "content": [{"type": "text", "text": "ok"},
                                          {"type": "tool_use", "name": "t", "input": {"a": 1}}],
                "usage": {"input_tokens": 10, "output_tokens": 5}}

    c = AnthropicClient(model="m", api_key="k", transport=transport)
    r = c.call_tool("sys", "user", "t", "desc", {"type": "object"})
    assert r.tool_input == {"a": 1} and r.input_tokens == 10
    assert seen["body"]["tool_choice"] == {"type": "tool", "name": "t"}
    assert seen["body"]["temperature"] == 0 and seen["headers"]["x-api-key"] == "k"


def test_anthropic_client_requires_tool_call():
    c = AnthropicClient(model="m", api_key="k", transport=lambda *a: {"content": [], "stop_reason": "end_turn"})
    with pytest.raises(LLMError):
        c.call_tool("s", "u", "t", "d", {})


def test_bedrock_client_uses_converse_with_forced_tool():
    class FakeBoto:
        def converse(self, **kw):
            self.kw = kw
            return {"output": {"message": {"content": [{"toolUse": {"name": "t", "input": {"b": 2}}}]}},
                    "usage": {"inputTokens": 7, "outputTokens": 3}}

    boto = FakeBoto()
    r = BedrockClient(model="my-profile", client=boto).call_tool("s", "u", "t", "d", {"type": "object"})
    assert r.tool_input == {"b": 2} and r.output_tokens == 3
    assert boto.kw["toolConfig"]["toolChoice"] == {"tool": {"name": "t"}}


def test_llm_strategy_requires_llm():
    with pytest.raises(ValueError):
        Agent(Settings(strategy="llm"))


def test_trace_records_every_step(docs, tmp_path):
    from lossrun.tracing import Tracer

    path, gold = docs["ledger"]
    agent = Agent(Settings(), llm=LLMExtractor(FakeClient([payload(gold)])), tracer=Tracer(tmp_path / "t.jsonl"))
    agent.run(path)
    nodes = [json.loads(line)["node"] for line in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert nodes == ["read_document", "classify", "extract", "validate", "ground", "route"]


def test_large_loss_always_reviewed(docs):
    path, gold = docs["ledger"]
    agent, _ = _agent([payload(gold)])
    agent.s.policy = type(agent.s.policy)(large_loss_threshold=Decimal("1"))
    st = agent.run(path)
    assert st.decision.route == "human_review" and any("large loss" in r for r in st.decision.reasons)
