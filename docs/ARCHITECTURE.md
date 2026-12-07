# Architecture: loss-run-agent

Author: Baohua (Bob) Cao

This document describes how the system is built: the agent graph, the modules behind it,
the data model, the human review loop, the read-only MCP surface, and the evaluation harness.
It is the companion to two other docs, which it does not repeat:

- `README.md` — what the project does, how to run it, and the measured results.
- `docs/DESIGN.md` — the ten design decisions and what was traded for each.
- `docs/DATA_CARD.md` — what is in the synthetic evaluation set.

## 1. System overview

A commercial insurance loss run is a carrier's report of an account's claims history, printed
in the carrier's own format, often faxed or scanned. This project turns those PDFs into
validated claims data (`LossRun`), sends anything doubtful to a person, and measures itself
against a labeled evaluation set. The headline metric is the **silent error rate**: documents
auto-accepted with no human look that still contain a wrong value. The target is zero.

The pipeline is one small state graph with eight nodes. Every node is a plain Python function
over a single `PipelineState` object, so the same graph runs on a built-in runner with no
dependencies or on LangGraph, with identical behavior (a test checks the two runners agree).

```
PDF --> read_document --> classify --> extract --> validate --(ok)--> ground --> route
                                          ^          |
                                          |          +--(rules failed, hybrid)--> escalate_to_llm --+
                                          |          +--(errors, retries left)--> repair -----------+
                                          +---------------------------------------------------------+
```

There are three extraction strategies (`config.toml`, `[extraction].strategy`): `rules`
(deterministic parsers only, free and offline), `llm` (the model for every document), and
`hybrid` (the default: rules first, the LLM only when rules fail validation or meet an unknown
layout). `--offline` forces `rules` whatever the strategy says. Running with strategy `llm`
and no LLM configured is refused at startup.

## 2. The agent graph

`src/lossrun/pipeline.py` holds the graph. `Agent` owns a `RulesExtractor`, an optional
`LLMExtractor`, a `Tracer`, and `Settings`. `Settings.load()` reads `config.toml` (strategy,
`max_repair_attempts` = 2, `ocr`, routing thresholds, LLM provider/model) and falls back to
defaults when the file is absent.

`PipelineState` carries: `doc_id`, `pdf_path`, `run_id`, `pages`, `is_loss_run`, `layout`,
`extraction`, `failures`, `repair_attempts`, `escalated`, `extractors_used`, `decision`. Its
`errors` property is the failures with severity `error`.

Nodes, in order:

| Node | What it does |
|---|---|
| `read_document` | `pdf_io.read_pdf`: text layer via pdfplumber; a page with fewer than 25 characters is rendered at 300 dpi, denoised, binarized, and OCR'd with Tesseract (`--psm 6`). Each page becomes a `PageText(page, text, ocr)` so later steps know what came from OCR. |
| `classify` | `classify.classify`: keyword-signal scoring per layout family (`table`, `block`, `wide`); the best layout wins at a 0.5 score, otherwise `unknown`. A document is a loss run if the layout score or the generic loss-run-word score clears 0.5. A non-loss-run document skips straight to `route` (human review). |
| `extract` | Rules for a known layout; the LLM for an unknown layout in `hybrid` mode, or for every document in `llm` mode. |
| `validate` | `validate.validate_extraction`: the 12 business rules (Section 4). |
| `escalate_to_llm` | Hybrid only, once: rules failed validation, so the LLM re-extracts from scratch. |
| `repair` | The LLM re-reads the document with the validator's findings, up to `max_repair_attempts` (2). See Section 4. |
| `ground` | `grounding.ground`: every field is searched for in the source text and given an evidence-based confidence. |
| `route` | `routing.route`: `auto_accept` or `human_review`, with reasons. |

