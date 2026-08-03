# Methodology

## Web search / grounding design

The grounded answer is produced by two separate API calls, not one:

1. **Search.** `search_client.search()` calls the Tavily API and gets back
   real, current page text for the question (title, URL, and extracted
   page content — not just a search-result snippet).
2. **Constrained answer.** `grounded.py` builds a numbered sources block
   from that text and sends it to Claude with a system prompt
   (`prompts/grounded_system.txt`) that explicitly forbids using any
   knowledge outside the provided sources, falling back to
   "Not found in sources" rather than guessing.

**Why not use Claude's built-in web_search tool instead?** It was the
first option considered, since it needs no second API key and Claude
already knows how to use it. It was rejected for a specific technical
reason: the tool's `web_search_tool_result` content blocks return
`url` and `title`, but the actual page content comes back as
`encrypted_content` — opaque to the caller, decryptable only by the
model itself for citation purposes. That makes it impossible to inspect
or control exactly what text the model is being shown. A single call
with that tool would really be "Claude answers using search," which
conflates two different things: what the sources actually say, and how
the model chooses to synthesize them.

**Why this distinction matters for the tool's actual claim.** The
thesis here is that a divergence between the ungrounded and grounded
answers is attributable to the model's stale/wrong parametric memory.
That claim only holds if the grounded answer is provably constrained to
the source text — otherwise a skeptic could reasonably argue any
observed "gap" might just be synthesis variance between two different
call styles (tool-augmented vs. not), rather than a memory gap at all.
The two-call design with plain-text sources we control removes that
objection: we can always point to the literal source text the model
was given and show the answer didn't come from anywhere else.

**Tradeoffs accepted:** an extra API key/account (Tavily) and vendor
dependency for search quality, and slightly more orchestration code
than a single tool-augmented call would need. Considered acceptable
given the methodology this tool is trying to demonstrate is the point,
not search UX.

## Why field schemas are hand-defined, not inferred

Each question in `question_set.json` carries its own `field_list` — a
single `hq_city` for the Anthropic HQ question, `ceo_name` for a leadership
question, `current_name` and `rebrand_year` for the Twitter/X rebrand
question. These are written by hand per question, not inferred by an LLM
from the question text.

Letting a model propose the fields worth extracting was considered and
rejected. It would save some authoring time, but it adds a second unaudited
LLM judgment call sitting upstream of the two the pipeline already depends
on (the answer models and the extractor itself) — and if that call picks a
bad or overly generic field set (e.g. just `"answer"`), extraction and
diffing lose almost all their power to localize where a memory gap
actually lives. The whole point of this tool is auditability: being able to
say exactly which fact diverged and why. That means the field list is
exactly the kind of decision that should be pinned down and reviewable
*before* a single API call is made, not something an LLM improvises on the
fly. With ~15 questions and 1-3 fields each, hand-authoring is cheap, and it
means every field in the final report was a deliberate choice, not a black
box.

## How this would scale past ~15 questions

Hand-authoring a `field_list` per question is cheap at this scale and
deliberately out of scope to automate for this build (see the scope
guardrails in CLAUDE.md). But "this doesn't scale" is the obvious pushback
to the design above, so it's worth being concrete about what would actually
change if the question set grew to hundreds of entries, rather than leaving
it as an unaddressed weakness.

The first lever is templates, not per-question authoring. Most new
questions aren't novel — they're another instance of a category this tool
already knows about (another `leadership` question, another `pricing`
question). A `leadership` template of `["ceo_name"]` or a `funding` template
of `["amount_usd", "round", "date"]` means adding question #200 is "pick a
template and fill in the question text and brand," not "invent a new field
list from scratch."

The second lever is a shared field registry: canonical field names
(`hq_city`, `ceo_name`, `monthly_month_to_month_price_usd`, ...) defined
once, each with its own normalization and comparison rule, the same way
dates are normalized in one place today. This is what actually prevents
drift at scale — without it, one question author writes `ceo` and another
writes `ceo_name` for the same concept, and the two silently stop being
comparable to each other in aggregate stats. The registry is what field
templates would draw from.

