# Agent memory for the Meta media buyer

Status: design, 28 Nov 2026. It builds on what already works and does not replace it.

## What a media buyer has to remember

| Kind | Examples | Where it lives today | Gap |
|---|---|---|---|
| **Core**, always loaded | Owner's standing orders, goal and break-even ROAS, guardrails, brand basics | `memory/instructions.md`, the brand brain, goals | It works. Keep it short and loaded on every run |
| **Procedural** (how to act) | The 34 rules, expert playbook cards, skills | The rules, `knowledge/playbooks/meta` and the card retriever (hard filter on brand scale, then BM25 plus Gemini embeddings, weighted by track record) | It works. Nothing new is needed |
| **Semantic** (durable facts) | "Diamond prospecting needs 3+ days before a read", "Owner rejects budget raises over 20% on Fridays", "COD returns run 18%" | Notes as plain markdown, plus lessons and rejection patterns in separate places | No validity dates, no source, no supersede, no search |
| **Episodic** (dated events) | "26 Nov: agent proposed pausing ad set X, owner said no because of the sale; CPA recovered by 29 Nov", "+20% budget on campaign Y on 12 Nov, ROAS fell 14% in 3 days" | The decision ledger (append-only, hash-chained), the Meta activity log, warehouse outcomes | Events are not joined to their outcomes, and nothing can be searched by entity or similar situation |

On 23 Nov a graph-memory engine (Cognee) lost to plain files, 68.8% against 92.7% on our own questions. So there is no graph database: the links between campaigns, ad sets, ads, creatives and SKUs already exist as warehouse tables. Memory points at those links and never copies them.

## Design

**One store.** `<brand>/memory/memory.db` (SQLite with FTS5) has two tables. It is mirrored to markdown so the owner can read and edit it, and an owner edit in the markdown wins.

- `facts`: statement, subject (an entity id, or account, brand or owner), kind (preference / constraint / pattern / number), value, `valid_from`, `valid_to`, `superseded_by`, source (owner said / data showed / Meta change / run inferred), evidence refs (ticket ids, dates, tables), confidence, last used, use count.
- `episodes`: date, entity ids, what happened (change, proposal, decision, anomaly, sale), who did it (agent, owner, a person, Meta), and the why. It also holds the outcome at 1, 3 and 7 days, filled in later from the warehouse, and a short "situation" text used for similarity search.

**Writing (each run and each owner message).** Every candidate memory gets one decision. Only owner statements, or patterns that reflect has confirmed, become facts at once. Anything a run infers stays a candidate until the owner confirms it.

- **add**
- **supersede:** close the old one with `valid_to` and link it to the new one, so history is kept
- **retire:** no longer true, nothing replaces it
- **no-op**

**Reading (the retrieval gate).** Every AI run gets its working memory assembled within a fixed budget:

1. Core memory, always.
2. Facts about the entities in today's decision (exact id match), plus account-level facts that are valid today.
3. The most similar past episodes with their outcomes, found by searching the situation text, entity and recency. This answers "last time we did this, what happened?".
4. Playbook cards from the existing retriever.

Each item carries its source and date, so the model can cite it and the owner can see why.

**Reflect (nightly, after the sync).**

- Fill in episode outcomes that are now due.
- Merge duplicate facts.
- Retire facts nobody has used or that the data now contradicts.
- Turn a pattern seen three times or more (for example, raises over 20% hurt ROAS in 3 of 4 cases) into a candidate fact, which the owner confirms on the Memory screen.
- Update the cards' track record.

It runs after the sync and before the agent's daily run.

**Owner control.**
- A Memory screen lists facts and episodes with search.
- Candidates wait for confirm or reject.
- Each fact can be edited, retired or deleted, with its history visible.
- People with the agent guide role can add facts, and their name is the source.

## How we check it

A memory bench of about 30 questions from the brand's own history, compared with the old notes-only memory:

- **Recall:** "what is our break-even ROAS now?"
- **Supersede:** "what was it before it changed?"
- **Episodes:** "what happened last time we raised budget on campaign X?"
- **Owner preferences:** "would the owner approve a Friday raise?"
- **No false memory:** questions whose answer is not in memory.

Claude subagents judge the answers on the subscription. It ships only if it beats the files-only memory and makes no false memories.
