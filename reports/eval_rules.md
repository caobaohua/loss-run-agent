## Strategy: `rules`

| Group | Docs | Field acc. % | Claim recall % | Docs fully correct % | Straight-through % | Silent errors % | Errors caught % | Avoidable reviews % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **All** | 80 | 73.3 | 74.5 | 63.8 | 40.0 | 0.0 | 100.0 | 0.0 |
| block | 15 | 100.0 | 100.0 | 100.0 | 60.0 | 0.0 | 100.0 | 0.0 |
| block (scanned) | 5 | 95.7 | 95.3 | 60.0 | 60.0 | 0.0 | 100.0 | 0.0 |
| ledger | 20 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 100.0 | 0.0 |
| table | 9 | 100.0 | 100.0 | 100.0 | 55.6 | 0.0 | 100.0 | 0.0 |
| table (scanned) | 6 | 76.4 | 74.5 | 66.7 | 33.3 | 0.0 | 100.0 | 0.0 |
| table_v2 | 2 | 85.7 | 100.0 | 0.0 | 0.0 | 0.0 | 100.0 | 0.0 |
| table_v2 (scanned) | 3 | 80.1 | 92.0 | 0.0 | 0.0 | 0.0 | 100.0 | 0.0 |
| wide | 20 | 100.0 | 100.0 | 100.0 | 65.0 | 0.0 | 100.0 | 0.0 |

LLM tokens: 0 in / 0 out. Average 0.26 s per document.

Lowest field accuracy: `claim.paid_expense` 69.1%, `claim.paid_loss` 69.1%, `period.claim_count` 72.0%, `period.total_incurred` 72.0%, `period.effective_date` 72.3%, `period.expiration_date` 72.3%
