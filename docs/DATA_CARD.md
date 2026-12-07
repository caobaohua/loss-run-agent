# Data card: synthetic loss-run evaluation set

**Location:** `data/eval/` (PDFs in `pdfs/`, gold labels in `gold/`, index in `manifest.json`)
**Regenerate:** `lossrun generate --out data/eval --n 80 --seed 7` (deterministic)

## Contents

| | |
|---|---|
| Documents | 80 loss runs, 1–2 pages each |
| Claims | 721 |
| Policy terms | 318 in total, 3–5 annual terms per document, including terms with no losses |
| Lines of business | Commercial Auto, General Liability, Workers Compensation, Commercial Property |
| Scanned (image-only) | 14 documents, rasterized at 200 dpi with slight rotation, blur and speckle noise |

## Carriers and layouts (all fictional)

| Carrier | Layout | Docs | Notes |
|---|---|---:|---|
| Blue Heron Casualty Company | `table` | 15 | One row per claim, US dates, `$` amounts, wrapped descriptions |
| Blue Heron Casualty Company | `table_v2` | 5 | 2026 format: "Paid Exp." and "Paid Loss" columns swapped |
| Granite Ridge Mutual Insurance | `block` | 20 | One labeled block per claim, ISO dates |
| Lakeshore Specialty Insurance Co. | `wide` | 20 | Status codes O/C/R, `DD-Mon-YYYY` dates, recoveries in parentheses, no report dates |
| Copperline Indemnity Corp. | `ledger` | 20 | **No rules written for it**: tests generalization to an unseen layout |

## Realism built in

* Claim severity is log-normal; 21 claims (about 3%) are large losses of $100,000 or more.
* Open-claim probability depends on claim age; closed claims carry no reserve.
* Subrogation and salvage recoveries on auto and property claims.
* 15 policy terms (about 5%) print a total that does not match their claims. Gold keeps the printed value, so the right behavior is to send the document to a person, not to "correct" it.

## Gold labels

Gold labels are the values as printed (`schemas.LossRun`). `report_date` is null when the layout does not print it.

## Not included

No real carriers, insureds, claimants, people or policy data. Names are drawn from generic word lists. Any resemblance to a real business is coincidental.
