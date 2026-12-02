# FieldLedger
A runnable, local construction-finance marketplace prototype for reviewing a subcontractor invoice against a purchase order and its contract terms. An AP reviewer sees the submitted document, the source quote for each extracted field, retained and payable amounts in cents, and the decision history. Approval books gross spend against the PO. Settlement would be a separate integration.

## Try a draw review
From this directory with Python 3.10 or newer, run `python run.py`. In another terminal in the same directory:

```sh
python demo.py submit
```

Read the returned document and field evidence. The sample books against a $150,000 concrete PO. Its $48,000 gross invoice and 10% contractual retainage produce $4,800 retained and $43,200 payable. Copy the returned id and substitute it for DRAW_ID below.

```sh
python demo.py approve DRAW_ID "AP reviewer"
python demo.py show DRAW_ID
python demo.py feedback DRAW_ID "Show the remaining PO balance during review."
python pilot_report.py
```

For a rejection, use `python demo.py reject DRAW_ID "AP reviewer"` while the draw is in review. Exceptions include a reason. Submit corrected text under a new submission ID. Stop the services with Ctrl-C. Databases persist in data/ across launches.

## Services and integration contract
Each service runs as an independent process and owns a SQLite database. Send JSON objects via HTTP POST. Read individual records via GET at their creation paths.

| Service | Port | Creation path | Required JSON fields |
|---|---:|---|---|
| Contract terms | 8511 | /terms/{id} | vendor, bps (retainage basis points) |
| Purchase orders | 8512 | /po/{id} | contract (existing terms ID), cap (USD cents) |
| Invoicing and review | 8513 | /job/{id} | document (plain text) |

Contract records are immutable. A PO pins a specific terms ID. Invoice intake uses the job ID as the idempotency key. Reuse with different content returns a conflict. Review decisions use /job/{id}/approve and /job/{id}/reject with a reviewer string. Feedback uses /job/{id}/feedback with a note.

The invoice service persists queued work before replying. A single worker processes each eligible record asynchronously. The usual path is queued → review → booking → approved. Extraction or validation issues lead to exception. A reviewer can move a review to rejected. The booking activity serializes the remaining-balance check, invoice uniqueness check and insert in one PO transaction. Replaying the same booking after a lost response returns its prior success. Transient booking errors retry with capped backoff. The job and its event history change in one invoice transaction.

## Extraction and evaluation
The default parser supports labeled plain text. For an optional live model, install the OpenAI Python SDK (`python -m pip install openai`), set OPENAI_API_KEY, OPENAI_MODEL (a chat model supporting JSON object responses), and EXTRACTOR=openai before launching. This sends submitted document text to the configured provider. The adapter can propose fields only. The harness checks literal evidence and applies deterministic business rules. Literal matches alone do not establish that the model chose the correct amount or label. Inspect quotes before approval.

```sh
python evals.py
python integration.py
```

The eval runner emits expected and actual fields per case, accepts the same backend setting, and fails on any mismatch. Five synthetic fixtures cover alternate labels, missing fields, ambiguous totals and embedded instructions. The integration suite starts isolated services on ports 8611–8613. It exercises restarts, repeat requests, rounding, duplicate billing, the cumulative cap, vendor mismatch and human rejection. Set PORT_OFFSET to shift normal service ports. Set DATA_DIR to change the data location.

## Customer validation and weekly iteration
Start with a project accountant and a GC project manager. Ask each to review the same de-identified pay request in their existing process and in FieldLedger. Record time to a correct decision, any incorrect amount accepted, and where each person had to leave the workflow. Ask which source they used to distinguish current gross from previously billed and net due. Test identical invoices against a PO with only a partial balance remaining.

Each week, run pilot_report.py to review the last seven days of submissions, current outcomes, exception reasons, median time from intake to review availability, and feedback notes. Measure human task time separately during observation. Pick the most frequent costly issue, add a representative redacted fixture and expected outcome, change the workflow, then repeat the task with reviewers. Track repeated usage by participating team during the pilot. No customer study has been conducted.

## Deployment boundary
This is a single-machine, single-organization prototype with loopback-only APIs, a CLI review experience and one workflow worker. The reviewer string is a demo attribution field. Use synthetic documents locally. The build does not include tenant identity or authorization, bank transfers, change orders, OCR, a Temporal cluster, or an internal company eval integration. For a hosted pilot, add authenticated role-scoped access, document storage and access controls, a reviewer inbox, backups and retry monitoring. For multiple workers, migrate orchestration to Temporal or implement transactional claims with leases. Preserve the PO booking idempotency contract on that migration.
