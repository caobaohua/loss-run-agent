"""LLM extractor: reads any carrier layout, returns schema-validated JSON, and can repair itself.

The repair step gets the validator's findings and the document again. It is told to fix
misreadings only, and never to change a printed value just to make the arithmetic agree:
if the carrier's own totals are wrong, the right outcome is a person looking at it.
"""

from __future__ import annotations

import copy
import json

from pydantic import BaseModel, Field, ValidationError

from lossrun.extractors.base import Extractor
from lossrun.llm_clients import LLMClient, LLMError
from lossrun.pdf_io import PageText, full_text
from lossrun.schemas import Extraction, FieldEvidence, LossRun, RuleFailure

TOOL_NAME = "record_loss_run"
TOOL_DESCRIPTION = "Record the structured contents of one insurance loss run document."

SYSTEM_PROMPT = """You extract structured data from commercial insurance loss runs for an underwriting team.
Accuracy matters more than completeness. Never guess; never invent claims, amounts or dates.

Rules:
- Create one policy period for every policy term the document lists, including terms with no losses
  (claim_count 0, total_incurred 0).
- A period's claim_count and total_incurred are the values the document prints for that term, exactly as
  printed, even if they disagree with the claims. Compute them only if the document prints no total.
- Create one claim for every claim listed. Its policy_number is the policy term it is listed under.
- Read amounts by their column header or label, not by position. Carriers change column order.
- Amounts are plain numbers (no $ or commas). Recovery (subrogation or salvage) is a positive number even
  when printed in parentheses or with a minus sign.
- Dates are YYYY-MM-DD. If a report date is not printed, use null.
- Status is Open, Closed or Reopened (codes O, C, R mean the same).
- line_of_business is one of: Commercial Auto, General Liability, Workers Compensation, Commercial Property.
- Copy claim numbers, policy numbers and names exactly as printed. Join descriptions that wrap onto a second line.
- Put the path of every value you are not sure about in uncertain_fields, for example "claims[3].paid_loss"
  or "policy_periods[0].total_incurred". Text from OCR'd pages may contain misread characters."""

REPAIR_PROMPT = """A validator checked your extraction and found the problems listed below.
Re-read the document and correct any value you extracted wrongly.
Do NOT change a value that is printed that way in the document just to make the numbers agree: if the
document itself is inconsistent (for example a printed total that does not match its claims), keep the
printed value and add its path to uncertain_fields. A person will review it."""


class _Payload(BaseModel):
    loss_run: LossRun
    uncertain_fields: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _inline_refs(schema: dict) -> dict:
    """Inline $defs and simplify Decimal fields so any tool-calling API accepts the schema."""
    defs = schema.pop("$defs", {})

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            if "anyOf" in node and any(o.get("type") == "number" for o in node["anyOf"] if isinstance(o, dict)):
                out = {k: v for k, v in node.items() if k != "anyOf"}
                out["type"] = "number"
                return walk(out)
            return {k: walk(v) for k, v in node.items() if k != "title"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


TOOL_SCHEMA = _inline_refs(_Payload.model_json_schema())


def _document_prompt(pages: list[PageText], layout_hint: str) -> str:
    hint = f"Layout family guess: {layout_hint}.\n" if layout_hint != "unknown" else ""
    return f"{hint}Extract this loss run.\n\n<document>\n{full_text(pages)}\n</document>"


class LLMExtractor(Extractor):
    name = "llm"
    can_repair = True

    def __init__(self, client: LLMClient, max_tokens: int = 8000):
        self.client = client
        self.max_tokens = max_tokens

    def _call(self, user: str) -> tuple[_Payload | None, int, int, str | None]:
        try:
            res = self.client.call_tool(SYSTEM_PROMPT, user, TOOL_NAME, TOOL_DESCRIPTION, TOOL_SCHEMA,
                                        self.max_tokens)
        except LLMError as e:
            return None, 0, 0, f"llm call failed: {e}"
        try:
            return _Payload.model_validate(res.tool_input), res.input_tokens, res.output_tokens, None
        except ValidationError as e:
            # One schema retry: show the model exactly which fields failed.
            retry = (f"{user}\n\nYour previous answer did not match the schema:\n{e}\n"
                     f"Previous answer:\n{json.dumps(res.tool_input)[:20000]}")
            try:
                res2 = self.client.call_tool(SYSTEM_PROMPT, retry, TOOL_NAME, TOOL_DESCRIPTION, TOOL_SCHEMA,
                                             self.max_tokens)
                return (_Payload.model_validate(res2.tool_input), res.input_tokens + res2.input_tokens,
                        res.output_tokens + res2.output_tokens, None)
            except (LLMError, ValidationError) as e2:
                return None, res.input_tokens, res.output_tokens, f"schema validation failed twice: {e2}"[:500]

    def _to_extraction(self, payload, tin, tout, err) -> Extraction:
        if payload is None:
            return Extraction(loss_run=None, extractor=self.name, notes=[err or "no output"],
                              input_tokens=tin, output_tokens=tout)
        evidence = [FieldEvidence(path=p, value="", confidence=0.5) for p in payload.uncertain_fields]
        return Extraction(loss_run=payload.loss_run, extractor=self.name, evidence=evidence,
                          input_tokens=tin, output_tokens=tout)

    def extract(self, pages: list[PageText], layout: str) -> Extraction:
        return self._to_extraction(*self._call(_document_prompt(pages, layout)))

    def repair(self, pages, layout, previous: Extraction, failures: list[RuleFailure]) -> Extraction:
        if previous.loss_run is None:
            return self.extract(pages, layout)
        problems = "\n".join(f"- [{f.rule}] {f.path}: {f.message}" for f in failures)
        user = (f"{_document_prompt(pages, layout)}\n\nYour previous extraction:\n"
                f"{previous.loss_run.model_dump_json()}\n\n{REPAIR_PROMPT}\n\nProblems:\n{problems}")
        ex = self._to_extraction(*self._call(user))
        return ex.model_copy(update={"input_tokens": ex.input_tokens + previous.input_tokens,
                                     "output_tokens": ex.output_tokens + previous.output_tokens})
