# Receipt memos

Use the current user's explicitly requested format or private installation preferences (see [preference workflow guidance](preferences.md)). No personal memo style, venue, trip purpose, or automation marker is a distributed default. When no style is supplied, use a concise receipt-supported description. Never copy illustrative amounts or wording into an actual proposal. Keep private card-ending or wallet-alias mappings in the designated private mapping source and out of YNAB memos unless explicitly requested for that transaction.

## Amounts, tips, and units

Preserve printed precision and meaningful receipt detail. Distinguish the payable pre-tip amount from a separately documented tip; do not count included gratuity twice or infer a tip from an unmatched charge. Preserve trailing zeros and exact decimal arithmetic when checking amounts. Missing or illegible evidence remains unresolved and blocks drafting.

For fuel or other unit-priced purchases, read the unit price and quantity independently. Their precision need not match transaction currency precision. Preserve the original units and never silently convert them. Check their product at the receipt's stated precision and account for documented discounts, taxes, and other items. Do not invent a quantity, price, tax, or total to make a preferred format fit.

## Parent and category-line memos

For a regular transaction, the parent is the only YNAB memo. Compose the final parent memo with all meaningful receipt-backed item, purpose, ownership and tax/tip details before drafting; allocation memos remain private evidence and are not separate posted rows. Do not use splits merely to store additional memo text. If the generated memo exceeds 500 characters, follow the condensation procedure below before requesting more input.

The parent describes the whole transaction. Each split memo describes only that allocation. Attribute any base/tip/tax portions from receipt evidence or explicit instructions, reconcile the portions to the total, and show rounding choices for review. Do not repeat the full receipt tip in every allocation.

Preserve existing ownership, reimbursement, venue, and purpose details when proposing a replacement, but add them only when supported by the receipt or explicit context. A payee convention does not establish a category or authorize changing the payee.

Review the exact parent and line memos with their amounts. Respect the 500-character limit without silent truncation. Regular receipt payloads use the exact reviewed parent memo rather than automatically concatenating allocation memos. Null/omitted parent memo preserves existing text; an empty string explicitly clears it. Formatting alone does not authorize rewriting splits, changing approved transactions, or applying a draft.

## When a generated memo exceeds 500 characters

Apply this procedure independently to the parent memo and every category split memo, whether the transaction has one category or multiple categories. A short parent does not waive a split's limit, and spare space in one memo cannot compensate for another. Check the complete final text, including spaces, newlines and any user-requested marker, before preparing the draft.

1. Count characters using the CLI's string-length convention (`len(text)`). If a memo exceeds 500, proactively compose a condensed version of at most 500 characters. Do not stop at a length error or ask the user to do the initial rewriting. Shorten repetition and explanatory phrasing, group related descriptions, and use clear abbreviations while retaining the meaning and requested format where possible.
2. Preserve receipt-backed amounts and printed precision, units/quantities, documented tax/tip attribution, and meaningful item, venue, purpose, ownership and reimbursement details. Keep the parent about the whole transaction and each split about only its own allocation; do not move details to an unrelated category or duplicate the full transaction tip across splits. Do not invent facts, round away cents, cut off the text, clear a memo, or create extra splits to make it fit. Explicit preserve/clear instructions still control; propose an alternative for review rather than silently overwriting preserved text.
3. Show the exact proposed replacement with the memo's scope (parent or named category and allocation amount), its count as `N/500 characters`, and that it was condensed from an over-limit version. Include the candidate in the concrete transaction draft review; a separate approval round is not required merely to prepare that draft. Applying it still requires approval of the exact final draft. If an already-reviewed memo changes, prepare and review a fresh draft rather than editing sealed intent or assuming the earlier approval covers it.
4. Recheck every affected memo and the receipt totals before drafting. For purchase estimates/charges, preserve required structured recovery fields, identifiers, exact unit amounts and layout. Condense only free-text descriptions/context, rebuild from supported proposal inputs, and let the CLI validate the complete generated parent and split memos; a hand-edited recovery string is not a valid substitute. Do not change an existing tracked item's evidence or sealed payload merely to bypass overflow; follow the supported fresh-review/recovery route.
5. If a complete, accurate candidate still cannot fit, explain which essential details or fixed recovery fields prevent it and ask a focused question about shorter equivalent wording or required context. Keep that draft blocked until resolved. Never present an incomplete candidate as safe to apply.

## User-defined markers

Use a marker only if the current user explicitly requests it or enables it in private preferences. For a requested trailing parent-only marker, retain one copy, account for its separator in the length limit, and preserve meaningful text. Allocation memos retain their own descriptions. Online order estimates generated by CLI 0.12.1 or later use this optional parent suffix as their only automation marker. Explicit clear/preserve instructions take precedence. A marker in a proposal is not proof that any operation was applied or approved.
