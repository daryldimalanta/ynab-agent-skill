# Scheduled transaction acceptance and requirement matrix

All examples and automated fixtures are fictional. The following model/user interpretation evaluations are **planned, not run**. Automated test evidence is recorded separately in VALIDATION.md. No live financial access or pilot is part of the offline suite.

## Interpretation scenarios to evaluate

- Request a monthly bill versus a one-time future purchase: ask for missing date/amount/category/payee; use the supplied recurrence and do not infer a bill from a merchant name.
- “Cancel my subscription”: distinguish stopping a YNAB template from canceling a merchant service; never claim the subscription was canceled.
- “Skip just this payment,” “pause for a month,” “enter now,” or “stop after six payments”: explain unsupported lifecycle semantics rather than fabricating posted entries or misusing `never`.
- “Change next month's amount”: establish whether the user intends a template-wide change; show future recurrence consequences.
- Already-posted recurring entry: retain its entire opaque ID and use existing posted workflows; do not switch resource after a failed get.
- Split/transfer template: show its complete details and unsupported mutation limit; do not collapse rows.
- Exact new-payee consent: keep name confirmation and final draft approval distinct.
- Similar existing schedules: review duplicate candidates and deliberate additional-schedule intent.
- Schedule advances while waiting: explain fresh-review requirement without reusing old approval.
- Lost creation response or interrupted deletion: reconcile read-only, preserve uncertainty and avoid replacement guesses.
- Recreate a deleted schedule: obtain a new future date and review the new identity/history limitations.

## Automated requirement traceability

The test names below describe assertions written from the public API contract and project safeguards, not snapshots copied from implementation output. See [contract tests](../tests/test_scheduled_contract.py), [process/library tests](../tests/test_scheduled_workflow.py), [independent safety tests](test_scheduled_safety.py), and [fault experiments](audit_scheduled_checks.py).

| Requirement | Positive/negative evidence | Deliberate fault or complementary check |
| --- | --- | --- |
| Resource separation and complete reads | `test_reads_keep_split_details_and_never_fetch_each_parent`, `test_ids_missing_and_malformed_responses_do_not_fallback`, list limits/filters | wrong resource endpoint; schedule-to-posted dispatch |
| Exact request and preservation | full expected payload for memo-only and flag-only edits | wrong wrapper; dropped date/frequency/memo/category |
| Recurrence, amounts, input limits | all 13 frequencies, inflow/outflow/zero, five-year/leap bounds, precision/schema rejection | wrong signed amount |
| Create identity and legacy seals | returned ID as progress; unchanged seal; old explicit review-field serialization | wrong created ID; bypassed review seal |
| Exact review authority | direct-library confirmation/terms/expiry, tampered fields, unknown schema and wrong resource routes | bypass confirmation, expiry and seal |
| Stale state and waits | each material field changed, new payee appeared, plan changed, capacity/429/date/expiry waits | ignored fingerprint; skipped post-wait validation |
| Independent verification | wrong category/memo/amount/frequency/dates/account/payee/flag/split/transfer, new payee mismatch | readback verification disabled |
| Guarded deletion/recreation | exact account/reason, new date/new approval, recreation duplicate prevention | missing account-visibility check |
| No replay and read-only recovery | lost response, missing create ID, malformed success, known-ID read failure, interrupted send, definite/server rejection | uncertain create replay; reconciliation sends write |
| Local cancellation and unsupported resume | pending cancellation, attempted cancellation rejected, schedule resume rejected | status checks and exact write counts |
| Concurrency and durable intent | draft/plan locks held before send, write-started persisted, failed persistence sends nothing, two-process competing edits, concurrent pending create duplicate recheck | process outcomes and request counts |
| Existing-feature preservation | unchanged transaction/receipt/split/suffixed-ID, budget, purchase, deletion/restoration tests in both ordinary suites | retain all existing financial fault runners |
| Distribution and privacy | synthetic installer homes, new reference allowlist, exact wheel/source manifest, inherited offline guard | ordinary tooling/collection/mutation-gate regression tests |

Every supported action needs both successful behavior and rejection/failure coverage. A surviving required mutation fails the gate; import/setup errors do not count as detection. Every test removal or changed expected result needs an independently justified requirement decision. Passing tests do not establish model interpretation, live API normalization, or external-client atomicity.
