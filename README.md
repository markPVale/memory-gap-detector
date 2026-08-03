# Memory Gap Detector

## Why This Matters

A model's parametric memory is a sensor, one that can silently return a
stale, confident-sounding reading instead of flagging that it might be
wrong. Ask an LLM who a company's CEO is, or what a product costs, and it
will answer fluently whether or not its training data is still current. It
doesn't hedge unless prompted to, and even when it does, the surface
confidence of the answer rarely signals how stale the underlying belief
actually is.

That's the same failure mode a physical sensor has when it keeps reporting
its last known value instead of failing loudly. The fix is the same
discipline in both cases: never trust a single reading at face value; get
a second, independently-sourced reading, and treat any disagreement between
them as a signal worth investigating rather than something to average away
or paper over.

This tool applies that discipline to an LLM's own memory. For a set of
questions about facts that change over time (leadership, pricing, funding,
product availability), it asks the model twice: once from memory alone,
once constrained to current web sources. It then diffs the two answers,
field by field. A disagreement isn't just "the model was wrong"; it's
measured, classified, and traced back to the exact source text on both
sides.

## What This Is

A small pipeline that measures the gap between an LLM's parametric memory
(what it "remembers" from training, no search) and a web-grounded answer
(the same question, answered using retrieved current sources). For each
question, it extracts structured facts from both answers and diffs them,
classifying every field as a `match`, `memory_gap` (the model didn't know,
the web does), or `memory_conflict` (the model believes something outdated
or wrong).

This is a portfolio/interview artifact, not a production tool. Scope is
deliberately small: 15 hand-picked questions, one run, flat JSON files, no
database, no UI beyond a markdown report. See "Scope & Limitations" below
for what's deliberately left out and why.

## How It Works

```
Question
  ├─► Ungrounded answer   (memory only, no tools, no search)
  └─► Grounded answer     (Tavily search → answer constrained to those
                            sources only, "Not found in sources" if the
                            sources don't say)
        │
        ▼
  Extract structured fields from BOTH answers
  (hand-defined field list per question, e.g. ["ceo_name"])
        │
        ▼
  Diff field-by-field → verdict per field → worst-case rollup per question
```

The grounded answer is deliberately two separate API calls (search, then a
constrained completion), not one tool-augmented call. See
`docs/methodology.md` for why that distinction matters to the tool's actual
claim: a divergence has to be attributable to the model's memory, not to
synthesis variance between two different call styles.

## Verdicts

Each field gets one of:

- **`match`**: same value, both sides
- **`hedged_match`**: same value, but the model hedged on at least one
  side ("I believe...", "as of my last update..."). This is a clean-looking
  match that isn't actually meaningful, since neither answer fully committed
- **`partial_match`**: the raw values differ, but a narrow, named
  comparator recognized them as the same underlying fact at different
  precision (e.g. `"2025"` vs `"2025-07-21"`, a date given to different
  granularity, not a disagreement). See `docs/methodology.md` for the full
  list of field-specific comparators (dates, `hq_city`, monthly price,
  `business_category`). This is deliberately narrow, not general
  fuzzy/semantic matching.
- **`memory_gap`**: the model did not provide a current value; the grounded
  answer did
- **`memory_conflict`**: the two answers substantively disagree. This also
  fires when the raw values match but one side explicitly says the value
  is no longer current and the other doesn't (e.g. both name the same
  person as CEO, but only one side knows they've since stepped down). A
  stale belief hiding behind an identical-looking string still counts as a
  conflict; the check works in either direction. See `docs/methodology.md`.
  Otherwise, a value marked `former` is evidence about an outdated
  candidate, not an answer to a current-fact question. Two sides that only
  name former values produce `no_data`; a former memory value against a
  current grounded value produces `memory_gap`.
- **`grounded_no_data`**: the model asserted a current value, but the
  grounded sources did not provide one (`"Not found in sources"` territory,
  or only an unrelated former value). Deliberately distinct from
  `memory_conflict`: the sources are silent about the model's candidate,
  not actively contradicting it.
- **`no_data`**: neither side supplied a current value
- **`error`** (several distinct causes: `extraction_failed`,
  `extraction_unverified`, `missing_field`, `duplicate_field`,
  `malformed_field`, `invalid_temporal_status`,
  `inconsistent_temporal_extraction`): something in the pipeline itself
  broke on this field. Never folded into `no_data`/`match`, and never
  hidden behind a question's overall verdict even if another field on the
  same question had a real memory_conflict. See `docs/failure_modes.md`.