The third lever — and the one that actually addresses the authoring-cost
problem, not just the consistency problem — is LLM-assisted field proposals:
given a new question and its category, a model proposes a `field_list` from
the registry (or flags that a new registry entry is needed). Critically,
this only changes the *authoring* workflow, not the pipeline's runtime
behavior or its auditability guarantee: a human still reviews and approves
the proposed fields before that question is ever run through the extractor.
That preserves the core argument in the section above — every field that
reaches the pipeline was a reviewed, deliberate choice — while amortizing
the cost that makes fully-manual authoring impractical past a few dozen
questions. What this build deliberately does not do is let a model choose
fields unsupervised at run time; that would reintroduce exactly the
unaudited-judgment-call problem hand-authoring was meant to avoid.

## How dates are normalized

Normalization happens in exactly one place: the extractor prompt
(`prompts/extractor_system.txt`), which requests that the model output
dates as `YYYY-MM-DD`, or `YYYY-MM` if the answer only gives a month/year.
This is a prompt instruction, not an enforced one — there's no code-level
validator confirming the model's output actually conforms to that format,
so compliance depends entirely on the model following the instruction.
The diff layer also recognizes compatible date precision: for example,
`2025` and `2025-07-21` become `partial_match`, not a conflict. Dates that
actually disagree still produce `memory_conflict`.

## What counts as a "match" for partial-agreement cases

`differ.py` starts with literal equality, then applies a small allowlist of
field-specific rules derived from observed false conflicts. In practice:

- `"2015"` vs `"2015"` → `match`
- `"Sam Altman"` vs `"Samuel Altman"` → `memory_conflict`, even though a
  human reader would call these the same fact
- `hq_city`: `"San Francisco"` vs `"San Francisco, California"` → `match`
- a date: `"2025"` vs `"2025-07-21"` → `partial_match`
- a monthly price: `"$20"` vs `"$20/month (month-to-month)..."` → `match`
- `business_category`: `"fintech"` and `"financial technology"` → `match`

This remains a deliberate scope line: there is no generic edit-distance,
synonym, or LLM-as-judge layer. Each non-exact rule is narrow, named in the
JSON result through `comparison_method`, and covered by a regression test.
Evidence is split across two deliberately different outputs:
`output/report.md` is a compact skim table (values, plus a hedge marker —
see below), while `output/results.json` keeps the full `ExtractedFields` for
both sides, quotes and retrieved source snapshots included, for every
question. A reviewer who wants to check whether a `memory_conflict` is
substantive or just a formatting difference goes to `results.json` for that
field's quote; `report.md` isn't trying to be the audit trail itself, just
the thing you scan first to know where to look.

One related case "match" does *not* protect against: if both sides extract
a hedged, vague answer (e.g. "a well-known American AI company"), they
compare as a clean `match` that is actually meaningless — neither side
committed to a fact. `confidence` (`stated`/`hedged`/`unknown`) is preserved
on every extracted field in `ExtractedFields`; `differ.py` carries it into
`field_diffs`, and the report separates `hedged_match` from meaningful
matches.

A second case "match" used to *not* protect against, found in the first
real run: `leadership_x_ceo` asked who runs X. The ungrounded answer named
Linda Yaccarino as the current CEO; the grounded sources named the same
person, but as someone who had explicitly stepped down. Because the two
extracted strings were identical, this compared as a clean `match` — an
actively stale belief disguised as agreement.

The extractor now returns `temporal_status` (`current`/`former`/
`not_applicable`) per field, based only on what the answer text itself
says, never the extractor's own knowledge. `differ.py` checks this before
the equality check: if one side calls the same candidate current and the
other calls it `former`, the verdict is `memory_conflict` in either
direction. In every other case, a former candidate is treated as unavailable
for answering the current-fact question, and the ordinary comparison runs
on the effective values. Thus two sides that only name former values produce
`no_data`; a former memory value against a current grounded value produces a
`memory_gap`; and a current memory value against an unrelated former
grounded value produces `grounded_no_data`. Both sides' `temporal_status`
are carried into `field_diffs` for auditability, and the report flags either
side inline the same way it flags `comparison_method` and hedged matches.