Edges (`Agent.next_node`): after `validate`, no errors goes to `ground`. If the last extractor
was `rules` and the strategy is `hybrid` and an LLM is available and escalation has not happened
yet, the graph goes to `escalate_to_llm`. If the last extractor was `llm` and repair attempts
remain and at least one error is repairable, it goes to `repair`. Otherwise it goes to `ground`.
Two failures are never sent for repair (`pipeline._NOT_REPAIRABLE = {"period_total",
"closed_with_reserve"}`): a printed total that disagrees with its claims, and a closed claim
carrying a reserve, are the carrier's problem, not a misreading — asking the model again could
only tempt it to "fix" the carrier's numbers.

`graph_langgraph.py` wires the same `Agent` methods into a LangGraph `StateGraph`. It adds no
logic of its own, so the two runners cannot drift apart.

Every node runs inside a `Tracer` span (`tracing.py`): one JSONL line per step with run id,
document id, node, timestamp, milliseconds, and a small summary. `lossrun process` writes these
to `traces/process.jsonl` by default, so any decision can be replayed.

## 3. Data model

`src/lossrun/schemas.py` — Pydantic models, `extra="forbid"`, all money as `Decimal` rounded to
cents. This schema is the contract between extractors, the validator, grounding, review, and the
LLM tool call (the tool schema is derived from it).

- `LossRun`: `carrier`, `insured_name`, `line_of_business` (Commercial Auto, General Liability,
  Workers Compensation, Commercial Property), `valuation_date`, `policy_periods`, `claims`.
- `Claim`: `claim_number`, `policy_number`, `loss_date`, `report_date` (nullable), `status`
  (Open, Closed, Reopened), `description`, `paid_loss`, `paid_expense`, `reserve`, `recovery`
  (subrogation/salvage, stored positive), `total_incurred` (paid + expense + reserve − recovery,
  as printed).
- `PolicyPeriod`: `policy_number`, `effective_date`, `expiration_date`, `claim_count`,
  `total_incurred` — both totals are the values the document prints, even when they disagree
  with the claims.
- `FieldEvidence`: `path` (e.g. `claims[3].paid_loss`), `value`, `confidence` (0–1),
  `source_text` (up to 240 characters of the line it was found on), `page`.
- `Extraction`: `loss_run` (nullable — an extractor may return nothing), `extractor`,
  `evidence`, `notes`, `input_tokens`, `output_tokens`.
- `RuleFailure`: `rule`, `path`, `message`, `severity` (`error`, or `warning` for overlapping
  terms only).
- `RoutingDecision`: `route` (`auto_accept` | `human_review`), `reasons`.

## 4. Components

### Reading and classifying — `pdf_io.py`, `classify.py`, `text_utils.py`

`read_pdf` prefers the native text layer and falls back to OCR per page, so a scanned document
and a clean one flow through the same code. `text_utils.py` holds the shared parsing helpers:
money and date regular expressions, `parse_money` (tolerant of OCR damage — the last separator
before two trailing digits is the decimal point; `(500.00)` reads as 500.00), `parse_date` (six
formats), `match_lob`, and the normalization functions used for comparison (`norm_text` ignores
case/punctuation/whitespace; `norm_id` ignores spaces and dashes in identifiers). `classify`
scores keyword signals per layout and needs 0.5 to name a layout; anything else is `unknown`,
which is what sends a document to the LLM in hybrid mode.

### Extractors — `extractors/base.py`, `extractors/rules.py`, `extractors/llm.py`

Both extractors implement one interface (`Extractor.extract(pages, layout) -> Extraction`) and
an optional `repair()`; deterministic extractors cannot improve, so the base `repair()` returns
the previous extraction unchanged.

`RulesExtractor` is regex parsers written for the three known layouts (`PARSERS = {"table",
"block", "wide"}`), sharing a `_Builder` that collects periods and claims and drops anything
that fails schema validation, recording a note instead of crashing. It is exact on clean text and
free, and it breaks on anything it has not seen — that gap is what the LLM, the validator, and
the review queue are there to close. Two safety details:

- The table parser reads amounts **by position**, so it is only safe on the exact header it was
  written for. It checks the header it finds against the expected one and records a `layout
  drift` note when they differ, instead of silently reading the wrong columns.
- The block parser refuses to overwrite a claim when a second loss date appears before a new
  claim header (an unreadable header, e.g. OCR turning "Claim Number" into "Ctaim Number");
  the following claim is skipped and noted. Every value must land on the right row, not just
  somewhere on the page.

