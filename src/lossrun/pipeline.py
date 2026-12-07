"""The extraction agent as a small state graph.

    read_document -> classify -> extract -> validate --(ok)--------------------> ground -> route
                                    ^          |
                                    |          +--(rules failed, hybrid)--> escalate_to_llm --+
                                    |          +--(errors, retries left)--> repair -----------+
                                    +---------------------------------------------------------+

Every node is a plain function over PipelineState, so the same graph runs on the built-in
runner (no dependencies) or on LangGraph (see graph_langgraph.py).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from lossrun.classify import classify
from lossrun.extractors.base import Extractor
from lossrun.extractors.rules import RulesExtractor
from lossrun.grounding import ground
from lossrun.pdf_io import PageText, read_pdf
from lossrun.routing import RoutingPolicy, route
from lossrun.schemas import Extraction, RoutingDecision, RuleFailure
from lossrun.tracing import Tracer, new_run_id
from lossrun.validate import validate_extraction


@dataclass
class Settings:
    strategy: str = "hybrid"  # rules | llm | hybrid
    max_repair_attempts: int = 2
    ocr: bool = True
    policy: RoutingPolicy = field(default_factory=RoutingPolicy)
    llm_provider: str = "anthropic"
    llm_model: str | None = None

    @classmethod
    def load(cls, path: str | Path = "config.toml") -> Settings:
        p = Path(path)
        if not p.exists():
            return cls()
        cfg = tomllib.loads(p.read_text())
        ex, ro, llm = cfg.get("extraction", {}), cfg.get("routing", {}), cfg.get("llm", {})
        return cls(strategy=ex.get("strategy", "hybrid"), max_repair_attempts=ex.get("max_repair_attempts", 2),
                   ocr=ex.get("ocr", True),
                   policy=RoutingPolicy(confidence_threshold=ro.get("confidence_threshold", 0.8),
                                        large_loss_threshold=Decimal(str(ro.get("large_loss_threshold", 100000)))),
                   llm_provider=llm.get("provider", "anthropic"), llm_model=llm.get("model"))


@dataclass
class PipelineState:
    doc_id: str
    pdf_path: str
    run_id: str = field(default_factory=new_run_id)
    pages: list[PageText] = field(default_factory=list)
    is_loss_run: bool = True
    layout: str = "unknown"
    extraction: Extraction | None = None
    failures: list[RuleFailure] = field(default_factory=list)
    repair_attempts: int = 0
    escalated: bool = False
    extractors_used: list[str] = field(default_factory=list)
    decision: RoutingDecision | None = None

    @property
    def errors(self) -> list[RuleFailure]:
        return [f for f in self.failures if f.severity == "error"]


class Agent:
    def __init__(self, settings: Settings | None = None, llm: Extractor | None = None,
                 tracer: Tracer | None = None):
        self.s = settings or Settings()
        self.rules = RulesExtractor()
        self.llm = llm  # an LLMExtractor, or None to run offline
        self.tracer = tracer or Tracer()
        if self.s.strategy == "llm" and self.llm is None:
            raise ValueError("strategy 'llm' needs an LLM extractor")

    # ------------------------------------------------------------------ nodes
    def read_document(self, st: PipelineState, out: dict):
        st.pages = read_pdf(st.pdf_path, ocr=self.s.ocr)
        out.update(pages=len(st.pages), ocr_pages=sum(p.ocr for p in st.pages))

    def classify(self, st: PipelineState, out: dict):
        c = classify("\n".join(p.text for p in st.pages))
        st.is_loss_run, st.layout = c.is_loss_run, c.layout
        out.update(is_loss_run=c.is_loss_run, layout=c.layout, score=c.score)

    def extract(self, st: PipelineState, out: dict):
        use_llm = self.s.strategy == "llm" or (self.s.strategy == "hybrid" and st.layout == "unknown"
                                               and self.llm is not None)
        extractor = self.llm if use_llm else self.rules
        st.extraction = extractor.extract(st.pages, st.layout)
        st.extractors_used.append(extractor.name)
        out.update(extractor=extractor.name, **_size(st.extraction))

    def validate(self, st: PipelineState, out: dict):
        st.failures = validate_extraction(st.extraction)
        out.update(errors=len(st.errors), rules=sorted({f.rule for f in st.errors}))

    def escalate_to_llm(self, st: PipelineState, out: dict):
        st.escalated = True
        st.extraction = self.llm.extract(st.pages, st.layout)
        st.extractors_used.append(self.llm.name)
        out.update(reason=sorted({f.rule for f in st.errors}), **_size(st.extraction))

    def repair(self, st: PipelineState, out: dict):
        st.repair_attempts += 1
        st.extraction = self.llm.repair(st.pages, st.layout, st.extraction, st.errors)
        out.update(attempt=st.repair_attempts, fixing=sorted({f.rule for f in st.errors}), **_size(st.extraction))

    def ground(self, st: PipelineState, out: dict):
        st.extraction = ground(st.extraction, st.pages)
        low = [e for e in st.extraction.evidence if e.confidence < self.s.policy.confidence_threshold]
        out.update(fields=len(st.extraction.evidence), low_confidence=len(low))

    def route(self, st: PipelineState, out: dict):
        if not st.is_loss_run:
            st.decision = RoutingDecision(route="human_review", reasons=["document is not recognized as a loss run"])
        else:
            st.decision = route(st.extraction, st.failures, self.s.policy)
        out.update(route=st.decision.route, reasons=st.decision.reasons)

    # ------------------------------------------------------------------ edges
    def next_node(self, node: str, st: PipelineState) -> str | None:
        if node == "read_document":
            return "classify"
        if node == "classify":
            return "extract" if st.is_loss_run else "route"
        if node in ("extract", "escalate_to_llm", "repair"):
            return "validate"
        if node == "validate":
            if not st.errors:
                return "ground"
            last = st.extractors_used[-1]
            if last == "rules" and self.s.strategy == "hybrid" and self.llm is not None and not st.escalated:
                return "escalate_to_llm"
            if last == "llm" and st.repair_attempts < self.s.max_repair_attempts and _repairable(st.errors):
                return "repair"
            return "ground"
        if node == "ground":
            return "route"
        return None

    NODES = ("read_document", "classify", "extract", "validate", "escalate_to_llm", "repair", "ground", "route")

    def run_node(self, node: str, st: PipelineState) -> PipelineState:
        with self.tracer.span(st.run_id, st.doc_id, node) as out:
            getattr(self, node)(st, out)
        return st

    def run(self, pdf_path: str | Path, doc_id: str | None = None) -> PipelineState:
        st = PipelineState(doc_id=doc_id or Path(pdf_path).stem, pdf_path=str(pdf_path))
        node: str | None = "read_document"
        while node:
            self.run_node(node, st)
            node = self.next_node(node, st)
        return st


def _size(ex: Extraction | None) -> dict:
    if ex is None or ex.loss_run is None:
        return {"claims": 0, "notes": ex.notes if ex else []}
    return {"claims": len(ex.loss_run.claims), "periods": len(ex.loss_run.policy_periods),
            "input_tokens": ex.input_tokens, "output_tokens": ex.output_tokens}


# A printed total that disagrees with its claims is the carrier's problem, not a misreading;
# asking the model again cannot fix it and could tempt it to "fix" the numbers.
_NOT_REPAIRABLE = {"period_total", "closed_with_reserve"}


def _repairable(errors: list[RuleFailure]) -> bool:
    return any(f.rule not in _NOT_REPAIRABLE for f in errors)


def build_agent(settings: Settings, tracer: Tracer | None = None, offline: bool = False) -> Agent:
    """Build an agent from settings. offline=True never touches an LLM, whatever the strategy says."""
    llm = None
    if not offline and settings.strategy in ("llm", "hybrid"):
        from lossrun.extractors.llm import LLMExtractor
        from lossrun.llm_clients import make_client

        llm = LLMExtractor(make_client(settings.llm_provider, settings.llm_model))
    if offline:
        settings = Settings(**{**settings.__dict__, "strategy": "rules"})
    return Agent(settings, llm=llm, tracer=tracer)
