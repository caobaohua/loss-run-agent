"""Reviewer web UI: the original PDF next to every extracted field, with the reasons it was flagged.

Standard library HTTP server plus Jinja2, so it runs anywhere. It is a local demo with no
authentication: bind it to localhost only.
"""

from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from jinja2 import Environment

from lossrun.grounding import iter_fields
from lossrun.review.store import ReviewStore
from lossrun.schemas import Extraction
from lossrun.validate import validate

_ENV = Environment(autoescape=True)

_BASE = """<!doctype html><html><head><meta charset="utf-8"><title>Loss-run review</title>
<style>
body{font:14px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;color:#1d2433;background:#f6f7f9}
header{background:#1f3a68;color:#fff;padding:10px 20px;display:flex;gap:20px;align-items:center}
header a{color:#fff;text-decoration:none;font-weight:600}
main{padding:16px 20px}
table{border-collapse:collapse;width:100%;background:#fff}
th,td{border-bottom:1px solid #e3e6eb;padding:5px 8px;text-align:left;vertical-align:top}
th{background:#eef1f5;font-weight:600}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.pending_review{background:#fff1c2}.accepted{background:#d9f2e3}.approved{background:#d9f2e3}
.corrected{background:#dbe8ff}.rejected{background:#ffd9d9}
.low{background:#fff4d6}.bad{background:#ffe1e1}
.reasons li{color:#8a1c1c}
.split{display:grid;grid-template-columns:minmax(420px,46%) 1fr;gap:16px}
.pages{max-height:88vh;overflow:auto;position:sticky;top:8px}
.pages img{width:100%;border:1px solid #ccd2da;background:#fff;margin-bottom:8px}
input[type=text]{width:100%;box-sizing:border-box;font:inherit;padding:2px 4px;border:1px solid #ccd2da}
.src{color:#5b6475;font-size:12px}
button{font:inherit;padding:6px 14px;border:0;border-radius:4px;cursor:pointer;margin-right:6px}
.ok{background:#1d7a46;color:#fff}.save{background:#1f3a68;color:#fff}.no{background:#b3261e;color:#fff}
.bar{position:sticky;top:0;background:#f6f7f9;padding:8px 0;z-index:1}
</style></head><body><header><a href="/">Loss-run review queue</a><a href="/all">All documents</a>
<a href="/audit">Audit log</a></header><main>{{ body|safe }}</main></body></html>"""

_QUEUE = """<h2>{{ title }}</h2>
<p>{% for k, v in stats.items() %}<span class="pill {{k}}">{{k}}: {{v}}</span> {% endfor %}</p>
<table><tr><th>Document</th><th>Status</th><th>Layout</th><th>Extractor</th><th>Why it is here</th></tr>
{% for r in rows %}<tr><td><a href="/doc/{{r.doc_id}}">{{r.doc_id}}</a></td>
<td><span class="pill {{r.status}}">{{r.status}}</span></td><td>{{r.layout}}</td><td>{{r.extractor}}</td>
<td><ul class="reasons">{% for x in r.reasons_list[:3] %}<li>{{x}}</li>{% endfor %}</ul></td></tr>
{% else %}<tr><td colspan="5">Nothing here.</td></tr>{% endfor %}</table>"""

_DOC = """<div class="split"><div class="pages">
<p><a href="/pdf/{{doc_id}}" target="_blank">Open the original PDF</a></p>
{% for n in range(1, pages + 1) %}<img src="/page/{{doc_id}}/{{n}}.png" alt="page {{n}}">{% endfor %}</div><div>
<h2>{{doc_id}} <span class="pill {{status}}">{{status}}</span></h2>
<p>Layout <b>{{layout}}</b> · extractor <b>{{extractor}}</b>{% if tokens %} · {{tokens}} tokens{% endif %}</p>
<h3>Why the agent sent it here</h3><ul class="reasons">{% for x in reasons %}<li>{{x}}</li>{% endfor %}</ul>
{% if live is not none %}<h3>Checks on the current values</h3>{% if live %}<ul class="reasons">
{% for f in live %}<li>[{{f.rule}}] {{f.message}}</li>{% endfor %}</ul>{% else %}<p>All business rules pass.</p>
{% endif %}{% endif %}
<form method="post" action="/doc/{{doc_id}}/submit">
<div class="bar">Reviewer <input type="text" name="reviewer" value="{{reviewer}}" style="width:160px" required>
<button class="ok" name="action" value="approve">Approve as is</button>
<button class="save" name="action" value="correct">Save corrections</button>
<button class="no" name="action" value="reject">Reject</button>
<input type="text" name="comment" placeholder="Comment (required to reject)" style="width:260px"></div>
{% if fields %}<table><tr><th>Field</th><th>Value</th><th>Conf.</th><th>Source text</th></tr>
{% for f in fields %}<tr class="{{ 'bad' if f.flagged else ('low' if f.low else '') }}"><td>{{f.path}}</td>
<td><input type="text" name="f:{{f.path}}" value="{{f.value}}"></td><td>{{'%.2f' % f.conf}}</td>
<td class="src">{% if f.page %}p{{f.page}}: {% endif %}{{f.source or ''}}</td></tr>{% endfor %}</table>
{% else %}<p>No extraction. Reject the document or process it with another extractor.</p>{% endif %}
</form></div></div>"""

