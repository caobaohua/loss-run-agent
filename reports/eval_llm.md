## Strategy: `llm`

| Group | Docs | Field acc. % | Claim recall % | Docs fully correct % | Straight-through % | Silent errors % | Errors caught % | Avoidable reviews % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **All** | 80 | 100.0 | 100.0 | 100.0 | 66.2 | 0.0 | 100.0 | 2.5 |
| block | 15 | 100.0 | 100.0 | 100.0 | 60.0 | 0.0 | 100.0 | 0.0 |
| block (scanned) | 5 | 100.0 | 100.0 | 100.0 | 80.0 | 0.0 | 100.0 | 20.0 |
| ledger | 20 | 100.0 | 100.0 | 100.0 | 75.0 | 0.0 | 100.0 | 0.0 |
| table | 9 | 100.0 | 100.0 | 100.0 | 55.6 | 0.0 | 100.0 | 0.0 |
| table (scanned) | 6 | 100.0 | 100.0 | 100.0 | 66.7 | 0.0 | 100.0 | 0.0 |
| table_v2 | 2 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 0.0 |
| table_v2 (scanned) | 3 | 99.4 | 100.0 | 100.0 | 33.3 | 0.0 | 100.0 | 33.3 |
| wide | 20 | 100.0 | 100.0 | 100.0 | 65.0 | 0.0 | 100.0 | 0.0 |

LLM tokens: 251,852 in / 164,542 out. Average 12.04 s per document.

Lowest field accuracy: `claim.description` 99.7%, `carrier` 100.0%, `claim.claim_number` 100.0%, `claim.loss_date` 100.0%, `claim.paid_expense` 100.0%, `claim.paid_loss` 100.0%
