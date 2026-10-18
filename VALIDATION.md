# Validation

## Legacy purchase observation compatibility — 2026-10-18 (UTC)

Version remains **0.10.0**, base `7e8be193fc3418661f43b6d881d51232a7ebeb3a` plus the reviewed fix, two regression tests and documentation corrections. Purchase batch shape preflight now checks create/update steps only. Read-only observation snapshots of existing single-category splits no longer block supported fresh-host finalization; their exact state is still verified before later writes. New single-category split intent remains rejected. No sealed intent, stored representation, financial approval rules or skill instructions changed.

Two fictional HTTP regressions reproduced the compatibility defect before the fix (one error and one assertion failure at the overbroad shape check), then passed. They cover fresh-host finalization preserving linked legacy split rows while updating only the native remainder's parent memo, and a changed observed split memo preventing every subsequent write. The existing obsolete pending purchase split rejection case also passed. No existing assertion was weakened.

`python3 -B -m tools.quality full` completed with exit 0: consistency, **342 core tests, 50 safety tests and all 41 targeted faults across six mutation runners** passed, with no ordinary failures, errors or skips. Fault controls passed; every required fault was detected without setup errors. Structured report: `tmp/quality/20261018T052951053450Z.json`. Exact source SHA-256: `96a5ae2f9dccfd79203d3b747f4664a6123163e1517c2f1e9d93c68bba28e4d5`. The report revision identifies the base; the digest identifies the final source including these edits, excluding designated generated reports. Runtime: **Python 3.12.15**, Darwin **25.6.0**, **arm64**. `python3 -B -m tools.dev_checks` passed correctness lint, formatting for 14 owned files and strict typing for five modules. Diff whitespace passed.

The earlier full gate at `7e8be19` was independently checked and passed on digest `8152e487f5eda4956c38baed7e60aaf769d3da9134ab31c4253eb007fe469b10` (340 core, 50 safety, 41 faults; `tmp/quality/20261018T051359344906Z.json`). This supersedes the then-current full-report limitation recorded in the historical memo-guidance entry below. The new regressions expose a gap in that earlier coverage.

The current architecture's stale item-count shape rule and README's obsolete 36-fault summary were corrected. Selected source/diff review found only generic documentation and fictional tests; no personal financial or private coordination context was introduced. This is a scoped review, not a full Git-history privacy audit. Both hosts' eight public skill files match unchanged canonical skill bytes; no reinstall was needed. Model interpretation, semantic memo condensation and live-service behavior remain untested. No live financial, credential or external-service operation or publication was performed.

## Memo condensation guidance — 2026-10-18 (UTC)

CLI/runtime version remains **0.10.0**, base `1aeccd35a590484ee874b5af37d3879f17472d9f` plus instruction/documentation changes. The skill now requires a proposed condensed version with an exact character count whenever a generated parent or category split memo exceeds 500 characters. Each memo is checked independently for regular and multi-category transactions. The final candidate is part of the concrete draft review; essential monetary/purpose/ownership details and structured purchase recovery fields must be preserved. Unresolvable overflow remains blocked for focused clarification. Runtime validation, sealed approval and recovery behavior are unchanged.

Source/manifest/relative-link/documented-command consistency passed, along with Skill Creator metadata validation and diff whitespace. **19 existing synthetic checks passed** with exit 0: all 15 single-category receipt regressions plus purchase overflow, compact quantity/context recovery, overlong split memo and parent-marker overflow boundaries. These validate the unchanged constraints; they do not establish model interpretation quality or automatic semantic condensation. Generic receipt and purchase interpretation acceptance scenarios were expanded and remain unexecuted.

Exact changed source SHA-256: `8152e487f5eda4956c38baed7e60aaf769d3da9134ab31c4253eb007fe469b10` (designated generated reports excluded). The prior full result below passed 340 core/50 safety/41 faults on digest `2ad4a2c4872317de339d4986d305ea08e67cc16bdd96266004cafe1c3e93dacb`; that report predates these guidance bytes and is not a current full-source report. The financial suites/mutations were not rerun for this instruction-only follow-up; implementation and test files are unchanged. No live account, credential, financial operation or remote publication was performed. Review found only generic guidance and fictional acceptance scenarios in the selected change; private coordination and installation preferences remain outside source.

