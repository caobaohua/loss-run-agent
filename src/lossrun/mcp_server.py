"""MCP server: lets an assistant such as Claude read loss-run data, and nothing more.

Every tool is read-only. Approving, correcting or rejecting an extraction stays with a person
in the review UI, so an assistant can answer "what are this account's open large losses?" but
can never mark a document as reviewed.

Run:  lossrun mcp --db review.db     (stdio transport, for Claude Desktop or Claude Code)
"""

from __future__ import annotations

import json
from decimal import Decimal

try:  # MCP Python SDK 2.x renamed FastMCP to MCPServer; support both
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # pragma: no cover - mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server
from mcp.types import ToolAnnotations

from lossrun.review.store import ReviewStore
from lossrun.summary import summarize

TRUSTED = ("accepted", "approved", "corrected")


READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)


def build_server(store: ReviewStore):
    mcp = _Server("loss-run-agent")

    @mcp.tool(annotations=READ_ONLY)
    def list_documents(status: str = "all") -> str:
        """List processed loss runs. status: all | accepted | pending_review | approved | corrected | rejected."""
        rows = store.all() if status == "all" else store.queue(status)
        return json.dumps([{"doc_id": r["doc_id"], "status": r["status"], "layout": r["layout"],
                            "reasons": json.loads(r["reasons"])[:3]} for r in rows], indent=2)

    @mcp.tool(annotations=READ_ONLY)
    def get_loss_run(doc_id: str) -> str:
        """Return the current extracted loss run for a document, with its review status."""
        row = store.get(doc_id)
        lr = store.current_loss_run(doc_id)
        return json.dumps({"doc_id": doc_id, "status": row["status"],
                           "trusted": row["status"] in TRUSTED,
                           "loss_run": json.loads(lr.model_dump_json()) if lr else None}, indent=2)

    @mcp.tool(annotations=READ_ONLY)
    def loss_summary(doc_id: str, large_loss_threshold: float = 100000) -> str:
        """Underwriting summary: claims, incurred, open reserves and large losses by policy term.
        Only documents that were auto-accepted or approved by a reviewer are summarized."""
        row = store.get(doc_id)
        if row["status"] not in TRUSTED:
            return json.dumps({"doc_id": doc_id, "status": row["status"],
                               "error": "not reviewed yet; numbers are not trusted for underwriting"})
        lr = store.current_loss_run(doc_id)
        return json.dumps(summarize(lr, Decimal(str(large_loss_threshold))), indent=2)

    @mcp.tool(annotations=READ_ONLY)
    def search_claims(min_incurred: float = 0, status: str = "any", line_of_business: str = "any") -> str:
        """Find claims across trusted documents. status: any | Open | Closed | Reopened."""
        hits = []
        for row in store.all():
            if row["status"] not in TRUSTED:
                continue
            lr = store.current_loss_run(row["doc_id"])
            if lr is None or (line_of_business != "any" and lr.line_of_business != line_of_business):
                continue
            for c in lr.claims:
                if c.total_incurred >= Decimal(str(min_incurred)) and status in ("any", c.status):
                    hits.append({"doc_id": row["doc_id"], "insured": lr.insured_name, "claim_number": c.claim_number,
                                 "loss_date": str(c.loss_date), "status": c.status,
                                 "incurred": str(c.total_incurred), "description": c.description})
        return json.dumps(sorted(hits, key=lambda h: -float(h["incurred"]))[:100], indent=2)

    return mcp


def main(db: str = "review.db") -> None:
    build_server(ReviewStore(db)).run()
