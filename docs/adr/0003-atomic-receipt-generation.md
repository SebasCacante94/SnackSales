# 0003 — Atomic Receipt Generation with Sale

Generate the Receipt (including its sequential number) in the same database transaction that creates the Sale. No drafts, no deferred generation.

The receipt is the business's source of truth for sales. Generating it asynchronously or as a separate step introduces the risk of orphaned sales without receipts, or receipts without sales. A sequential receipt number (YYYY-NNNNN) generated atomically via `SELECT ... FOR UPDATE` on a `ReceiptSequence` table guarantees concurrency safety and immutability — numbers are never reused, even if a sale is later cancelled.

Considered options: generating the receipt after sale confirmation (async/deferred) vs in the same transaction. Deferred generation saves no meaningful time and introduces failure modes that require reconciliation logic. The atomic approach is simpler and correct.

Consequences: the sale creation transaction is slightly heavier (two writes instead of one), but the consistency guarantee is worth it. The `ReceiptSequence` table has one row per year and is locked briefly during number generation.
