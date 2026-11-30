# Category creation acceptance and requirement matrix

All examples and automated fixtures are fictional. The following model/user interpretation evaluations are **planned, not run**. Automated test evidence is recorded separately in [VALIDATION.md](../VALIDATION.md). No live financial access or pilot is part of the offline suite.

## Interpretation scenarios to evaluate

- Ambiguous parent group name: refuse guessing or falling back, list matching eligible groups with UUIDs, and request `--group-id`.
- Missing or ineligible group (`Credit Card Payments`, `Internal Master Category`, `Hidden Categories`, hidden/deleted/internal groups): refuse group creation or fallback and explain why the group cannot accept new categories.
- Existing active or hidden equivalent child in the selected group: report the existing category distinctly from a workflow-created category and refuse duplicate creation.
- Exact spelling/Unicode/punctuation preservation: keep user-supplied spelling intact while rejecting leading/trailing whitespace or control characters.
- Multi-category creation request: prepare separate drafts, review the exact plan, parent group name/UUID, and new category name for each, and recover partial batches independently without replaying succeeded items.
- Interrupted or uncertain write: never replay `POST`; run `drafts reconcile DRAFT_ID` read-only and distinguish ID-verified presence from candidate-only unresolved authorship.

## Automated requirement traceability

The test names below describe assertions written from the public API contract and project safeguards, not snapshots copied from implementation output. See [contract tests](../tests/test_category_creation.py), [safety tests](test_category_creation_safety.py), and [fault experiments](audit_category_creation_checks.py).

| Requirement | Positive/negative evidence | Deliberate fault or complementary check |
| --- | --- | --- |
| Bare `categories` compatibility and parser guards | `test_bare_categories_golden_contract_and_parser_rejections` | Selector mutual exclusion, blank/whitespace/control rejection, frozen prior-version seal |
| Empty parent, exact disambiguation, and system-group exclusion | `test_parent_group_selection_empty_group_and_eligibility` | `substitute_wrong_parent_id` |
| Active/hidden NFC+casefold collisions, tombstones, cross-group siblings | `test_duplicate_collision_tombstone_and_cross_group_rules` | `skip_duplicate_check` |
| Minimal POST payload, exact spelling, review contract, and seals | `test_happy_path_cli_preserves_spelling_and_separates_seal_from_result_id`, `test_legacy_pending_draft_loads_and_dispatches_unchanged` | `extra_fields_in_post_body`, `bypass_review_seal` |
| Multi-category independence and dual-host installer/CLI parity | `test_multi_category_batch_and_second_host_resume_independence`, `test_dual_host_installer_parity_and_synthetic_cli_execution` | Synthetic home preference preservation and configured launcher execution |
| Confirmation, terms, expiry, and cross-workflow isolation | `test_confirmation_terms_expiry_and_cross_workflow_guards_precede_client`, `test_tampered_seal_and_unknown_schema_fail_before_api`, `test_cli_tampered_seal_stops_every_request` | `bypass_confirmation`, `bypass_expiry`, `bypass_review_seal` |
| Readback verification and no-replay on mismatch | `test_readback_mismatches_block_verification_and_never_replay` | `trust_post_without_readback`, `dispatch_verified_draft_twice` |
| Stale state and capacity/429 wait revalidation | `test_stale_state_and_429_wait_revalidation_stop_writes` | `skip_post_wait_revalidation` |
| Crash boundaries, durable destination block, and read-only reconcile | `test_definitive_rejections_vs_uncertain_outcomes_and_crash_boundaries`, `test_durable_destination_block_after_dropped_commit_and_empty_preflight`, `test_known_id_failed_readback_and_unknown_id_reconcile`, `test_restart_from_every_durable_checkpoint_boundary` | `replay_uncertain_write`, `skip_durable_destination_block`, `reconcile_sends_write` |
| Cross-process serialization and privacy canaries | `test_lock_ordering_and_cross_process_serialization`, `test_synthetic_privacy_canaries_never_leak_in_errors_or_state` | `category-plan` lock ordering & canary leak checks |

Every supported action needs both successful behavior and rejection/failure coverage. A surviving required mutation fails the gate; import/setup errors do not count as detection. Passing offline tests do not establish model interpretation quality, native host discovery, or external-client atomicity.