_AUDIT = """<h2>Audit log</h2><table><tr><th>Time (UTC)</th><th>Actor</th><th>Action</th><th>Document</th>
<th>Field</th><th>Old</th><th>New</th><th>Comment</th></tr>
{% for a in rows %}<tr><td>{{a.ts}}</td><td>{{a.actor}}</td><td>{{a.action}}</td>
<td><a href="/doc/{{a.doc_id}}">{{a.doc_id}}</a></td><td>{{a.path or ''}}</td><td>{{a.old_value or ''}}</td>
<td>{{a.new_value or ''}}</td><td>{{a.comment or ''}}</td></tr>{% endfor %}</table>"""


def _page(body: str) -> bytes:
    return _ENV.from_string(_BASE).render(body=body).encode()


def _rows(rows):
    out = []
    for r in rows:
        d = dict(r)
        d["reasons_list"] = json.loads(r["reasons"])
        out.append(d)
    return out


def _page_count(pdf_path: str) -> int:
    import pypdfium2 as pdfium

    return len(pdfium.PdfDocument(pdf_path))


def _page_png(pdf_path: str, number: int, scale: float = 1.6) -> bytes:
    import io

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_path)
    if not 1 <= number <= len(pdf):
        raise IndexError(number)
    buf = io.BytesIO()
    pdf[number - 1].render(scale=scale).to_pil().save(buf, "PNG")
    return buf.getvalue()


def make_handler(store: ReviewStore, threshold: float = 0.8):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the console quiet
            pass

        def _send(self, body: bytes, ctype="text/html; charset=utf-8", code=200):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _redirect(self, to: str):
            self.send_response(303)
            self.send_header("Location", to)
            self.end_headers()

        def do_GET(self):  # noqa: N802
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/":
                    body = _ENV.from_string(_QUEUE).render(title="Waiting for review", stats=store.stats(),
                                                           rows=_rows(store.queue()))
                    return self._send(_page(body))
                if path == "/all":
                    body = _ENV.from_string(_QUEUE).render(title="All documents", stats=store.stats(),
                                                           rows=_rows(store.all()))
                    return self._send(_page(body))
                if path == "/audit":
                    return self._send(_page(_ENV.from_string(_AUDIT).render(rows=store.audit())))
                if path.startswith("/page/"):
                    _, _, doc_id, name = path.split("/")
                    return self._send(_page_png(store.get(doc_id)["pdf_path"], int(name.split(".")[0])),
                                      "image/png")
                if path.startswith("/pdf/"):
                    row = store.get(path.split("/")[2])
                    return self._send(Path(row["pdf_path"]).read_bytes(), "application/pdf")
                if path.startswith("/doc/"):
                    return self._send(_page(self._doc(path.split("/")[2])))
            except (KeyError, ValueError, IndexError):
                return self._send(b"not found", "text/plain", 404)
            self._send(b"not found", "text/plain", 404)

        def _doc(self, doc_id: str) -> str:
            row = store.get(doc_id)
            ex = Extraction.model_validate_json(row["extraction"])
            lr = store.current_loss_run(doc_id)
            ev = {e.path: e for e in ex.evidence}
            flagged = {f["path"] for f in json.loads(row["failures"])}
            fields = []
            if lr is not None:
                for p, v in iter_fields(lr):
                    e = ev.get(p)
                    conf = e.confidence if e else 1.0
                    fields.append({"path": p, "value": str(v), "conf": conf, "low": conf < threshold,
                                   "flagged": p in flagged, "source": e.source_text if e else None,
                                   "page": e.page if e else None})
            return _ENV.from_string(_DOC).render(
                doc_id=doc_id, status=row["status"], layout=row["layout"], extractor=row["extractor"],
                tokens=(row["input_tokens"] or 0) + (row["output_tokens"] or 0), pages=_page_count(row["pdf_path"]),
                reasons=json.loads(row["reasons"]), fields=fields, reviewer=row["reviewed_by"] or "",
                live=validate(lr) if lr is not None else None)

        def do_POST(self):  # noqa: N802
            parts = urllib.parse.urlparse(self.path).path.strip("/").split("/")
            if len(parts) != 3 or parts[0] != "doc" or parts[2] != "submit":
                return self._send(b"not found", "text/plain", 404)
            doc_id = parts[1]
            length = int(self.headers.get("Content-Length", 0))
            form = urllib.parse.parse_qs(self.rfile.read(length).decode(), keep_blank_values=True)
            get = lambda k: (form.get(k) or [""])[0].strip()  # noqa: E731
            reviewer, action, comment = get("reviewer"), get("action"), get("comment") or None
            if not reviewer:
                return self._send(b"reviewer name is required", "text/plain", 400)
            try:
                if action == "approve":
                    store.approve(doc_id, reviewer, comment)
                elif action == "reject":
                    if not comment:
                        return self._send(b"a comment is required to reject", "text/plain", 400)
                    store.reject(doc_id, reviewer, comment)
                elif action == "correct":
                    lr = store.current_loss_run(doc_id)
                    current = {p: str(v) for p, v in iter_fields(lr)} if lr else {}
                    changed = 0
                    for key, vals in form.items():
                        if key.startswith("f:") and key[2:] in current and vals[0].strip() != current[key[2:]]:
                            store.correct(doc_id, key[2:], vals[0].strip(), reviewer, comment)
                            changed += 1
                    if not changed:
                        return self._send(b"no field was changed", "text/plain", 400)
                else:
                    return self._send(b"unknown action", "text/plain", 400)
            except (ValueError, KeyError) as e:
                return self._send(f"could not save: {e}".encode(), "text/plain", 400)
            self._redirect(f"/doc/{doc_id}")

    return Handler


def serve(store: ReviewStore, host: str = "127.0.0.1", port: int = 8765, threshold: float = 0.8):
    server = ThreadingHTTPServer((host, port), make_handler(store, threshold))
    print(f"Review UI on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