## Single-category transactions — 2026-10-18 (UTC)

Version **0.10.0**, base `057811305318755a5557208909e694939486bd89` plus the regular receipt/purchase categorization change. Supported runtime remains Python 3.12 on macOS; verified with **Python 3.12.15**, Darwin `25.6.0` / `arm64`. One distinct resolved category now produces a regular transaction, regardless of item/allocation count. Multiple categories retain splits. Receipt drafts use the same validation, sealed review, unapproved categorization/readback and separate approval/recovery boundary. Regular purchase memos preserve complete recoverable item context, with overflow rejected rather than truncated or split by item count.

`python3 -B -m tools.quality full` passed with exit 0: source/manifest/documented-command consistency, **340 core tests, 50 safety tests and all 41 targeted faults across six mutation runners**, with no ordinary failures, errors or skips. Each fault has a passing control, exercised injection and assertion detection without setup errors. Local structured report: `tmp/quality/20261018T045431187682Z.json`. Exact source SHA-256: `2ad4a2c4872317de339d4986d305ea08e67cc16bdd96266004cafe1c3e93dacb`; the digest includes new source/tests and excludes only designated generated reports/build artifacts. The report revision identifies the unchanged base; the digest identifies the complete changed source.

The pre-change baseline passed **312 core, 50 safety and 36 faults** at source digest `35e7f2366b5bff761a5c5985fcdf69c58539f5d0651b9828384f223b0b3e6c88` (`tmp/quality/20261018T044001949453Z.json`). Twenty-eight new regression cases cover regular routing and exact HTTP payloads; category aliases; multiple same-category items; refunds; exact memo preserve/clear/length behavior; readback mismatches and approval blocking; seals, expiry and changed state; lost responses and approval recovery; same-category purchase estimates/captures/remainders; compact memo quantities/optional context/malformed inputs; fresh-host recovery/adoption; and older reviewed drafts. Two cases specifically exercise unchanged and changed-state regular receipts through simulated 429 waits. Six existing single-category memo scenarios now assert regular transaction payload/readback while retaining exact text, category, total and approval checks. The existing 50-row purchase regression now uses multiple fictional categories; new coverage rejects same-category memo overflow, and the separate 50-capture conservation case remains.

The five new faults force receipt/purchase single-category splits, omit regular parent-category verification, omit unexpected-split verification, or allow obsolete pending split writes. Existing 36 faults were detected again. Older pending categorization drafts requesting single-category splits require fresh review. Uncertain writes still reconcile against their original sealed payload; existing approval-only drafts/resume preserve already-written splits without reapplying categorization. No stored review-digest fields or private state paths were migrated.

`python3 -B -m tools.dev_checks` passed correctness lint, formatting checks for **14 owned files**, and strict typing for **five modules**. Offline lock verification passed without dependency changes. Cached offline isolated wheel build and `tools.check_wheel` passed for all **22 allowlisted members**, including exact package/README/license/version/entry-point bytes and runtime metadata. Skill Creator metadata validation passed with cached isolated PyYAML. CLI version `0.10.0`, new command help and diff whitespace passed.

The scoped current-source/selected-diff privacy review found no personal financial context, private household defaults, private coordination content, personal local paths, personal email addresses or credential material introduced by this change. Intentional attribution and existing public identity remain. The exact wheel contains only allowlisted public artifacts. This review does not re-audit all historical Git objects or establish detection of arbitrary future secrets.

These results are synthetic offline validation. Model interpretation acceptance cases and live YNAB behavior were not exercised; tests do not prove OCR, native host discovery, external-client race prevention or a live split-row limit. Complete required memo context must fit 500 characters. No live account, credential or financial operation or remote publication was performed.

## Online purchase estimates and settlement — 2026-10-12