`LLMExtractor` (`can_repair = True`) forces a single tool call, `record_loss_run`, whose input
schema is the Pydantic `LossRun` model with `$defs` inlined (`_inline_refs`), because not every
tool-calling API resolves references. The system prompt tells the model to read amounts by column
header or label, never by position; to copy claim/policy numbers exactly; to create a period for
every term the document lists (including terms with no losses); and to list every value it is
unsure about in `uncertain_fields`, which later become evidence at confidence 0.5. Output that
fails schema validation gets exactly one retry, with the validation error and the previous answer
shown to the model. Repair gives the model the validator's findings plus the document and the
previous extraction, and tells it to fix misreadings only — never to change a printed value just
to make the arithmetic agree.

### LLM clients — `llm_clients.py`

One small protocol, `LLMClient.call_tool(system, user, tool_name, tool_description, schema,
max_tokens) -> ToolCallResult`, with three implementations:

- `AnthropicClient`: the Anthropic HTTP API called directly with `urllib` (no SDK dependency),
  up to 4 retries on 408/429/500/502/503/529 with capped exponential backoff. Model from
  `LLM_MODEL` (default `claude-sonnet-5-5`), key from `ANTHROPIC_API_KEY`. Note: the 5-5 model
  generation rejects `temperature` and forced `tool_choice`, so the client sends neither —
  `tool_choice` is `auto`, which still returns a tool-use block for this single-tool prompt.
- `BedrockClient`: AWS Bedrock Converse API via boto3 — how many insurers reach Claude inside
  their own AWS accounts. Model from `BEDROCK_MODEL_ID`, region from `AWS_REGION`.
- `FakeClient`: returns scripted tool inputs in order and records every prompt; the test double
  that lets the agent loop run with no API key.

`make_client` picks the provider from `LLM_PROVIDER` (default `anthropic`) or `config.toml`.
Token counts from every call are carried on the `Extraction` and recorded in the review store,
so evaluation reports spend per strategy.

### Validation — `validate.py`

Twelve business rules, the checks an experienced underwriting assistant does by eye. A failure
does not always mean the extraction is wrong (carriers misprint totals too); it means a person
should look before the numbers are used for pricing.

| Rule | Check |
|---|---|
| `non_negative` | No money field is negative. |
| `claim_arithmetic` | paid + expense + reserve − recovery = total incurred, within $0.01. |
| `closed_with_reserve` | A closed claim carries no reserve. |
| `loss_after_valuation` | Loss date is not after the valuation date. |
| `reported_before_loss` | Report date is not before the loss date. |
| `unknown_policy` | The claim's policy appears in the document. |
| `loss_outside_term` | The loss falls inside its policy term. |
| `duplicate_claim` | No claim number appears twice. |
| `period_claim_count` | Extracted claims match the printed count for the period. |
| `period_total` | Extracted claims sum to the printed period total. |
| `term_dates` | Expiration is after the effective date. |
| `overlapping_terms` | Policy terms do not overlap (warning, not error). |

`validate_extraction` adds the extractor's own notes as failures and reports `no_extraction`
when the extractor returned nothing. Only `error`-severity failures block auto-acceptance; the
single `warning` rule does not.

### Grounding — `grounding.py`

