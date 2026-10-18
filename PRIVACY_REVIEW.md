# Privacy and distribution boundary

The distributable project contains implementation, synthetic tests, generic skill/contributor instructions, schemas, licenses, and verification evidence. Personal preferences, real receipts, budget exports, financial records, credentials, chat history, local coordination, installation records, and session reports do not belong in source, examples, Git objects, or release artifacts.

Fixture names, dates, amounts, categories, and memos are fictional; see [tests/FIXTURES.md](tests/FIXTURES.md). Runtime categories are retrieved from the selected plan. No personal category taxonomy, merchant-to-category mapping, or personal memo convention is distributed.

Credentials remain in macOS Keychain. Private workflow state uses the supported local application directory. The fixed YNAB API origin receives only the fields needed for an authorized operation. No telemetry, analytics, remote logging, or receipt-image upload is implemented. Conversation/model handling of information supplied by a user is separate from the wrapper's own I/O.

Before publishing, inspect selected file bytes, all included Git objects and commit identity, and the exact built artifact. Ignore patterns and successful tests alone cannot prove that arbitrary future content is private. Never publish local workspace directories or force-add excluded private artifacts.

Copyright attribution is retained intentionally; the project does not claim contributor anonymity. Current source verification and limits are recorded in [VALIDATION.md](VALIDATION.md).

## Scoped single-category change review — 2026-10-18 (UTC)

The current 79 source/report files, task-owned diff and candidate commit contents were reviewed for personal local paths, email addresses, private preferences/household defaults, private coordination records, financial evidence and credential material. No such content was introduced by the change. New fixture values are explicitly fictional; attribution and existing public project identity remain intentional. Private progress, installation preferences and recovery records remain outside the distributable repository.

The exact 0.10.0 CLI wheel passed the 22-member allowlist and source-byte comparison. No upload, telemetry or new external destination was added. This scoped review covers the current change and selected artifacts; it is not a new audit of all historical Git objects or a universal secret-detection guarantee. Offline verification identity and limits are recorded in [VALIDATION.md](VALIDATION.md).
