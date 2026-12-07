"""Command line: generate data, process documents, evaluate, review, serve MCP."""

from __future__ import annotations

import json
from pathlib import Path

import click

from lossrun.llm_clients import LLMError
from lossrun.pipeline import Settings
from lossrun.pipeline import build_agent as _build_agent
from lossrun.review.store import ReviewStore
from lossrun.tracing import Tracer


def build_agent(settings, tracer, offline):
    try:
        return _build_agent(settings, tracer, offline=offline)
    except LLMError as e:
        raise click.ClickException(f"{e}. Add --offline to run the rules-only baseline without an LLM.") from e


def _settings(config: str, strategy: str | None) -> Settings:
    s = Settings.load(config)
    if strategy:
        s.strategy = strategy
    return s


@click.group()
def main():
    """Loss-run extraction agent with evaluation and a human review queue."""


@main.command()
@click.option("--out", default="data/eval", show_default=True, help="Output folder")
@click.option("--n", default=80, show_default=True, help="Number of documents")
@click.option("--seed", default=7, show_default=True)
def generate(out, n, seed):
    """Generate synthetic loss runs (fictional) with gold labels."""
    from lossrun.synth.build import build

    m = build(Path(out), n=n, seed=seed)
    click.echo(f"wrote {len(m)} documents and gold labels to {out}")


@main.command()
@click.argument("paths", nargs=-1, required=True, type=click.Path(exists=True))
@click.option("--db", default="review.db", show_default=True)
@click.option("--config", default="config.toml", show_default=True)
@click.option("--strategy", type=click.Choice(["rules", "llm", "hybrid"]))
@click.option("--offline", is_flag=True, help="Never call an LLM (rules only)")
@click.option("--trace", default="traces/process.jsonl", show_default=True)
def process(paths, db, config, strategy, offline, trace):
    """Extract one or more PDFs (files or folders) and queue them for review where needed."""
    agent = build_agent(_settings(config, strategy), Tracer(trace), offline=offline)
    store = ReviewStore(db)
    pdfs = [q for p in paths for q in (sorted(Path(p).glob("*.pdf")) if Path(p).is_dir() else [Path(p)])]
    for pdf in pdfs:
        st = agent.run(pdf)
        store.add(st)
        click.echo(f"{st.doc_id:12} {st.decision.route:13} {'; '.join(st.decision.reasons)[:110]}")
    click.echo(json.dumps(store.stats()))


@main.command("eval")
@click.option("--data", default="data/eval", show_default=True)
@click.option("--config", default="config.toml", show_default=True)
@click.option("--strategy", type=click.Choice(["rules", "llm", "hybrid"]))
@click.option("--offline", is_flag=True, help="Never call an LLM (rules only)")
@click.option("--limit", type=int, help="Only the first N documents")
@click.option("--out", default="reports", show_default=True)
@click.option("--db", default=None, help="Also load results into this review database")
def evaluate_cmd(data, config, strategy, offline, limit, out, db):
    """Run the agent over the labeled set and write a report."""
    from lossrun.evaluate import run_eval, to_markdown

    settings = _settings(config, strategy)
    name = "rules" if offline else settings.strategy
    agent = build_agent(settings, Tracer(Path(out) / f"trace_{name}.jsonl"), offline=offline)
    report = run_eval(agent, data, limit, ReviewStore(db) if db else None)
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / f"eval_{name}.json").write_text(json.dumps(report, indent=2, default=str))
    md = to_markdown(report)
    (Path(out) / f"eval_{name}.md").write_text(md)
    click.echo(md)


@main.group()
def review():
    """Work the human review queue from the terminal, or start the web UI."""


@review.command("serve")
@click.option("--db", default="review.db", show_default=True)
@click.option("--port", default=8765, show_default=True)
@click.option("--host", default="127.0.0.1", show_default=True)
def review_serve(db, port, host):
    from lossrun.review.server import serve

    serve(ReviewStore(db), host, port)


@review.command("list")
@click.option("--db", default="review.db", show_default=True)
@click.option("--status", default="pending_review", show_default=True)
def review_list(db, status):
    for r in ReviewStore(db).queue(status):
        click.echo(f"{r['doc_id']:12} {r['layout']:8} {json.loads(r['reasons'])[0][:100]}")


@review.command("show")
@click.argument("doc_id")
@click.option("--db", default="review.db", show_default=True)
def review_show(doc_id, db):
    store = ReviewStore(db)
    row = store.get(doc_id)
    click.echo(f"{doc_id}  status={row['status']}  route={row['route']}")
    for reason in json.loads(row["reasons"]):
        click.echo(f"  - {reason}")
    lr = store.current_loss_run(doc_id)
    click.echo(lr.model_dump_json(indent=2) if lr else "(no extraction)")


@review.command("approve")
@click.argument("doc_id")
@click.option("--db", default="review.db", show_default=True)
@click.option("--reviewer", required=True)
@click.option("--comment")
def review_approve(doc_id, db, reviewer, comment):
    ReviewStore(db).approve(doc_id, reviewer, comment)
    click.echo("approved")


@review.command("correct")
@click.argument("doc_id")
@click.argument("path")
@click.argument("value")
@click.option("--db", default="review.db", show_default=True)
@click.option("--reviewer", required=True)
@click.option("--comment")
def review_correct(doc_id, path, value, db, reviewer, comment):
    """Example: lossrun review correct LR-0004 'claims[2].paid_loss' 12500.00 --reviewer bob"""
    ReviewStore(db).correct(doc_id, path, value, reviewer, comment)
    click.echo("corrected")


@review.command("reject")
@click.argument("doc_id")
@click.option("--db", default="review.db", show_default=True)
@click.option("--reviewer", required=True)
@click.option("--comment", required=True)
def review_reject(doc_id, db, reviewer, comment):
    ReviewStore(db).reject(doc_id, reviewer, comment)
    click.echo("rejected")


@review.command("export-gold")
@click.option("--db", default="review.db", show_default=True)
@click.option("--out", default="data/reviewed_gold", show_default=True)
def review_export(db, out):
    """Write reviewed documents as gold labels, so review work grows the evaluation set."""
    click.echo(f"exported {ReviewStore(db).export_gold(out)} reviewed documents to {out}")


@main.command()
@click.argument("doc_id")
@click.option("--db", default="review.db", show_default=True)
def summary(doc_id, db):
    """Underwriting summary for one document."""
    from lossrun.summary import summarize

    lr = ReviewStore(db).current_loss_run(doc_id)
    click.echo(json.dumps(summarize(lr), indent=2) if lr else "no extraction")


@main.command()
@click.option("--db", default="review.db", show_default=True)
def mcp(db):
    """Serve read-only tools over MCP (stdio)."""
    from lossrun.mcp_server import main as run

    run(db)


if __name__ == "__main__":
    main()