Version **0.9.0**, base `0cae1f9` plus uncommitted purchase implementation/tests/documentation. Supported runtime remains Python 3.12 on macOS (`>=3.12,<3.13`); verified on **Python 3.12.15**, Darwin `25.6.0` / `arm64`. The shared skill and CLI add itemized online order estimates, posted-charge allocation, guarded remainder recreation/retirement, native-match parent memo finalization, portable memo recovery, explicit adoption and durable interrupted-batch resolution.

`TMPDIR=/private/tmp PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B -m tools.quality full` passed with exit 0: source/manifest/documented-command consistency, **312 core tests, 50 safety tests and all 36 targeted faults across five mutation runners**. No ordinary failures, errors or skips; each mutation runner has a passing control. Local structured report: `tmp/quality/20261012T093929923780Z.json`; exact source SHA-256: `35e7f2366b5bff761a5c5985fcdf69c58539f5d0651b9828384f223b0b3e6c88` (generated reports excluded). Its report revision identifies the unchanged base; the digest identifies the complete uncommitted source, including seven new files.

Fifty-four new synthetic purchase cases exercise the actual HTTP serializer with an independent fictional endpoint model, including immutable existing split rows. Coverage includes initial/partial/sequential settlement, correct native matching, 50 item rows and 50 captures, quantities/precision/conservation, equal-price ambiguity, bounded searches/backorders, month/category activity deltas, supported tenders, unresolved/overflow evidence, competing charges and exclusions, protected/changed estimates, preserved actual metadata/context, terms/confirmation/expiry/seals/locks, request-intent persistence, rate-wait revalidation, lost create/delete responses, no replay, fresh reviewed resolution without duplicate remainder, ledger-free adoption/finalization, interrupted-adoption readback, malformed private state and fresh-host marker/context preservation. One additional full-gate test requires the purchase fault runner; existing gate rejection cases now exercise it too. No financial safety assertion was removed or weakened.

The eight purchase-specific faults break separate-charge context, equal-price ambiguity, total conservation, posting recognition, child authority, in-flight ownership, readback and review seals. Every injected fault was exercised and caught by assertion failures with zero setup errors. The existing 28 financial faults were caught again on the same source.

`tools.dev_checks` passed correctness lint across source roots, formatting for 12 explicitly owned files, and strict typing for five modules (transaction execution/errors plus three purchase modules). `uv lock --check --offline` passed. Cached isolated wheel build and exact artifact check passed: **22 allowlisted members**, matching package source/README/license bytes, version, entry points and supported-runtime metadata. Skill Creator validation passed with isolated cached PyYAML; runtime remains standard-library-only. CLI version 0.9.0 verified; diff whitespace passed.

The scoped privacy review covered all **77 current public source/report files** and the exact wheel, with no personal workspace, household category/spending context, private memo default, email or credential-shape findings. New examples are explicitly fictional. Intentional copyright attribution remains; Git history was unchanged from the previously audited published base. This is not a claim that arbitrary future files or all possible secrets are detectable by pattern scanning.

The canonical shared Codex/Antigravity skill reference and eight-file installer allowlist are updated in source. **Host installations were not refreshed, and these changes were not committed or published.** No real YNAB, credential, receipt or account operation was performed. [Purchase interpretation acceptance cases](validation/PURCHASE_ACCEPTANCE_CASES.md) are an unexecuted evaluation plan. Native discovery, screenshot/model interpretation, live API matching and live 50-row capacity remain unverified; the application bound is not an API-limit claim. External-client races and interrupted temporary duplicates remain documented limits; mixed tenders, refunds/cancellations, revised allocations and cross-order captures require separate review.

## Current documentation: deletion and restoration corrections — 2026-10-12

Version `0.8.0`; base `81af044` plus documentation-only changes in `ARCHITECTURE.md`, `README.md` and this report. The architecture now includes DELETE transport, guarded removal/recreation side effects, protected-state review, private history and restoration limits. README clarifies the shared history location, path-only command output and retained sealed-draft requirement for recreation.

