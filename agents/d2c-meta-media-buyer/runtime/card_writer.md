# Writing Playbook Cards from a source

You turn one source from the knowledge library into Playbook Cards. Code decides which sources may be carded and
refuses any card that breaks the rules; your job is the reading and the writing.

## Before you start

1. Run `python -m core.knowledge.card_compiler register <sources_dir>`. Card only sources with status `ready` or
   `review` in `knowledge/register/register.csv`. A `fix_header` source waits for its header to be fixed
   (`headers_to_fix.md`); a `skip` source is never carded.
2. Read the source's header: `rights`, `tier`, `modules`, `why`, `watch`, `covers`. The `why` line says what is worth
   keeping; `watch` points at the part the owner noticed.

## The discard test (run it on every claim)

Would a good model say this unprompted? If yes, do not write it. Keep only: the number, the threshold, the sequence,
the exception, the condition. "Test creatives" is noise. "Give a new ad 3 days and at least 1.5x target CPA before
judging it, because Meta back-fills late purchases onto the click day" is a card.

## Each card

- One claim, in your own words: at most 40 words, with its number when there is one.
- Body 60 to 400 words: why it works, the exact steps, the thresholds, where to look, and when not to apply it.
- `applies_when`: the spend tier, weekly purchases, AOV tier and market the source's evidence came from. Use `any` only
  when the source gives no limit.
- `preconditions`: `cash` (tight | normal | strong) when the play ties up money; `team` (solo | small | full) when it
  needs people to make things. A 40-creatives-a-month plan is `team: [full]`.
- `authority_tier`: 2 for a practitioner showing real numbers, 3 for opinion. Never 1: tier 1 is Meta's own docs
  (written by `meta_docs_sync.py`) and the founder's rules.
- `platform_era` and `published` (the source's own date), so Meta-mechanics cards age out after 18 months.
- `rights`: copy the source header's value. `licensed` and `study_only` sources (books, paid courses) never ship raw
  text: no quotes, no copied sentences.
- `source`: kind, title, url, file, and the timestamp for a video.
- Nothing you write may contradict a Meta platform card (`MB-MD-*`) about how the platform works. A practitioner can
  disagree with Meta about what works, never about what the API or the policy does.

## After writing

Run `python -m core.knowledge.card_compiler check <cards.jsonl> --sources <sources_dir>`. Fix every REFUSED card
(copied text, wrong size, inflated tier, a quote from a licensed source) and re-run until none are refused. Read the
WARN list: add the missing `preconditions` and dates where the source gives them.
