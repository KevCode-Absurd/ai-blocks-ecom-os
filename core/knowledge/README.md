# core/knowledge

Playbook Cards: 60-400 word, own-words, numbered claims the agent retrieves before it reasons. No naive RAG over raw
transcripts. Compiled cards live in `knowledge/playbooks/meta/` and are tracked in git with the rest of `knowledge/`.

| File | What it does |
| --- | --- |
| `card_compiler.py` | `register`: checks every source header in the library against the source-library contract (url, rights, why, tier rules, module codes, required extras, never-produce subjects, discard patterns) and writes `knowledge/register/register.csv` and `headers_to_fix.md`. `check`: refuses cards that copy the source, are the wrong size, inflate their tier, or quote a licensed source; warns on aged Meta cards and missing cash/team preconditions. The model writes cards (`agents/d2c-meta-media-buyer/runtime/card_writer.md`); this file never calls a model. |
| `meta_docs_sync.py` | Keeps Meta knowledge current as Authority Tier 1 cards (`meta_docs.jsonl`): API version windows and the pinned version's status (BLOCK when expired), deprecations from every changelog from the pinned version to the newest, and policy articles from the Meta Ads connector (`help_plan.json`). A policy rule whose article changed is flagged `needs_review`. Sources: `meta_sources.yaml`. |
| `card_retriever.py` | Hard filter first (spend tier, weekly purchases, AOV tier, market, and the brand's `cash_position` and `team_capacity` against a card's `preconditions`), then BM25 + embeddings, weighted by authority, platform era, age (Meta cards over 18 months lose weight), `needs_review`, skill match and the card's track record on this brand. |
| `card_outcomes.py` | How often tickets that cited each card turned out right; feeds the retriever's weights. |
| `playbook_card.schema.json` | The card shape. |

Policy rules the compliance checker runs live in `core/governance/meta_policy_rules.yaml`, in our own words, each tied
to the Meta Business Help Center article it came from.