The offline documentation consistency check passed with exit 0: source-manifest completeness, relative documentation links and designated CLI examples checked against the parser, with network/credential/private-state access blocked by the existing offline guard. Diff whitespace passed. Current distribution source SHA-256: `c35ebc3c4eba6351c953a3b75045d6f3f3083f16c409e7aef0b703598cd6c9d6` (reports excluded). Runtime, tests, installed skill files and schemas are unchanged. The full quality report `tmp/quality/20261012T072819462327Z.json` passed 257 core tests, 50 safety tests and all 28 existing targeted mutation faults on Python 3.12.15 before this documentation edit, at source digest `168d2857dcdb186438fb39e1ff3a1fd72338b1f6c9af0d6077b9bc2ca10a671f`. Its automated full-report identity therefore predates these documentation bytes; the financial suites were not rerun for this prose-only correction. The mutation set is the existing four runners, not a new deletion-specific mutation set.

No runtime behavior, live financial operation, installation or publication is part of this documentation correction. Historical results below are retained with their original provenance.

## Historical source: guarded transaction deletion and restoration — 2026-10-12

Version `0.8.0`; base `dc21983` plus guarded transaction deletion, sealed deletion drafts, protected-state enforcement, readback verification, audit history, and manual restoration drafts. Supported runtime: **Python 3.12 on macOS**, with package requirement `>=3.12,<3.13`. Verified interpreter: **Python 3.12.15**, Darwin `25.6.0` / `arm64`.

`TMPDIR=/private/tmp PYTHONDONTWRITEBYTECODE=1 env python3 -B -m tools.quality full` completed with exit 0: source consistency, **257 core tests, 50 safety tests, all 28 targeted mutation faults detected with passing controls**; zero failures, errors, or skips. Local report: `tmp/quality/20261012T052740614483Z.json`; source SHA-256: `168d2857dcdb186438fb39e1ff3a1fd72338b1f6c9af0d6077b9bc2ca10a671f`. Thirteen core cases were added covering fingerprinting, eligibility validation, protected states (imported, matched, cleared, reconciled, transfers), `--confirm-protected`, sealed deletion drafts, post-delete readback 404/deleted verification, uncertain deletion reconciliation, manual restoration drafts, duplicate restoration prevention, and split restoration.

`PYTHONDONTWRITEBYTECODE=1 python3 -B -m tools.dev_checks` passed correctness lint across Python source roots, formatting checks for seven owned modules, and strict typing.

Canonical skill guidance and README were updated in source to document `transactions draft-delete`, `drafts apply`, and `transactions draft-restore-deletion`. Native host discovery, model interpretation evaluations and live financial pilots remain unrun. No live account, credential, financial operation, or publication was performed.

## Historical source: Python 3.12 support policy — 2026-10-11

Version `0.7.0`; base `079e5e4` plus runtime-policy, metadata, documentation and regression-test changes. Supported runtime: **Python 3.12 on macOS**, with package requirement `>=3.12,<3.13`. Verified interpreter: **Python 3.12.15**, Darwin `25.6.0` / `arm64`. Other Python minor versions are unsupported; other 3.12 patch versions are allowed but were not independently exercised.

`TMPDIR=/private/tmp PYTHONDONTWRITEBYTECODE=1 env python3 -B -m tools.quality quick` completed with exit 0: source consistency, **244 core tests and 50 safety tests**, zero failures, errors or skips. Local report: `tmp/quality/20261011T161929207354Z.json`; source SHA-256: `c2232942d3a6f7afdcd3ddfc888595f98cded1c943413e31f9fc4dadddfe4aef`. Four runtime cases were added and the existing unsupported-runtime case was expanded; existing safety assertions remain. Simulated version boundaries verify rejection before CLI dispatch and rejection of an unsupported selected environment; simulated patch versions verify the fallback policy. These simulations do not establish compatibility with additional installed interpreters. The default system command successfully selected the project environment.

`PYTHONDONTWRITEBYTECODE=1 python3 -B -m tools.dev_checks` passed lint, seven-module formatting and two-module strict typing. `uv lock --check --offline` passed after lock regeneration. `uv build --offline --wheel --out-dir /private/tmp/ynab-py312-wheel` and `.venv/bin/python -B -m tools.check_wheel /private/tmp/ynab-py312-wheel/ynab_agent_skill-0.7.0-py3-none-any.whl` passed; all 18 wheel members, exact source/README bytes and narrowed runtime metadata were verified. Skill Creator validation passed with an isolated PyYAML dependency. Diff whitespace passed.

