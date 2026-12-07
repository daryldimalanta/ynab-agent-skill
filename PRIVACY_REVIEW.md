# Privacy and distribution boundary

The distributable project contains implementation, synthetic tests, generic skill/contributor instructions, schemas, licenses, and verification evidence. Personal preferences, real receipts, budget exports, financial records, credentials, chat history, local coordination, installation records, and session reports do not belong in source, examples, Git objects, or release artifacts.

Fixture names, dates, amounts, categories, and memos are fictional; see [tests/FIXTURES.md](tests/FIXTURES.md). Runtime categories are retrieved from the selected plan. No personal category taxonomy, merchant-to-category mapping, or personal memo convention is distributed.

Credentials remain in macOS Keychain. Private workflow state uses the supported local application directory. The fixed YNAB API origin receives only the fields needed for an authorized operation. No telemetry, analytics, remote logging, or receipt-image upload is implemented. Conversation/model handling of information supplied by a user is separate from the wrapper's own I/O.

Before publishing, inspect selected file bytes, all included Git objects and commit identity, and the exact built artifact. Ignore patterns and successful tests alone cannot prove that arbitrary future content is private. Never publish local workspace directories or force-add excluded private artifacts.

Copyright attribution is retained intentionally; the project does not claim contributor anonymity. Current source verification and limits are recorded in [VALIDATION.md](VALIDATION.md).

## Partial draft and observation review for 0.13.6 (2026-12-07 UTC)

Reviewed the 100 tracked files, all 34 unpublished commits through implementation commit `15a025d`, their patches and messages, and the configured public noreply author and committer identity. Checked for local paths, private storage, provider links and identifiers, personal or financial conventions, secrets and private artifacts. The release tests use synthetic sealed drafts and observation records. No private-data findings were identified within the review scope.

The offline wheel contained 27 allowlisted files. The source archive contained 56 entries, including 52 regular files and no links. The packaged source matched the reviewed bytes. Private preferences, host backups, and handoff records remain outside the public repository.

## Verification and preference preflight review for 0.13.5 (2026-12-06 UTC)

Reviewed the 100 tracked files and all 32 unpublished commits through `2473744`, including patches, messages, and the configured public noreply identity. The review included checks for local paths, private storage, provider links and identifiers, contact details, personal payment and memo conventions, secrets, and private artifacts. Candidate matches reviewed were synthetic fixture addresses, public dependency URLs and hashes, and historical public source-verification digests. No private-data findings were identified in that scope.

The offline wheel contained 27 allowlisted members. The source distribution contained 56 entries, including 52 regular files and no links. The packaged source matched the reviewed tracked bytes. The updated preflight and verification tests use fictional drafts, sources and mutation evidence. Private host preferences, archives and handoff records remain outside the public repository.

## Verification hardening review for 0.13.4 — 2026-12-06 (UTC)

Reviewed the 100 tracked files and 25 unpublished commits through the implementation commit, including patches, messages and configured GitHub noreply identities. The mutation inventory contains public fault and synthetic test identities only. No personal path, email, provider link or account convention was found in the inspected content. A clean-snapshot build produced an allowlisted 27-member wheel and a 56-entry source archive with 52 regular files and no links. Packaged source matches the reviewed bytes. No runtime preferences, credentials or real financial data were used.

## Scoped preference & mutation-gate hardening review — 2026-12-06 (UTC)

Scanned all **99 tracked files** (`97` consistency-manifest files plus `VALIDATION.md` and `PRIVACY_REVIEW.md`), all **23 unpublished commits** in `origin/main..HEAD` (verified single configured GitHub noreply author/committer identity across every commit, plus full commit messages and patches), the clean-snapshot **27-member `0.13.3` wheel**, and the **56-entry (`52`-file, `0`-link) `0.13.3` sdist** with zero actual private-data findings for user home paths (only historical prose references in this document naming the pattern), personal email addresses, Google Drive/Docs IDs or URLs, NAS hostnames, personal memo defaults/categories/venues/accounts, or private workspace paths. Version `0.13.3` also closes an earlier reflection gap (`MEDIUM-02`) by sanitizing default `preferences validate` reports (`source_revisions`, `maintenance_outcomes`, `unresolved_obligations`) to positional aliases (`sources[i]`, `obligations[i]`) and fixed revision statuses so valid-looking caller labels and opaque revision tokens are never reflected, and ensures mutation runners record only canonical test-method IDs free of subtest reprs or tracebacks (`LOW-03`). Private host preferences, backups, and progress ledgers remain outside `repo/`.

