# Loss Run Agent

**An AI agent that turns commercial insurance loss runs (PDFs, including scans) into validated claims data, sends anything doubtful to a person, and measures itself against a labeled evaluation set.**

[![ci](https://github.com/caobaohua/loss-run-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/caobaohua/loss-run-agent/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

Underwriters price a renewal from the account's **loss run**: the claims history each carrier prints in its own format, often faxed or scanned. Someone re-keys those claims by hand. A misread reserve or incurred amount flows straight into the price.

This project automates that intake the way a regulated business needs it:

* **Never auto-accept a wrong number.** The headline metric is the *silent error rate*: documents accepted with no human look that still contain a wrong value. The target is zero.
* **Earned confidence, not self-reported confidence.** Every value is checked against the document text, on the row or section it belongs to.
* **Insurance business rules** (amounts add up, totals match, losses fall inside the policy term, closed claims carry no reserve) decide what is trustworthy.
* **People stay in the loop.** A review queue shows the original page next to every field, with the reason it was flagged. Every action is audit-logged, and reviewer corrections become new gold labels.
* **Cost-aware.** Deterministic parsers handle known layouts for free; the LLM is used only when they fail.

![Review UI: the original page next to each extracted field, its confidence and source line](docs/review_ui.png)

## How it works

```mermaid
flowchart LR
    A[PDF] --> B[read_document<br/>text layer or OCR]
    B --> C[classify<br/>carrier layout]
    C -->|known layout| D[extract: rules]
    C -->|unknown layout| E[extract: LLM]
    D --> F{validate<br/>business rules}
    E --> F
    F -->|rules failed, hybrid| E2[escalate to LLM]
    E2 --> F
    F -->|misread, retries left| R[repair: LLM sees<br/>the rule failures]
    R --> F
    F -->|passes or out of retries| G[ground<br/>evidence + confidence]
    G --> H{route}
    H -->|all checks pass| I[(auto-accept)]
    H -->|any doubt or large loss| J[(human review queue)]
    J --> K[approve / correct / reject<br/>audit log]
    K --> L[reviewed gold labels<br/>grow the eval set]
```

Each box is a plain Python function over one state object ([`pipeline.py`](src/lossrun/pipeline.py)). The same graph runs on a built-in runner with no dependencies or on **LangGraph** ([`graph_langgraph.py`](src/lossrun/graph_langgraph.py)); a test checks the two give identical results.

| Step | What it does |
|---|---|
| `read_document` | Text layer via pdfplumber; pages without one are rendered, denoised and OCR'd with Tesseract. |
| `classify` | Is this a loss run, and which carrier layout is it? |
| `extract` | Rules for known layouts; for anything else, Claude via a tool call that returns schema-valid JSON (Pydantic). |
| `validate` | 12 business rules, e.g. paid + expense + reserve − recovery = incurred; claims sum to the printed period total; claim count matches; loss date inside the policy term. |
| `escalate_to_llm` | Hybrid mode: rules failed validation or saw format drift, so the LLM takes over. |
| `repair` | The LLM gets the rule failures and the document again, up to 2 times. It is told never to change a printed value just to make the numbers agree, and carrier misprints are never sent for repair. |
| `ground` | Finds each value in the source text, on its own claim row or policy section. Off-row, OCR'd or missing values lose confidence. |
| `route` | Auto-accept only if no rule failed, every field is at or above 0.80 confidence, and no claim reaches the large-loss threshold ($100,000). |

## Results

80 synthetic loss runs (721 claims) from four fictional carriers: three known layouts, a 2026 format change at one carrier (two amount columns swapped), one carrier the rules have never seen, and 14 scanned documents. About 5% of policy terms carry a printed total that does not match its claims, as real loss runs sometimes do.

| Strategy | Field accuracy | Claim recall | Straight-through | **Silent errors** | Errors caught |
|---|---:|---:|---:|---:|---:|
| Rules only (offline, free) | 73.3% | 74.5% | 40.0% | **0.0%** | 100% |
| Hybrid: rules, then Claude | 100.0% | 100.0% | 67.5% | **0.0%** | 100% |
| Claude for every document | 100.0% | 100.0% | 66.2% | **0.0%** | 100% |

What the rules-only baseline shows (full report: [`reports/eval_rules.md`](reports/eval_rules.md)):

* On the layouts they were written for, rules are exact and free. They cannot read the unseen carrier at all, and they lose rows on noisy scans.
* **They never fail silently.** The 2026 format change is the dangerous case: swapped columns still add up, so every arithmetic check passes. A header check catches it instead and sends the document to review.
* Every document with a wrong value went to a person. The cost of that safety is a 40% straight-through rate, and raising it without letting errors through is what the LLM path is for.

What the LLM paths add (full reports: [`reports/eval_hybrid.md`](reports/eval_hybrid.md), [`reports/eval_llm.md`](reports/eval_llm.md)):

* Hybrid reaches 100.0% field accuracy and 100.0% claim recall with **0.0% silent errors**, lifting straight-through from 40.0% to 67.5% — including the unseen `ledger` layout, which goes from 0% to 100% field accuracy. It takes 6.46 s per document (121,998 tokens in / 84,211 out).
* Claude for every document matches the accuracy (100.0% / 100.0%, 0.0% silent errors) at 66.2% straight-through, but costs about twice the tokens (251,852 in / 164,542 out) and twice the time (12.04 s per document) — so hybrid is the default. The extra reviews are mostly uncertain fields, not errors: avoidable reviews are 1.2% (hybrid) vs 2.5% (Claude-only).

## Quick start

```bash
git clone https://github.com/caobaohua/loss-run-agent.git && cd loss-run-agent
python3.12 -m venv .venv && source .venv/bin/activate   # Python 3.11+ required
pip install -e ".[dev]"            # add ,langgraph or ,bedrock as needed
# OCR needs Tesseract: brew install tesseract  |  sudo apt-get install tesseract-ocr

make data          # 80 synthetic loss runs + gold labels in data/eval (already committed)
make test          # unit and integration tests, no API key needed
make eval          # rules-only baseline, offline

export ANTHROPIC_API_KEY=...       # or LLM_PROVIDER=bedrock with AWS credentials and BEDROCK_MODEL_ID
make eval-hybrid   # rules first, Claude when they fail
make demo          # loads results into review.db and opens the review UI on http://127.0.0.1:8765
```

Process your own files:

```bash
lossrun process path/to/loss_runs/ --db review.db     # extract, validate, route
lossrun review list --db review.db                    # what is waiting for a person
lossrun review correct LR-0004 'claims[2].reserve' 12500.00 --reviewer ana --comment "per adjuster"
lossrun review approve LR-0004 --reviewer ana
lossrun review export-gold --db review.db             # reviewer work becomes evaluation data
lossrun summary LR-0004 --db review.db                # underwriting summary by policy term
```

## Use it from Claude (MCP)

`lossrun mcp` serves four **read-only** tools: `list_documents`, `get_loss_run`, `loss_summary` and `search_claims`. An assistant can answer *"which open claims over $250k does this account have?"*, but it cannot approve anything, and it only summarizes documents that passed review. Claude Desktop config:

```json
{ "mcpServers": { "loss-run-agent": { "command": "lossrun", "args": ["mcp", "--db", "/absolute/path/review.db"] } } }
```

## Evaluation metrics

| Metric | Definition |
|---|---|
| Field accuracy | Correct fields ÷ gold fields; amounts within $0.01, IDs ignoring spaces and dashes, names ignoring case and punctuation. |
| Claim recall / precision | Gold claims found ÷ gold claims; found claims that exist ÷ found claims. |
| Straight-through | Documents auto-accepted with no human look. |
| **Silent errors** | Auto-accepted documents with any wrong critical field (anything but carrier name or loss description) ÷ all documents. |
| Errors caught | Of documents with a wrong critical field, the share routed to a person. |
| Avoidable reviews | Routed to a person although the extraction was right, the carrier's totals were consistent and no claim was large. |

CI runs the offline evaluation on every push and **fails the build if any silent error appears**.

## Repository layout

```
src/lossrun/
  pipeline.py          agent graph, nodes, edges, settings
  graph_langgraph.py   the same graph on LangGraph
  extractors/          rules.py (baseline), llm.py (Claude, schema retry, repair)
  llm_clients.py       Anthropic HTTP API, AWS Bedrock Converse, test double
  validate.py          insurance business rules
  grounding.py         evidence search and confidence
  routing.py           auto-accept vs human review
  review/              SQLite queue + audit log, reviewer web UI
  mcp_server.py        read-only MCP tools
  evaluate.py          metrics and reports
  synth/               synthetic carriers, layouts, scans, gold labels
data/eval/             80 PDFs, gold JSON, manifest
docs/                  DESIGN.md (decisions), DATA_CARD.md
tests/                 38 tests, including the agent loop with a scripted LLM
```

## Limitations and next steps

* **Synthetic data.** The layouts are mine, modeled on common loss-run formats. Real carriers are messier: 50-page runs, subtotals by coverage part, handwritten notes.
* **Long documents.** Extraction sends the whole document in one call. Next: page-chunked extraction with a merge-and-reconcile step.
* **Privacy.** Real loss runs carry claimant names and injury details. Production use needs PII redaction before any model call, or a private deployment such as Claude on Amazon Bedrock inside the insurer's AWS account (the Bedrock client is included).
* **More document types.** Next: commercial insurance applications (ACORD 125-style fields) and first notice of loss (FNOL) intake, reusing the same validate, ground and review loop.
* **Calibration.** Confidence comes from simple grounding rules. With enough reviewed data, fit per-field thresholds to a target silent error rate.

## Glossary

**Loss run**: a carrier's report of an account's claims history. **Incurred**: paid + outstanding reserve − recoveries. **ALAE**: allocated loss adjustment expense, the cost of handling a specific claim. **Reserve**: the carrier's estimate of what is still to be paid. **Subrogation / salvage**: money recovered from a responsible third party or from damaged property. **Valuation date**: the date the figures are as of. **Large loss**: a claim big enough to need an underwriter's attention on its own. **Straight-through processing**: work completed with no human touch.

## About

Built by Baohua (Bob) Cao as a portfolio project on AI agents for insurance. All data is synthetic and fictional; no real policyholder, claimant or carrier data is used. MIT license.