This quick run does not rerun the financial mutation diagnostics; their prior full-run evidence is retained below and predates this change. Financial workflow logic and stored state formats are unchanged. Canonical skill guidance was updated in source; host installations were not refreshed and retain the earlier runtime wording. Native host discovery, model interpretation evaluations and live financial pilots remain unrun. No system Python replacement, live financial operation or publication was performed.

## Historical source: deficiency corrections — 2026-10-11

Version `0.7.0`; base `f389560` plus uncommitted implementation/tests/docs. Python `3.12.15` on Darwin `25.6.0` / `arm64`. Source SHA-256: `338de17ac27d553cbc5e6dc26669bc8714c593fd3adde9725b4fd5bb0f1c1255`. The manifest digest includes all new public source/configuration files; only the named generated reports and build/cache directories are excluded.

`TMPDIR=/private/tmp PYTHONDONTWRITEBYTECODE=1 env python3 -B -m tools.quality full` completed with exit 0 from the checkout. The default system command selected the project environment automatically. Local report: `tmp/quality/20261011T090727804358Z.json`; all seven checks completed and its digest matches the final source. **240 core tests, 50 safety tests, all 28 targeted mutation faults detected with passing controls**; no errors, failures or skips. Fifteen core cases were added since the corrected 225-case checkpoint; no existing safety assertion was removed. Clock patch targets moved with the workflow, and mutation injection includes the new execution module.

Corrections cover nested links and protected HOME in the actual offline guard, local source inventory before traversal/stat, manifest completeness without report-suffix exceptions, special-file preflight, consistent runtime selection, reusable injected transaction execution, designated CLI examples throughout skill references, and accurate architecture/evidence. Normalized AST comparison preserves all ten extracted helper bodies apart from injected client construction and type/doc formatting. Seals, state identities, financial infrastructure and stored representations were not changed.

`python3 -B -m tools.dev_checks` passed correctness lint across Python source roots, formatting checks for seven owned modules, and strict typing for the transaction execution/error modules. Older modules are not claimed to be fully formatted or strictly typed. Locked environment setup passed offline after public tool dependencies were cached. Skill Creator validation passed. Both host installations match all seven public files; private preference bytes and permissions were verified unchanged, roots remain mode 700 and files mode 600, with no active legacy skill.

The optional CLI wheel built successfully. Its 18-member allowlist, package/license/README bytes, package/runtime metadata and both aliases passed artifact checks. Both checkout aliases and isolated installed-wheel aliases passed help/version checks outside the checkout (eight checks); the isolated environment was removed. The wheel is local and unpublished. A scoped pattern audit found no targeted personal-context, spending-context or secret markers in 66 manifest files, 93 reachable public Git blobs or the wheel. Commit email records remain the configured noreply identity; authorized copyright attribution remains. This is not an exhaustive privacy-inference audit.

Only the available Python 3.12.15/macOS environment was exercised; other interpreter/platform combinations, native host UI discovery, model interpretation evaluations and a live financial pilot remain unrun. The offline guard and local path checks protect reviewed accidental access, not hostile native code or malicious same-user races. No live account, credential, financial operation, new commit or publication occurred.

## Correction to the 2026-10-10 checkpoint — 2026-10-11

The retained structured report for digest `8f996908d8f72dd8513985ed08bfd53843d8524d96d8d09eda3c3e6937ce2b44` records **Python 3.12.15 and 225 core tests**, not 3.12.7 and 222 as the historical prose below states. Independent review on the same source confirmed 225 core + 50 safety tests and all 28 mutations with the explicitly selected project interpreter. The default system Python command failed seven installer tests. Packaging and the guarded reusable transaction execution interface were incomplete at that checkpoint; the earlier completion sentence overstates its scope. The historical text is retained for traceability and is not evidence for subsequent source changes.

## Historical checkpoint: Python 3.12, transaction extraction, and host installation — 2026-10-10

