## Strategy: `hybrid`

| Group | Docs | Field acc. % | Claim recall % | Docs fully correct % | Straight-through % | Silent errors % | Errors caught % | Avoidable reviews % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **All** | 80 | 100.0 | 100.0 | 100.0 | 67.5 | 0.0 | 100.0 | 1.2 |
| block | 15 | 100.0 | 100.0 | 100.0 | 60.0 | 0.0 | 100.0 | 0.0 |
| block (scanned) | 5 | 99.8 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 0.0 |
| ledger | 20 | 100.0 | 100.0 | 100.0 | 75.0 | 0.0 | 100.0 | 0.0 |
| table | 9 | 100.0 | 100.0 | 100.0 | 55.6 | 0.0 | 100.0 | 0.0 |
| table (scanned) | 6 | 100.0 | 100.0 | 100.0 | 66.7 | 0.0 | 100.0 | 0.0 |
| table_v2 | 2 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 0.0 |
| table_v2 (scanned) | 3 | 99.1 | 100.0 | 100.0 | 33.3 | 0.0 | 100.0 | 33.3 |
| wide | 20 | 100.0 | 100.0 | 100.0 | 65.0 | 0.0 | 100.0 | 0.0 |

LLM tokens: 121,998 in / 84,211 out. Average 6.46 s per document.

Lowest field accuracy: `claim.description` 99.4%, `carrier` 100.0%, `claim.claim_number` 100.0%, `claim.loss_date` 100.0%, `claim.paid_expense` 100.0%, `claim.paid_loss` 100.0%