## Scoped readability & typing refactor review — 2026-12-06 (UTC)

Scanned all **99 tracked files** (`97` consistency-manifest files plus `VALIDATION.md` and `PRIVACY_REVIEW.md`), all commits and commit identities in `origin/main..HEAD` (verified configured GitHub noreply identity across all unpublished commits), the **27-member `0.13.2` wheel**, and the **56-entry (`52`-file) `0.13.2` sdist** with zero findings for `/Users/` paths, personal email addresses, Google Drive/Docs IDs or URLs, NAS hostnames, personal memo defaults/categories/venues/accounts, or private workspace paths. Top-level CLI error handling (`budget_tools/cli.py`) now also suppresses raw `KeyError` and `OverflowError` text at `stderr` with a generic message verified by synthetic canary tests. Private host preferences, backups, and progress ledgers remain outside `repo/`.

## Scoped preference audit corrections review — 2026-12-06 (UTC)

Scanned all **99 tracked files** (`97` consistency-manifest files plus `VALIDATION.md` and `PRIVACY_REVIEW.md`), all commits and commit identities in `origin/main..HEAD` (verified configured GitHub noreply identity across all commits), the **27-member `0.13.1` wheel**, and the **56-entry (`52`-file) `0.13.1` sdist** with zero findings for `/Users/` paths, personal email addresses, Google Drive/Docs IDs or URLs, NAS hostnames, personal memo defaults/categories/venues/accounts, or private ledger paths. Added tests and validator error handling enforce positional-only scope/label reporting without reflecting unsafe identifiers, duplicate values, URLs, paths, emails, opaque tokens, or control characters in `preferences validate` output or CLI stderr. Private host preferences, backups, and progress ledgers remain outside `repo/`.

## Scoped preference workflow review — 2026-12-05 (UTC)

Scanned all **97 source-manifest files**, `VALIDATION.md`, `PRIVACY_REVIEW.md`, all commits in `main..HEAD` (using the configured noreply commit identity), the **27-member `0.13.0` wheel**, and the **56-entry `0.13.0` sdist** with zero findings for `/Users/` paths, personal email addresses, Drive/Docs IDs or URLs, NAS hostnames, or personal memo defaults/categories/venues/accounts. Synthetic privacy canary tests verify that prohibited memo values, fallback bases, override evidence, quarantine notes, and maintenance resolution notes never echo in `preferences validate` output. Private host preferences and backups remain outside `repo/`.

## Scoped online order memo review — 2026-11-30 (UTC)

Reviewed the changed source and tests and scanned the tracked tree, reachable main-branch blobs, and generated wheel and source archive for selected private-data indicators. The change uses fictional fixture data and a generic separate-charge notice. It does not embed a household memo marker, purchase history, account names, private links, or personal categorization rules. The existing project attribution remains public.

## Scoped category-creation review — 2026-11-30 (UTC)

All **91 source-manifest files**, the **26-member `0.12.0` wheel**, the **50-file `0.12.0` sdist**, and both temporary Codex/Antigravity installer payloads were scanned after the final edit with zero findings for local user paths, NAS targets, personal email addresses, private preference markers, local runtime state, or generated canary values. The subsequent audit found that a token-shaped server error name could reach stderr and category draft state. The correction displays local messages and HTTP status, retains only the recognized 404 code for internal recovery, and records HTTP status in new category, budget, and posted-transaction error fields. Older local draft records retain their original contents. Private coordination and progress checkpoints remain outside `repo/`.

## Scoped single-category change review — 2026-10-18 (UTC)

The current 79 source/report files, task-owned diff and candidate commit contents were reviewed for personal local paths, email addresses, private preferences/household defaults, private coordination records, financial evidence and credential material. No such content was introduced by the change. New fixture values are explicitly fictional; attribution and existing public project identity remain intentional. Private progress, installation preferences and recovery records remain outside the distributable repository.

The exact 0.10.0 CLI wheel passed the 22-member allowlist and source-byte comparison. No upload, telemetry or new external destination was added. This scoped review covers the current change and selected artifacts; it is not a new audit of all historical Git objects or a universal secret-detection guarantee. Offline verification identity and limits are recorded in [VALIDATION.md](VALIDATION.md).
