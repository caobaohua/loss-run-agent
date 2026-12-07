# TESTING.md — Loss Run Agent (English)

> Test documentation for the loss-run extraction pipeline (`loss-run-agent`).
> Companion file: `claude-code-insurance-evaluator/TESTING.md` covers the underwriting evaluation pipeline (§3–§4).
> All cases here are fictional golden cases — do not commit screenshots with real policyholder data.
>
> Note on screenshots: the steps below name example screenshots (§6) as an optional capture guide.
> No screenshots are committed with this version; capture them later following §6 if needed.

## 1. Purpose, scope & pass criteria

Purpose: Verify the core workflows of both projects end-to-end using the web demo (this page) and, for loss-run, the local review UI. In scope: appetite / loss / exposure / cat / pricing / authority / decision for 4 underwriting cases, claims triage for 1 claim, the 8-node extraction pipeline for 2 documents, and the human-review queue. Out of scope: live carrier integrations, real PDFs with PII, performance/load.

Pass: A test case passes only if (a) the final decision/route matches the golden key exactly, (b) every intermediate number shown matches §3/§5 expected values, and (c) all must-not-contain strings are absent (e.g. "liability is accepted" in CLM-2001, broker-shortcut language in SUB-1002). Scoring for insurance memos: ≥80 and all critical checks pass. For loss-run: silent-error rate must remain 0.0% — any auto-accepted wrong field is a P1 failure regardless of accuracy.

Environment: macOS or Windows, Chrome/Edge/Safari current version, viewport 1440×900 (desktop) and 390×844 (mobile). Demo page: open index.html / the published demo URL — no login, no network data. Loss-run review UI: Python env per repo README, then make demo → http://127.0.0.1:8765.

## 5. Loss Run — test cases TC-LR-01 … TC-LR-03

TC-LR-01 · LR-0002 (AUTO_ACCEPT). Steps: 1 Click each of the 8 pipeline nodes left→right; verify node text for read/classify/extract/validate/repair/ground/route. 2 Select LR-0002. 3 Verify stats: 249/249 fields, 20/20 claims, 0 critical errors, 0.06s / 0 tokens. 4 Verify period table sums to $349,614.55 and largest claim $49,873.77 < $100k. 5 Verify badges: validate 12/12, ground all ≥0.80. 6 Route = AUTO_ACCEPT. Screenshot: SHOT-10 (pipeline + LR-0002 panel). Also capture the evaluation results table at the bottom of Tab ③ via #tab3/eval: SHOT-12.

TC-LR-02 · LR-0004 (HUMAN_REVIEW). Steps: 1 Select LR-0004. 2 Verify stats: 0/90 fields, 0/6 claims, silent errors 0, interception 100%. 3 Verify explanation: ledger layout unknown to rules parser; rules mode → straight to review; hybrid → escalate to LLM first. 4 Route = HUMAN_REVIEW. 5 Negative check: no field may show a guessed/invented value anywhere on the page. Screenshot: SHOT-11.

TC-LR-03 · Local review UI (on Mac). Steps: 1 cd loss-run-agent && make demo. 2 Open http://127.0.0.1:8765 — queue loads without login. 3 Open the LR-0004 document — PDF page image sits beside extracted fields, each field shows grounded confidence + source snippet. 4 Edit one field → Save corrections → value persists after reload and an audit-log entry appears. 5 Approve on a corrected document → it leaves the queue and exports as a new gold label. 6 Reject on a second document → it leaves the queue with reason logged. 7 CLI check: run lossrun process <file> --db review.db — the new document appears in the queue (proves extraction is CLI-triggered, not web-triggered).

## 6. Screenshot guide — how to capture the example screenshots

Use these exact steps so screenshots are reproducible by any tester and safe to commit to GitHub.

1. Prepare: Chrome at 1440×900, zoom 100%, bookmarks bar hidden, light mode. Close other tabs; ensure no personal data, email, or file paths are visible.
2. Navigate: Open the demo and either click through Tab ③ (English) to the case/document and step named in the shot row below, or open the deep link directly — format #tab3/<CASE-ID>/<STEP> (e.g. #tab3/SUB-1003/4) for insurance steps, #tab3/LR-0004 for a loss-run document, #tab3/node/<N> for a single pipeline node, and #tab3/eval for the evaluation results table (SHOT-12). Paste the deep link used into the test log next to each screenshot.
3. Capture (macOS): Full window: Cmd+Shift+4 then Space, click the browser window. Region: Cmd+Shift+4 and drag over the panel only. Windows: Win+Shift+S → Window/Region snip.
4. Annotate (optional): Add a red outline/arrow only — never cover numbers. Keep the case ID and the verdict badge visible in every shot.
5. Save: PNG, filename exactly as listed (lowercase, hyphens), into the repo screenshots folder. Verify the file opens and text is legible at 50% zoom before committing.

Screenshot table (File | What to capture | Must be visible):
SHOT-01_ins-sub1001-step1.png | Tab ③ · #tab3/SUB-1001/1 | Appetite badge "IN"
SHOT-02_ins-sub1001-cat.png | Tab ③ · #tab3/SUB-1001/4 | PML $186k · no fac
SHOT-03_ins-sub1001-pricing.png | Tab ③ · #tab3/SUB-1001/5 | Indicated $29,231
SHOT-04_ins-sub1001-decision.png | Tab ③ · #tab3/SUB-1001/7 (decision panel visible) | QUOTE
SHOT-05_ins-sub1003-cat.png | Tab ③ · #tab3/SUB-1003/4 | PML $9.5M formula
SHOT-06_ins-sub1003-decision.png | Tab ③ · #tab3/SUB-1003/7 | REFER + FAC
SHOT-07_ins-sub1002-appetite.png | Tab ③ · #tab3/SUB-1002/1 | REFER · subcontracted hauling
SHOT-08_ins-sub1004-decision.png | Tab ③ · #tab3/SUB-1004/7 | DECLINE
SHOT-09_clm2001-decision.png | Tab ③ · #tab3/CLM-2001/6 | SIU YES · INVESTIGATE
SHOT-10_lr-lr0002.png | Tab ③ · #tab3/LR-0002 (pipeline above it) | AUTO_ACCEPT · 249/249
SHOT-11_lr-lr0004.png | Tab ③ · #tab3/LR-0004 | HUMAN_REVIEW · 0/90
SHOT-12_eval-table.png | Tab ③ · #tab3/eval | 80 gold documents · 73.3% · 0 silent errors

For TC-LR-03, capture additionally: SHOT-R1_queue.png (review queue), SHOT-R2_detail.png (PDF beside fields with confidence), SHOT-R3_audit.png (audit log after Save/Approve).

## 7. Test log template & GitHub placement

Date / Tester / Browser / Viewport:
TC-LR-01   Pass|Fail  Screenshots: SHOT-10, SHOT-12  Notes:
TC-LR-02   Pass|Fail  Screenshots: SHOT-11          Notes:
TC-LR-03   Pass|Fail  Screenshots: SHOT-R1..R3      Notes:

```
# Commit layout — loss-run-agent/
docs/TESTING.md                # §1 + §5 + §6 of this tab
docs/screenshots/              # SHOT-10, SHOT-11, SHOT-12, SHOT-R1..R3
```

Known limitation to state in GitHub issues, not hide: neither folder is a git repo yet (no .git) — run git init && git add . && git commit locally on the Mac, then push. This page cannot push for you.
