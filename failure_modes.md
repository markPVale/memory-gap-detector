# Failure Modes

This tool measures a gap between two LLM answers. That measurement is only as
trustworthy as the pipeline producing it — and every stage can fail in a way
that's either loud (crashes, easy to catch) or quiet (produces a clean-looking
wrong number, easy to miss). The quiet failures matter more. This document is
the checklist Session 3 builds defenses against, and it's also the connective
tissue to the sensor project: the same discipline of distinguishing "the
component is dead" from "the component is quietly lying" applies here to
extraction and diffing, not just to hardware.

## 1. LLM call failures (handle, don't dwell on)

- [ ] API timeout / rate limit — retry with exponential backoff
- [ ] Empty or malformed response — treat as a failed call, not a valid
      "unknown" answer (these are different failure modes; don't conflate them)

## 2. Model non-cooperation

- [ ] **Ungrounded call still hedges** despite the "commit to your best
      answer" instruction. Log a `hedge_detected` flag (simple heuristic:
      does the answer contain phrases like "I don't have real-time data" or
      "as an AI") separately from a genuine `unknown` extraction. A dodge is
      a different signal than an absent belief.
- [ ] **Grounded call silently blends in outside knowledge** instead of using
      only the provided sources. No fully automatic check for this — spot-check
      manually: read 3-4 grounded answers and confirm they only reflect the
      source snippets given. This is the most dangerous failure in the
      pipeline because it invisibly contaminates the baseline you're diffing
      against.
- [ ] **Non-determinism across runs** — same question, different answer on a
      re-run. Don't treat a single run as ground truth. State this as a known
      limitation in methodology.md rather than fixing it (fixing it properly
      means multiple runs per question, out of scope for this build).

## 3. Extraction failures (the layer to be most suspicious of)

- [ ] **Hallucinated value not actually in the source text.** Defense: verify
      the extractor's `quote` field is an actual substring of the answer text
      it was extracting from. If it isn't, mark that field's extraction as
      `extraction_unverified`, don't silently trust it.
- [ ] **Invalid JSON from the extractor.** Defense: parse with try/except,
      log the raw output on failure, mark the field as `extraction_failed`.
      Never let a parse failure crash the whole pipeline run — one bad
      question shouldn't take down the other 14.
- [ ] **Inconsistent formatting between the two extractions of the same fact**
      (e.g. "Sam Altman" vs "Samuel Altman", "2024-01" vs "January 2024").
      This creates false conflicts that are really just formatting noise, not
      real memory disagreement. Defense: normalize dates in the extractor
      prompt itself (already specified); for names/other free text, do a
      final eyeball pass on the report before treating any stat as final —
      full automated fuzzy-matching is out of scope for this build, but note
      it as a known gap.

## 4. Diff logic failures (false signal, both directions)

- [ ] **False conflict from formatting**, not substance — see above.
- [ ] **False match from vagueness** — if both sides extract a vague value
      (e.g. "a well-known company") they'll match trivially while telling you
      nothing. Defense: don't count a `match` as meaningful in summary stats
      if either side's confidence was `hedged`; report these separately.
- [ ] **No independent ground-truth check.** The diff only compares ungrounded
      vs. grounded to each other — it never verifies the grounded answer is
      itself correct. If retrieved sources are stale or wrong, the tool
      produces a confident but false measurement. State this limitation
      explicitly in methodology.md; do not imply the grounded side is truth.

## 5. Question-set / measurement validity

- [ ] **Cherry-picked questions.** This question set was deliberately chosen
      to include volatile facts likely to expose drift. The resulting "gap
      rate" describes this specific set, not LLMs in general. Say so plainly.
- [ ] **Irrelevant search results.** If retrieved snippets don't address the
      question, "Not found in sources" is correct grounded behavior, not a
      bug. Distinguish this in the report from an actual extraction failure —
      they should never be lumped into the same verdict bucket.

## 6. Silent failure (the meta-category — most important)

The most dangerous outcome isn't any single bug above — it's the pipeline
completing successfully and producing a clean, presentable report that quietly
contains garbage. A crash is obvious. A wrong number in an authoritative-
looking table is what actually damages credibility if someone examines it
closely.

Defenses to build in explicitly (Session 3):
- [ ] Every stage failure gets its own visible verdict (`extraction_failed`,
      `extraction_unverified`, `call_failed`) — never silently coerced into
      `unknown` or `no_data`, which are meant to represent genuine answers,
      not pipeline errors.
- [ ] Log raw model output alongside parsed results for every stage, so any
      result can be audited back to its source text.
- [ ] The final report should show an `errors` count separately from the
      match/gap/conflict breakdown, so a run with several silent failures
      doesn't get presented as if it were clean.

## The one-line framing for README / interviews

"A model's parametric memory is a sensor that can silently return a
plausible, confident, wrong reading. The extraction and diff layers of this
tool have exactly the same failure mode — and the same fix: never trust a
component's output without a way to verify it's telling the truth, and never
let a quiet failure look like a valid answer."