- **`call_failed`**: an entire ungrounded/grounded/extraction call raised
  (API error, timeout, empty response). One bad question doesn't take
  down the rest of the run.

## Example Output

From an actual run against the 15-question set:

| Verdict | Count | % of total |
|---|---|---|
| Match | 10 | 67% |
| Hedged Match | 0 | 0% |
| Partial Match | 0 | 0% |
| Memory Gap | 0 | 0% |
| Memory Conflict | 2 | 13% |
| Grounded No Data | 1 | 7% |
| No Data | 1 | 7% |
| Questions With Errors | 1 | 7% |

(A separate, earlier real run on the same question set landed closer to
50/50 match vs. conflict before the field-specific comparators below
existed. LLM output is non-deterministic across runs, and that's a
documented limitation, not a discrepancy to paper over. See
`docs/methodology.md`.)

A couple of the more interesting rows:

```
Where is Anthropic headquartered?
  Ungrounded: hq_city: San Francisco
  Grounded:   hq_city: San Francisco, California (compared by city component)
  Verdict:    match
```
Exact-string comparison used to call this a `memory_conflict` for the same
fact, different formatting. `differ.py` now recognizes `hq_city`
specifically and compares just the city component, so a real comparator
resolves this instead of a human having to eyeball it away.

```
What is Ramp's current valuation?
  Ungrounded: valuation_usd: (extraction_failed), date: (extraction_failed)
  Grounded:   valuation_usd: 44000000000, date: 2026-06
  Verdict:    error
```
The extractor's response for the ungrounded side included explanatory
prose before its JSON, so it failed to parse. It was caught, marked
`extraction_failed`, and isolated to this one question rather than
crashing the run or being silently miscounted as a real verdict.

```
Is Figma a publicly traded company?
  Ungrounded: is_public: true, ipo_date: 2025
  Grounded:   is_public: true, ipo_date: unknown (hedged)
  Verdict:    grounded_no_data
```
`is_public` matched cleanly; `ipo_date` didn't come back from the
grounded sources at all. `grounded_no_data` keeps that distinct from a
real conflict because the sources are silent, not contradicting the model.

## Setup

```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in ANTHROPIC_API_KEY and TAVILY_API_KEY
python -m src.pipeline
```

Output: `output/results.json` (full run detail: raw answers, extracted
fields with quotes, every field diff, auditable back to source text) and
`output/report.md` (the human-readable summary shown above). Both are
gitignored, since they're a single run's output, not the deliverable
itself.

Re-runs during development are cached under `cache/` (also gitignored),
keyed by question + stage + model, so iterating on the diff/report logic
doesn't re-spend API calls on already-answered questions.

## Scope & Limitations

Full detail in `docs/methodology.md` and `docs/failure_modes.md`. In brief:

- Single run, no repeats: one observed gap per question, not a stable rate
- No independent ground truth: the diff compares the two answers to each
  other, never verifies the grounded answer (or its sources) is itself
  correct
- 15 hand-picked, deliberately volatile questions: the "gap rate" this
  produces describes this specific set, not LLM memory in general
- No general fuzzy/semantic matching: a small, named allowlist of
  field-specific comparators (dates, `hq_city`, monthly price,
  `business_category`) catches a few demonstrated false conflicts, but
  everything else is still exact string equality, so some remaining
  `memory_conflict` results are genuine wording differences (e.g. "Sam
  Altman" vs. "Samuel Altman"), not substantive disagreement
- No human validation of the extractor's own accuracy beyond the
  quote-verification check
- One model, one run: no multi-model comparison in this version

## Repository Structure

```
questions/question_set.json   the 15 questions + hand-defined field lists
prompts/                       system prompts for each stage, verbatim
src/
  llm_client.py, search_client.py    thin API wrappers
  ungrounded.py, grounded.py          the two answer-generation stages
  extractor.py                        structured fact extraction
  differ.py                           verdict logic
  cache.py                            on-disk dev cache
  pipeline.py                         orchestration + report generation
output/                         results.json + report.md (gitignored)
docs/
  methodology.md                design rationale, known limitations
  failure_modes.md              the failure-mode checklist this pipeline
                                 was built to defend against
tests/                          regression tests for differ.py's verdict
                                 rules, grounded.py's cache migration, and
                                 pipeline.py's field/summary reporting
```

## License

MIT
