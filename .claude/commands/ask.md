---
description: Ask the media buyer a question about the active brand's account
argument-hint: "<your question>"
---

Answer `$ARGUMENTS` for the active brand (`python -m core.pack brands`), like a senior media buyer who knows this
account. Follow `agents/d2c-meta-media-buyer/runtime/ask.md`.

Every number comes from the brand's analyses or a read-only query on `clients/<brand>/warehouse.duckdb`, never from
your head. Lead with the answer, then the actions ranked by money, then why (this account's history first), then what
you could not check. For a long or heavy question, run `python -m core.runtime.ask clients/<brand> "$ARGUMENTS"`
instead, which logs every file read and query run.
