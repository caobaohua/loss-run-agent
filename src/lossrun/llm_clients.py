"""LLM clients behind one small interface: call a single tool and return its input.

Forcing a tool call is the most reliable way to get schema-shaped JSON back. The Anthropic
client uses the HTTP API directly (no SDK needed); the Bedrock client uses boto3's Converse
API, which is how many insurers reach Claude inside their own AWS accounts.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass
class ToolCallResult:
    tool_input: dict
    input_tokens: int
    output_tokens: int
    model: str
    latency_ms: int


class LLMClient(Protocol):
    model: str

    def call_tool(self, system: str, user: str, tool_name: str, tool_description: str, schema: dict,
                  max_tokens: int = 8000) -> ToolCallResult: ...


class LLMError(RuntimeError):
    pass


# ----------------------------------------------------------------------------- Anthropic HTTP API
def _urllib_transport(url: str, headers: dict, body: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
        return json.load(resp)


class AnthropicClient:
    URL = "https://api.anthropic.com/v1/messages"
    RETRY_STATUS = {408, 429, 500, 502, 503, 529}

    def __init__(self, model: str | None = None, api_key: str | None = None, timeout: float = 120,
                 max_retries: int = 4, transport: Callable[[str, dict, dict, float], dict] | None = None):
        self.model = model or os.environ.get("LLM_MODEL", "claude-sonnet-5-5")
        self.api_key = api_key or os.environ.get("ANTHROPIC_API_KEY", "")
        self.timeout, self.max_retries = timeout, max_retries
        self.transport = transport or _urllib_transport
        if not self.api_key and transport is None:
            raise LLMError("ANTHROPIC_API_KEY is not set")

    def call_tool(self, system, user, tool_name, tool_description, schema, max_tokens=8000) -> ToolCallResult:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            # NOTE (Dec 7 2026): the 5-5 model generation rejects `temperature` (400: deprecated for this model); omit it entirely.
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "tools": [{"name": tool_name, "description": tool_description, "input_schema": schema}],
            # NOTE (Dec 7 2026): the 5-5 model generation rejects forced tool_choice ("tool"/"any" -> 400 invalid_request_error). "auto" still returns a tool_use block for this single-tool extraction prompt.
            "tool_choice": {"type": "auto"},
        }
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        start = time.monotonic()
        for attempt in range(self.max_retries + 1):
            try:
                data = self.transport(self.URL, headers, body, self.timeout)
                break
            except urllib.error.HTTPError as e:
                if e.code not in self.RETRY_STATUS or attempt == self.max_retries:
                    raise LLMError(f"Anthropic API error {e.code}: {e.read()[:300]!r}") from e
                time.sleep(min(2 ** attempt, 20))
        block = next((b for b in data.get("content", []) if b.get("type") == "tool_use"), None)
        if block is None:
            raise LLMError(f"model did not call {tool_name}; stop_reason={data.get('stop_reason')}")
        usage = data.get("usage", {})
        return ToolCallResult(block["input"], usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                              data.get("model", self.model), int((time.monotonic() - start) * 1000))


# ----------------------------------------------------------------------------- AWS Bedrock
class BedrockClient:
    def __init__(self, model: str | None = None, region: str | None = None, client=None):
        self.model = model or os.environ.get("BEDROCK_MODEL_ID", "")
        if not self.model:
            raise LLMError("set BEDROCK_MODEL_ID to a Claude model or inference profile enabled in your account")
        if client is None:
            import boto3  # optional dependency: pip install '.[bedrock]'

            client = boto3.client("bedrock-runtime", region_name=region or os.environ.get("AWS_REGION"))
        self.client = client

    def call_tool(self, system, user, tool_name, tool_description, schema, max_tokens=8000) -> ToolCallResult:
        start = time.monotonic()
        resp = self.client.converse(
            modelId=self.model,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            toolConfig={
                "tools": [{"toolSpec": {"name": tool_name, "description": tool_description,
                                        "inputSchema": {"json": schema}}}],
                "toolChoice": {"tool": {"name": tool_name}},
            },
            inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
        )
        content = resp["output"]["message"]["content"]
        block = next((c["toolUse"] for c in content if "toolUse" in c), None)
        if block is None:
            raise LLMError(f"model did not call {tool_name}; stopReason={resp.get('stopReason')}")
        usage = resp.get("usage", {})
        return ToolCallResult(block["input"], usage.get("inputTokens", 0), usage.get("outputTokens", 0),
                              self.model, int((time.monotonic() - start) * 1000))


# ----------------------------------------------------------------------------- test double
class FakeClient:
    """Returns scripted tool inputs in order and records every prompt it was sent."""

    def __init__(self, responses: list[dict], model: str = "fake-model"):
        self.responses, self.model, self.calls = list(responses), model, []

    def call_tool(self, system, user, tool_name, tool_description, schema, max_tokens=8000) -> ToolCallResult:
        self.calls.append({"system": system, "user": user, "tool": tool_name})
        if not self.responses:
            raise LLMError("FakeClient ran out of scripted responses")
        return ToolCallResult(self.responses.pop(0), 1000, 500, self.model, 1)


def make_client(provider: str | None = None, model: str | None = None) -> LLMClient:
    provider = (provider or os.environ.get("LLM_PROVIDER", "anthropic")).lower()
    if provider == "anthropic":
        return AnthropicClient(model=model)
    if provider == "bedrock":
        return BedrockClient(model=model)
    raise LLMError(f"unknown LLM provider {provider!r}")
