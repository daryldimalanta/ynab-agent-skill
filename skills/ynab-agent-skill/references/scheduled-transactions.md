# Scheduled transaction lifecycle

Requires CLI 0.11.0. A scheduled template describes future transactions. It does not prove a bank payment occurred, pay a bill, or cancel a merchant subscription. The CLI runs on demand; YNAB generates occurrences.

## Inspect the exact resource

```ynab
scheduled-transactions list
scheduled-transactions list --account ACCOUNT --since YYYY-MM-DD --until YYYY-MM-DD --limit 10
scheduled-transactions get SCHEDULE_ID
```

List filters use the inclusive next date (`date_next`), not every projected recurrence. Output includes `candidate_count` and `truncated`; remove the limit for a complete report. List/get retain split details and transfer metadata. A failed response is a completeness gap. Do not silently retry a schedule lookup against posted transactions.

Use the returned full schedule ID. Preserve opaque posted transaction IDs, including recurring suffixes, in existing `transactions` commands. A suffix, equal amount or similar payee cannot establish a template-to-occurrence association.

## Prepare a local draft

Create only when explicitly requested. Check applicable [preference workflow guidance](preferences.md) and resolve the exact account, category and payee; never invent missing recurrence or date instructions. Require a future ISO date in UTC, at most five calendar years ahead. The February 29 upper bound clamps to February 28 in a non-leap fifth year. Today and past dates are rejected and the date is checked again after rate waits.

```ynab
scheduled-transactions draft-create --account ACCOUNT --date YYYY-MM-DD --frequency monthly --outflow AMOUNT --category CATEGORY --payee PAYEE
scheduled-transactions draft-update SCHEDULE_ID --memo "Reviewed future-template memo"
scheduled-transactions draft-update SCHEDULE_ID --date YYYY-MM-DD --frequency yearly
scheduled-transactions draft-delete SCHEDULE_ID --account ACCOUNT --reason "Reviewed reason for ending future entries"
```

Creation requires an explicit amount, frequency, account, date, category choice (`--category` or `--uncategorized`) and payee choice (`--payee`, `--new-payee`, or `--no-payee`). Use `--inflow` for income. Explicit zero amounts support placeholders; currency precision remains enforced. New payee names require prior exact-name consent, have a 200-character schedule API limit, and remain subject to full draft approval. Missing-payee consent alone is not approval to write the schedule.

Update only the explicitly requested fields. `--uncategorized`, `--no-payee`, `--clear-memo`, and `--clear-flag` explicitly clear their fields. `--flag` accepts red, orange, yellow, green, blue, or purple. Every complete memo must fit 500 characters; follow the shared memo reference. Amount/date/frequency changes are changes to the template and future recurrence, not just one already-posted entry.

Supported frequencies are `never` (one occurrence), `daily`, `weekly`, `everyOtherWeek`, `twiceAMonth`, `every4Weeks`, `monthly`, `everyOtherMonth`, `every3Months`, `every4Months`, `twiceAYear`, `yearly`, and `everyOtherYear`. Never interpret `never` as pause. The CLI does not calculate subsequent recurrence dates; re-read YNAB's `date_next`.

Existing split and transfer schedules are readable but cannot be created, updated or deleted by this release. Do not flatten a split or substitute receipt/purchase workflows. Dedicated pause/resume, skip-once, enter-now, end-date/count and occurrence-association operations are unsupported. Explain the limitation and use native YNAB guidance where applicable; do not manufacture posted transactions to simulate these actions.

Possible duplicate templates block creation. Show the candidates and resolve the intent. If the user deliberately requests another similar schedule, a fresh draft may include `--duplicate-reason "EXACT REVIEWED REASON"`. The concrete review includes candidate IDs and the reason. Changed candidates invalidate that review; an unresolved local creation blocks new creation even with a duplicate reason. Different dates/frequencies alone do not prove entries are unrelated.

## Review, apply and verify

Show the exact plan, target schedule, account, first/next dates, frequency, signed amount, payee/category, full memo, flag, proposed result, deletion reason and duplicate/recreation intent. Drafting writes only local protected state.

```ynab
drafts show DRAFT_ID
drafts apply DRAFT_ID --confirm DRAFT_ID
drafts reconcile DRAFT_ID
```

Apply only after explicit approval of that exact unchanged draft. Drafts expire after 24 hours. The library enforces terms, seals, status, exact confirmation, selected plan, draft/plan locks, fresh state and post-wait checks. An advanced next date requires fresh review. The CLI confirmation is an operator assertion, not authenticated proof of human consent.

Application persists write-started before sending and verifies with an independent GET. Updates submit all supported fields, preserving the reviewed first date and all untouched values while checking the requested next date. The API specification does not fully establish date-edit/cadence normalization; a different first/next date is a verification conflict. Synthetic tests do not prove native API date-edit behavior.

Deletion affects the future template only. A tombstone or absence counts only with independent visibility of the reviewed account. The retained sealed draft and private audit support review/recreation; no posted transaction restoration or cascade is implied. Absence does not establish which client deleted it.

## Interruption and recovery

Reconcile an attempted or uncertain write before any further action. Reconciliation makes API reads only and updates local progress. Known targets permit exact comparison. A lost new-payee assignment response can recover identity from the exact known schedule and an independent unique payee lookup. A creation with no known schedule ID stays unresolved; do not guess from amount/date/payee, resubmit creation, or bypass it with a duplicate reason. No automatic adoption command is provided in this release.

The API supplies no scheduled import/idempotency key. Local locks serialize cooperating schedule writers in one state directory, but cannot lock other clients or promise exactly-once creation. A failed readback does not authorize replay. `drafts resume` is unsupported for schedule drafts; existing receipt and purchase resume behavior retains its own rules.

A pending draft without a possible write can be canceled locally:

```ynab
scheduled-transactions cancel-draft DRAFT_ID
```

Cancellation does not alter YNAB and cannot clear an uncertain attempt. To recreate an eligible verified deletion, explicitly request a new future date and prepare a new creation draft:

```ynab
scheduled-transactions draft-recreate DELETION_DRAFT_ID --date YYYY-MM-DD
```

Recreation gets fresh duplicate checks and approval, creates a new ID, and cannot restore old occurrences, import links or reconciliation history. The same deletion cannot be recreated again while a prior recreation is pending, uncertain or applied. Intentional additional schedules use ordinary fresh creation review.

Old drafts retain their original seals and recovery paths. Older software cannot execute schedule operations; rollback is not a recovery action for an uncertain write. Preserve drafts/audits and restore a compatible CLI before reconciling.