Model-reported confidence is poorly calibrated, so confidence here is earned by finding each
value in the source text. A claim's values are searched for near that claim's own number (a
window of up to 5 lines from the claim-number anchor to the next claim's anchor); a policy
term's values inside that term's own section (up to 400 lines). Money and dates are searched
under all their printed variants; descriptions tolerate wrapping across two lines.

| Evidence | Confidence |
|---|---|
| Found on its own row/section, native text layer | 0.97 |
| Found on its own row/section, OCR'd page | 0.85 |
| Found elsewhere in the document (off-anchor) | × 0.9 |
| Not found anywhere | 0.30 |
| Extractor listed it as uncertain | capped at 0.5 |

Fields printed differently from how they are stored (`line_of_business`, `status`, `carrier`)
skip the literal search and take 0.97 unless the extractor was unsure. A zero period total
counts as found when the section says "No losses reported". Every evidence item keeps the
source line (truncated to 240 characters) and page number, so a reviewer can check a value in
seconds. This is also what makes the OCR failure in `DESIGN.md` decision 2 safe: values on the
wrong row are marked down even though they are "on the page".

### Routing — `routing.py`

`RoutingPolicy` (defaults: confidence threshold 0.80, large-loss threshold $100,000, at most 8
reasons listed). A document is auto-accepted only when no error-severity rule failed, every
grounded field is at or above 0.80, and no claim reaches the large-loss threshold. Anything
else goes to `human_review` with the reasons attached. Large losses always get a person, however
clean the extraction — they drive the price.

## 5. Human review and audit — `review/store.py`, `review/server.py`, `cli.py`

`ReviewStore` is SQLite (`review.db` by default) with two tables:

- `documents`: one row per processed document — doc id, PDF path, run id, layout, extractors
  used, route, status (`accepted` | `pending_review` | `approved` | `corrected` | `rejected`),
  routing reasons, rule failures, the extraction as produced, the final `LossRun` (set on
  auto-accept, or after review), token counts, and reviewer/timestamps.
- `audit_log`: append-only — timestamp, actor, action (`processed` | `approve` | `correct` |
  `reject`), document, field path, old and new value, comment.

Reviewers approve, correct one field at a time (path syntax `claims[3].paid_loss`; the corrected
document is re-validated against the Pydantic schema before it is saved), or reject (a comment
is required). Approving a document with no extraction is refused. Approved and corrected
documents export as new gold labels (`review export-gold`), so reviewer work grows the
evaluation set — the queue is both a safety mechanism and a data flywheel.

The web UI (`review/server.py`, stdlib `ThreadingHTTPServer` + Jinja2, `http://127.0.0.1:8765`)
shows the original PDF pages next to every extracted field with its confidence and source line,
the reasons the document was flagged, and live re-validation of the current values. It is a
local demo with no authentication: it binds to localhost only. The same actions are available
from the terminal (`lossrun review list|show|approve|correct|reject|export-gold`).

## 6. MCP server — `mcp_server.py`

`lossrun mcp` serves four tools over stdio (for Claude Desktop or Claude Code), all annotated
read-only. An assistant can explore the data but can never approve, correct, or reject anything:

| Tool | What it returns |
|---|---|
| `list_documents` | Processed loss runs, optionally filtered by status, with the first three routing reasons. |
| `get_loss_run` | The current extraction for a document, with its review status and a `trusted` flag. |
| `loss_summary` | Underwriting summary by policy term (see `summary.py`). Only for trusted documents — auto-accepted, approved, or corrected. Anything else returns "not reviewed yet". |
| `search_claims` | Claims across trusted documents, filtered by minimum incurred, status, and line of business; top 100 by incurred, largest first. |

`summary.summarize` reports, per term and overall: claim counts, open claims, paid, reserves,
incurred, average severity, and large losses.

## 7. Evaluation — `evaluate.py`, `reports/`, `data/eval/`

`run_eval` runs an agent over the labeled set (`data/eval/manifest.json`, 80 PDFs + gold JSON;
see `docs/DATA_CARD.md`) and scores each document against gold with `score_doc`:

- Field accuracy: amounts within $0.01, identifiers ignoring spaces and dashes, names ignoring
  case and punctuation. Fields are split into critical and non-critical (`carrier`,
  `description` — wording differences there do not change underwriting numbers).
- Claim recall and precision, documents fully correct, straight-through rate, **silent error
  rate** (auto-accepted documents with any wrong critical field), catch rate (wrong documents
  that were sent to a person), avoidable reviews (sent to a person although the extraction was
  right, the totals were consistent, and no claim was large), token totals, and average seconds
  per document. `aggregate` rolls these up overall and `by_group` per layout (and scanned vs
  native).

`lossrun eval` writes `reports/eval_<strategy>.json` and a Markdown table. CI runs the offline
evaluation on every push and fails the build if any silent error appears. The committed
rules-only baseline (`reports/eval_rules.md`, 80 documents): field accuracy 73.3%, claim recall
74.5%, 63.8% fully correct, 40.0% straight-through, **0.0% silent errors**, 100% caught, 0.0%
avoidable reviews, 0.26 s per document, 0 tokens. The unseen carrier (`ledger`, no rules
written for it) scores 0% field accuracy and 0% straight-through — every one of its documents
went to a person, which is the safe failure. The 2026 format change (`table_v2`, paid columns
swapped) is caught by the header check, not the arithmetic: the amounts still add up.

The LLM strategies were measured on the same 80 documents (Dec 6, 2026; `reports/eval_hybrid.md`,
`reports/eval_llm.md`; model `claude-sonnet-5-5`). Hybrid (rules first, Claude when they fail):
field accuracy 100.0%, claim recall 100.0%, 100.0% fully correct, 67.5% straight-through,
**0.0% silent errors**, 100% caught, 1.2% avoidable reviews, 6.46 s per document, 121,998 tokens
in / 84,211 out. Claude for every document: 100.0% / 100.0% / 100.0% fully correct, 66.2%
straight-through, **0.0% silent errors**, 100% caught, 2.5% avoidable reviews, 12.04 s per
document, 251,852 tokens in / 164,542 out. The `ledger` layout the rules could not parse at all
goes to 100% field accuracy under both LLM strategies. Hybrid is the default: the same accuracy
at roughly half the tokens and latency.

Tests (38, `pytest -q`, no API key needed): `tests/test_core.py` covers parsing, money/date
formats, generator determinism, the validator, the classifier, rules exactness and drift, the
never-overwrite guard, grounding confidence, routing, and the OCR path. `tests/test_agent.py`
runs the agent loop with a scripted LLM (`FakeClient`): hybrid escalation, the repair loop and
its budget, the printed-total repair guardrail, schema retry, uncertain fields lowering
confidence, both LLM clients, and the trace. `tests/test_review_eval_mcp.py` covers the queue
and audit log, schema-checked corrections, gold export, the web UI round trip, the MCP
read-only/trust rules, scoring, end-to-end evaluation, and the LangGraph parity check.
Fixtures (`tests/conftest.py`) build one clean document per layout plus a scanned document,
and a `payload()` helper for what a well-behaved LLM tool call returns.

## 8. Synthetic data — `synth/`

The evaluation set is generated, not collected: all carriers, insureds, people, and numbers are
fictional. `generator.py` defines four carriers — Blue Heron Casualty (`table`), Granite Ridge
Mutual (`block`), Lakeshore Specialty (`wide`), and Copperline Indemnity (`ledger`, deliberately
with no rules written for it, to test generalization). 40% of Blue Heron's documents use its
2026 format with the paid columns swapped. Claim severity is log-normal; about 3% of claims
are large losses of $100,000 or more; about 5% of policy terms print a total that does not match
their claims (gold keeps the printed value, so the right behavior is review, not correction).
`render.py` (reportlab) prints each gold `LossRun` as a PDF in the carrier's layout, optionally
as a noisy scan (200 dpi, slight rotation, blur, speckle). `build.py` writes the PDFs, gold
JSON, and `manifest.json`. `lossrun generate --out data/eval --n 80 --seed 7` reproduces the
committed set deterministically.

## 9. Configuration and extension points

Configuration lives in `config.toml` (`[extraction]` strategy / `max_repair_attempts` / `ocr`;
`[routing]` confidence and large-loss thresholds; `[llm]` provider / model) plus environment
variables (`ANTHROPIC_API_KEY`, `LLM_MODEL`, `LLM_PROVIDER`, `BEDROCK_MODEL_ID`, `AWS_REGION`).
Every value in `config.toml` changes what reaches a person, so it is the first place to look
when tuning the straight-through rate. Dependencies are in `pyproject.toml` (Python ≥ 3.11;
`pydantic`, `pdfplumber`, `pypdfium2`, `pytesseract`, `Pillow`, `reportlab`, `click`, `Jinja2`,
`mcp`; optional `langgraph`, `boto3`; dev `pytest`, `ruff`). The entry point is the `lossrun`
console script.

To extend the system:

- **A new carrier layout**: add its keyword signals to `classify._SIGNALS` and a parser to
  `rules.PARSERS`. The LLM path needs nothing — it reads any layout.
- **A new LLM provider**: implement the `LLMClient` protocol (`call_tool`) and add it to
  `make_client`. Forced tool calling is the interface; the model is never asked for free text.
- **A new validation rule**: add it to `validate.validate()` with a rule name. If the rule must
  never trigger repair (the carrier's numbers, not a misreading), add it to
  `pipeline._NOT_REPAIRABLE`.
- **A new runner**: wrap the `Agent` node methods the way `graph_langgraph.py` does; the graph
  logic lives in `Agent.next_node`, not in the runner.
- **A new document type** (the README names ACORD-style applications and FNOL intake): a new
  Pydantic schema plus extractor prompts, reusing the validate → ground → review loop.

## 10. Repository map

```
src/lossrun/
  cli.py               click commands: generate, process, eval, review, summary, mcp
  pipeline.py          Agent: the 8-node graph, PipelineState, Settings, edge logic
  graph_langgraph.py   the same graph on LangGraph
  pdf_io.py            PDF text layer + OCR fallback (pdfplumber, pypdfium2, Tesseract)
  classify.py          keyword-signal layout classification
  text_utils.py        money/date parsing, normalization, search variants
  schemas.py           Pydantic data model (LossRun, Claim, Evidence, Extraction, ...)
  validate.py          12 business rules
  grounding.py         anchored evidence search + confidence
  routing.py           RoutingPolicy; auto-accept vs human review
  llm_clients.py       Anthropic HTTP, Bedrock Converse, FakeClient test double
  extractors/
    base.py            Extractor interface (extract + optional repair)
    rules.py           deterministic regex parsers for table/block/wide
    llm.py             forced tool call, one schema retry, repair with findings
  review/
    store.py           SQLite queue + append-only audit log + gold export
    server.py          reviewer web UI (stdlib HTTP + Jinja2, localhost only)
  mcp_server.py        four read-only MCP tools over stdio
  evaluate.py          scoring, aggregation, Markdown reports
  summary.py           underwriting summary by policy term
  tracing.py           append-only JSONL trace, one line per node
  synth/
    generator.py       fictional carriers, layouts, severities, injected errors
    render.py          gold LossRun -> PDF (reportlab), optional noisy scan
    build.py           writes PDFs + gold JSON + manifest.json
data/eval/             80 PDFs, gold JSON, manifest.json (see docs/DATA_CARD.md)
docs/
  ARCHITECTURE.md      this file
  DESIGN.md            the ten design decisions and their trade-offs
  DATA_CARD.md         contents of the synthetic evaluation set
reports/               eval_<strategy>.json/.md (generated; eval_rules.md is committed)
tests/                 38 tests (test_core, test_agent, test_review_eval_mcp, conftest)
config.toml            strategy, repair budget, OCR, routing thresholds, LLM provider/model
pyproject.toml         dependencies, console script, pytest/ruff settings
Makefile               install, data, test, lint, eval, eval-hybrid, eval-llm, review, demo
```

## 11. Invariants worth knowing

- **No silent errors is the design target, not a metric to trade.** Rules-only already achieves
  0% silent errors at 40% straight-through; the LLM's job is to raise straight-through without
  letting errors through, and CI enforces it.
- **Repair fixes misreadings, never the carrier's numbers.** `period_total` and
  `closed_with_reserve` failures are never sent for repair.
- **Confidence is earned by grounding, never self-reported.** An uncertain field is capped at
  0.5 and any field below 0.80 goes to a person.
- **A person always sees large losses**, however clean the extraction.
- **Assistants can read, never approve.** The MCP server is read-only, and summaries cover only
  trusted documents.
- **Review work is not lost.** Every action is audit-logged, corrections are schema-checked,
  and approved/corrected documents become new gold labels for the next evaluation run.
