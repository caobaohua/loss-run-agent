# Design decisions

Short records of the choices that shape this project, and what was traded for them.

## 1. Optimize for silent errors, not accuracy

An extraction error that a person sees costs a minute. One that nobody sees ends up in a rate. So the routing policy is tuned so the silent error rate is zero on the evaluation set, and straight-through rate is the number to raise *within* that constraint. CI fails if a silent error appears.

*Trade-off:* more documents reach a person than a pure accuracy target would send.

## 2. Confidence is earned by grounding

LLM self-reported confidence is poorly calibrated. Each value is instead searched for in the source text, inside its own claim row (anchored on the claim number) or its own policy section. Scores: 0.97 on a native text layer, 0.85 on OCR'd text, ×0.9 if found only elsewhere in the document, 0.30 if not found. Anything the model lists as uncertain is capped at 0.5.

Anchoring matters. On one scan, OCR turned "Claim Number" into "Ctaim Number"; the rules parser missed that header and wrote the next claim's values onto the previous one. Every value was "on the page", but not on the right row, so grounding marked them down. The parser now also refuses to overwrite a claim, and the claim-count rule flags the dropped claim.

## 3. Business rules are the main safety net

Validation encodes what an underwriting assistant checks by eye: each claim adds up; claims sum to the printed period total; the claim count matches; losses fall inside their policy term and before the valuation date; closed claims carry no reserve; no duplicate claim numbers.

The rules have a blind spot: values in the wrong column. If a carrier swaps "Paid Loss" and "Paid Exp.", every sum still holds. That is why the rules parser checks the column header it was written for, and why the LLM prompt says to read amounts by header, never by position.

## 4. Repair may fix misreadings, never the carrier's numbers

The repair step gives the LLM the validator's findings. It is told to correct misread values and not to change a printed value just to make the arithmetic work. Failures that cannot be misreadings (a printed period total that disagrees with its claims, a closed claim with a reserve) are never sent for repair at all: they go to a person, because "fixing" them would mean falsifying the carrier's document.

## 5. Rules first, LLM on failure (hybrid)

Known layouts are parsed deterministically: free, instant, exact on clean text. The LLM handles unknown layouts, format drift and documents whose rules output fails validation. This keeps model spend proportional to difficulty, and the evaluation reports token usage per strategy.

## 6. Forced tool calls for structured output

The LLM must call a single tool whose input schema is the Pydantic model (with `$defs` inlined, since not every tool-calling API resolves references). Output that fails schema validation gets exactly one retry with the validation error shown. The client speaks the Anthropic HTTP API directly (no SDK dependency) or AWS Bedrock's Converse API, which is how many insurers reach Claude inside their own cloud accounts.

## 7. Large losses always get a person

Above a configurable threshold ($100,000 by default), a claim goes to review even when extraction is clean. This is a business rule, not an accuracy rule: such claims drive the price and deserve a human look regardless.

## 8. Review work feeds evaluation

Corrections are validated against the schema before they are saved, every action is written to an append-only audit log (who, when, field, old value, new value, comment), and approved or corrected documents export as gold labels. The queue is both a safety mechanism and a data flywheel.

## 9. Assistants can read, not approve

The MCP server exposes only read-only tools, annotated as such, and summarizes only documents that were auto-accepted or reviewed. An assistant can help an underwriter explore an account; it cannot mark anything as reviewed.

## 10. One graph, two runners

Nodes are plain functions and edges a single `next_node` function, so the agent runs without any framework (simple to test and debug) or on LangGraph (for teams standardized on it) with identical behavior.
