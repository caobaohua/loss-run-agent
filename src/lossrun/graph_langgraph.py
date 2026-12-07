"""The same agent wired as a LangGraph StateGraph (optional: pip install '.[langgraph]').

Nodes and edges are the ones in pipeline.Agent; this module only hands them to LangGraph, so
the two runners cannot drift apart. tests/test_langgraph.py checks they give the same result.
"""

from __future__ import annotations

from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from lossrun.pipeline import Agent, PipelineState


class GraphState(TypedDict):
    state: PipelineState


def build_graph(agent: Agent):
    g = StateGraph(GraphState)

    def make_node(name: str):
        def node(gs: GraphState) -> GraphState:
            return {"state": agent.run_node(name, gs["state"])}

        return node

    def make_edge(name: str):
        def edge(gs: GraphState) -> str:
            return agent.next_node(name, gs["state"]) or END

        return edge

    for name in Agent.NODES:
        g.add_node(name, make_node(name))
    g.add_edge(START, "read_document")
    for name in Agent.NODES:
        g.add_conditional_edges(name, make_edge(name))
    return g.compile()


def run_with_langgraph(agent: Agent, pdf_path: str | Path, doc_id: str | None = None) -> PipelineState:
    app = build_graph(agent)
    st = PipelineState(doc_id=doc_id or Path(pdf_path).stem, pdf_path=str(pdf_path))
    return app.invoke({"state": st})["state"]