Version `0.7.0`; Python `3.12.7` on Darwin `25.6.0` / `arm64`. Financial runtime code and persisted draft formats are unchanged. Both hosts use the same canonical skill. Installer fixes add explicit public artifacts, genuinely read-only previews, unique per-host private backups, current-preference priority, staged byte verification and rollback across hosts on caught failures. Hard kills/power loss still require recovery from retained backups.

`env python3 -B -m tools.quality full` completed with exit 0: **222 core tests, 50 safety tests, all 28 required financial faults detected**, and the bounded consistency check passed. Seven quality-runner cases and nine installer cases were added; existing safety assertions were retained. Earlier runner integration errors were repaired before this final run. No skipped cases, collection errors or mutation setup errors were accepted as passes.

Source SHA-256: `8f996908d8f72dd8513985ed08bfd53843d8524d96d8d09eda3c3e6937ce2b44`; base revision `d6806971d4e723a6aebd2a09a0f51c092c473068` plus the tested working changes. This digest uses `tools/source_manifest.txt` and `tools.consistency.digest`: sorted relative names, NUL, exact file bytes, NUL. It includes the manifest and new untracked source; excludes this historical/current report and the privacy review. The report records completed commands, controls, faults, totals, terminal statuses, runtime and matching source identity. This reporting-only update does not change that digest.

Canonical source and both installed copies pass Skill Creator validation. All seven public installed files match source for each host; private preference bytes and mode 600 were preserved, skill roots remain mode 700, and neither host retains an active legacy skill. Help/version launchers agree. Scoped source privacy scanning and whitespace checks passed; this is not a new audit of all published history.

The Python guard restricts accidental access during reviewed offline checks; it is not a hostile-code OS sandbox. File installation does not establish native UI discovery or interpretation quality. Model acceptance scenarios and a live financial pilot remain unrun. Packaging/runtime modernization and the larger transaction-workflow extraction were completed; this shared-host milestone does not claim the entire engineering plan is implemented. No publication or live financial operation was performed.

## Historical source: monthly budget planning — 2026-10-08

Version `0.7.0`; Python `3.9.6` on macOS `26.7.1` / arm64. Monthly reads report assigned, activity, authoritative available balances, Ready to Assign and currency metadata. Single-category assignment drafts use the existing seal format with confirmation, expiry, local draft/plan locks, stale-state and rate-wait revalidation, durable checkpoints and GET-only reconciliation. Existing transaction behavior and private-state identities are retained.