Three defenses close the gaps a first pass of this feature left open,
caught on review before this was committed:

- **`temporal_status` is validated, not trusted.** A missing or garbled
  value (`differ.py`'s `VALID_TEMPORAL_STATUSES`) can't be allowed to
  silently default to "no signal" — that would recreate the exact false
  `match` this feature exists to close, just through a different door. It
  now surfaces as its own visible `invalid_temporal_status` error instead.
- **`value: "unknown"` paired with `temporal_status: "former"` is rejected
  as self-contradictory** (`inconsistent_temporal_extraction`), not folded
  into `grounded_no_data`. "Former" with no named value would silently
  discard the one thing this feature is meant to preserve: that a claim was
  actively contradicted, not just unconfirmed. The prompt also now requires
  the extractor to keep naming the last-known value whenever it marks
  something `former`, rather than falling back to `unknown` just because no
  replacement is named — `unknown` is reserved strictly for "no candidate
  value at all."
- **The "former" claim needs its own verified evidence.** `quote` proves
  the *value* was stated, not that it was stated to be outdated. The
  extractor now also returns `temporal_quote` — a second verbatim substring
  specifically supporting the "no longer current" claim — verified the same
  way `quote` already is. An unsupported `former` label (no `temporal_quote`,
  or one that isn't a real substring of the answer) marks the field
  `extraction_unverified`, the same treatment as a hallucinated value,
  rather than being trusted at face value.

`not_applicable` is scoped narrowly, to facts tied to a specific past event
that cannot later be superseded (a founding date, an IPO date — the same
fields `differ.py` already treats specially as `DATE_FIELDS`). A
headquarters city or a price can, in principle, become outdated too, so
they default to `current`/`former` like any other field rather than being
exempted from the check.

## Known limitations

- **Single run, no repeats.** Both the ungrounded and grounded calls are
  sampled once each. LLM output is non-deterministic, so a different run
  could produce a different verdict for the same question. This tool
  measures one observed gap, not a stable rate. Repeating each question N
  times and reporting a distribution would be the natural next step, and is
  explicitly out of scope here.
- **No independent ground truth.** The diff only ever compares the
  ungrounded answer to the grounded answer — it never verifies that the
  grounded answer, or its sources, are themselves correct. A `memory_gap`
  or `memory_conflict` verdict means "these two answers disagree," not "the
  grounded answer is right." If a retrieved source is stale or wrong, the
  tool will confidently and incorrectly blame the model's memory.
- **Cherry-picked question set.** The ~15 questions in `question_set.json`
  were deliberately chosen to include volatile facts (leadership changes,
  pricing, product availability) likely to expose drift. Whatever "gap
  rate" a run produces describes this specific, small, adversarially
  selected set — it is not a claim about LLM memory accuracy in general.
- **No general fuzzy/semantic matching.** Covered above — a few demonstrated
  fields have narrow comparison rules, but every other value still uses exact
  equality. Some remaining `memory_conflict` results may therefore be
  formatting differences rather than substantive disagreements.
- **No inter-rater or human validation of the extractor's own accuracy.**
  The extractor's quote-verification check (`extraction_unverified`) catches
  a hallucinated value with no textual support at all, but it can't catch a
  plausible-looking misreading of a real quote. No second model or human
  pass cross-checks the extractor's own correctness.
- **Grounded answers can still leak parametric knowledge.** The system
  prompt forbids using anything outside the provided sources, but there's no
  automated check confirming the grounded model never blended in outside
  knowledge alongside them. This was spot-checked during the initial
  vertical-slice test (a single hardcoded question, Session 1), not
  verified for every question in a full run.