| Check | Observed result |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s tests -q` | 205 tests passed; exit 0 |
| `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s validation -q` | 50 tests passed; exit 0 |
| `python3 -m validation.audit_mutation_checks` | Passing 118-test control; 7/7 faults detected; exit 0 |
| `python3 -m validation.audit_new_payee_checks` | Passing 33-test control; 4/4 faults detected; exit 0 |
| `python3 -m validation.audit_transaction_read_checks` | Passing 20-test control; 10/10 faults detected; exit 0 |
| `python3 -m validation.audit_budget_planning_checks` | Passing 31-test control; 7/7 faults exercised and detected by assertions, zero errors; exit 0 |
| Skill Creator `quick_validate.py skills/ynab-agent-skill` | Passed; validation-only PyYAML dependency |
| Canonical/legacy version, budget command help, Python syntax, relative documentation links and diff whitespace | Passed |

The 31 new budget tests use fictional API responses through the real HTTP serializer and CLI. Existing regression assertions were retained; the mutation-gate tests now also exercise the new runner. Budget tests cover monthly versus current-category figures, rollover, signs and precision, explicit confirmation, seals, changed state, locks/checkpoints, expiry, delayed writes, readback failures and recovery without replay. All 255 ordinary tests passed. These checks do not prove absence of every possible regression.

Tests used isolated local state with a Python guard blocking network, credential and unrelated private-file access. Installer tests ran the reviewed local script only against synthetic temporary homes. All four mutation diagnostics used the same guard. No live account or financial operation was performed.

Source SHA-256: `4023360937acf3e1b9b760665b9842318a329387006b8deae180fcc891281b2b`. This identifies the final distribution source using the procedure below, including new source files. Subsequent changes to this report are reporting only. Runtime smoke checks used help/version only. Native host discovery, model interpretation and live budget behavior were not tested; the [budget acceptance cases](validation/BUDGET_ACCEPTANCE_CASES.md) are an unexecuted evaluation plan. Atomic multi-category transfers and target editing are not implemented.

## Historical source: agent-neutral naming — 2026-10-06

Version `0.6.1`; Python `3.9.6` on macOS `26.7.1` / arm64. Project, canonical command and skill identity are `ynab-agent-skill`. The legacy command is a forwarding alias. Financial algorithms, credential labels, private-state paths, review seals and schemas are unchanged; runtime edits are naming strings and the package version.

| Check | Observed result |
| --- | --- |
| `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s tests -q` | 167 tests passed; exit 0 |
| `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -m unittest discover -s validation -q` | 50 tests passed; exit 0 |
| Skill Creator `quick_validate.py skills/ynab-agent-skill` | Valid frontmatter/naming; exit 0; PyYAML used only as a validation dependency |
| New and legacy commands through both configured launcher locations, from a different working directory | 12 checks passed: identical help/version and invalid-option handling; help/version exit 0, invalid option exit 2 |
| Synthetic draft command, API user-agent and compatibility identities | Canonical command generated; package version consistent; credential/state/terms identities preserved |
| Syntax, documentation links, standalone licenses and UI metadata | Passed; legacy skill folder absent; unchanged safety test source |

The test and launcher checks used local guards blocking network, credentials and private financial files. No live financial state was read. Source SHA-256: `dc39b0580583ba004d4683d73e8f218a3a3f9da2cb0cb21eb0722a42c46160fd`; use the distribution-file hashing procedure below. Only the reporting document changed after the checks.

The targeted mutation diagnostics were not rerun for naming-only edits; their results below apply to the earlier source snapshot. Model interpretation, native Antigravity discovery, an end-to-end Antigravity run and a live pilot remain unverified. This change does not install or activate a renamed skill.

## Verified source snapshot — 2026-10-06

Version `0.6.0`; Python `3.9.6` on macOS `26.7.1` / arm64. The checks below completed with exit status 0 against the same source snapshot. All data was synthetic; an additional local process guard blocked network access and private financial/credential paths, including in test child processes.

| Command (preceded by `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3`) | Observed result |
| --- | --- |
| `-m unittest discover -s tests -q` | 167 tests passed |
| `-m unittest discover -s validation -q` | 50 tests passed |
| `-m validation.audit_mutation_checks` | Unmodified control: 118 tests passed; all 7 faults detected by assertions, zero errors |
| `-m validation.audit_new_payee_checks` | Unmodified control: 33 tests passed; all 4 faults detected by assertions, zero errors |
| `-m validation.audit_transaction_read_checks` | Unmodified control: 20 tests passed; all 10 faults exercised and detected by assertions, zero errors |

The 217 ordinary test cases retain their safety assertions. Python syntax, relative documentation links, standalone license parity, and diff whitespace checks passed. Fixture rules are in [tests/FIXTURES.md](tests/FIXTURES.md).

Source identity: SHA-256 `6ac0cbd6feb149a5500211350aeecc7125d7d6bcdd562cdb4ce683a911992e9c`. To reproduce it, enumerate every distribution file except `VALIDATION.md` and `PRIVACY_REVIEW.md`; form sorted `[relative_posix_path, file_sha256]` pairs; encode their JSON with separators `(',', ':')` and no trailing newline; hash those UTF-8 bytes. These two report files are excluded to avoid circular evidence hashes. Their final changes are reporting only.

## Limits of historical results

These results validate the exercised offline behavior and targeted fault sensitivity. They do not prove model receipt interpretation, live API behavior, complete coverage, or production readiness. The [interpretation acceptance cases](validation/RECEIPT_ACCEPTANCE_CASES.md) and live pilot were not run. No installed-skill update was performed for those historical snapshots. Test controls must pass before mutation failures are counted as detection; setup/import errors do not qualify.

See [README.md](README.md#offline-verification) for reusable commands and [PRIVACY_REVIEW.md](PRIVACY_REVIEW.md) for distribution boundaries. Only synthetic source evidence belongs in this report.
