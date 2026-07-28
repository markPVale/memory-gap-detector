# Project Brief: Memory Gap Detector

Paste this whole file to Claude Code as the first message, or save as `CLAUDE.md`
in the repo root so it's picked up automatically.

## What this is

A tool that measures the gap between an LLM's parametric memory (what it
"remembers" from training, no search) and a web-grounded answer (same question,
answered using retrieved current sources). For each question, we extract
structured facts from both answers and diff them, classifying each as a
`match`, `memory_gap` (model didn't know, web does), or `memory_conflict`
(model believes something outdated or wrong).

This is a portfolio/interview artifact, not a production tool. Scope is
deliberately small: ~15 questions, one run, flat JSON files, no database,
no UI beyond a markdown/HTML report.

## How I want to work (important — read before writing code)

I'm building this to learn, not just to have it exist. For each session below:
1. Before writing a file, explain your approach and why, in 3-5 sentences.
2. For `extractor.py` and `differ.py` specifically — the two most interesting
   files — implement only after I've shared my own draft attempt, and frame
   your version as a refinement of mine, explaining what changed and why.
3. Ask me clarifying questions about design choices rather than assuming
   defaults, especially around prompt wording and the diff verdict rules.
4. Keep functions small and commented well enough that I can read the file
   cold in six months and still explain it in an interview.

## Repository structure

```
memory-gap-detector/
├── README.md
├── LICENSE                      # MIT
├── .env.example
├── .gitignore
├── requirements.txt
├── questions/
│   └── question_set.json        # already written, provided separately
├── prompts/
│   ├── ungrounded_system.txt
│   ├── grounded_system.txt
│   └── extractor_system.txt
├── src/
│   ├── llm_client.py            # thin wrapper around the LLM API
│   ├── search_client.py          # thin wrapper around the web search API
│   ├── ungrounded.py            # runs the "answer from memory only" call
│   ├── grounded.py               # runs web search + "answer from sources only"
│   ├── extractor.py              # structured-fact extraction (build 2nd)
│   ├── differ.py                  # match/gap/conflict logic (build 2nd)
│   ├── cache.py                    # on-disk cache keyed by question+stage+model
│   └── pipeline.py                  # orchestrates the whole run (skeleton provided)
├── cache/                        # gitignored, populated at runtime
├── output/
│   ├── results.json
│   └── report.md
├── tests/
│   └── test_differ.py
└── docs/
    └── methodology.md
```

## State model (the data shapes — implement these as dataclasses or TypedDicts)

```python
Question = {
    "id": str, "question": str, "brand": str,
    "category": str, "field_list": list[str],
}

RawAnswers = {
    "question_id": str, "ungrounded_text": str, "grounded_text": str,
    "grounded_sources": list[{"title": str, "url": str, "content": str}],
    "timestamp": str, "model_name": str,
}

ExtractedFields = {
    "question_id": str, "source": "ungrounded" | "grounded",
    "fields": [
        {"field": str, "value": str, "confidence": str, "quote": str}
    ],
}

DiffResult = {
    "question_id": str, "brand": str, "category": str,
    "field_diffs": [
        {"field": str, "ungrounded_value": str, "grounded_value": str,
         "verdict": "match" | "partial_match" | "memory_gap" |
                    "memory_conflict" | "grounded_no_data" | "no_data"}
    ],
    "overall_verdict": str,
}
```

## Prompts (put these verbatim in prompts/*.txt)

### prompts/ungrounded_system.txt
```
You are answering from your own training knowledge only. Do not mention
that you lack real-time data, do not hedge with disclaimers, and do not
say you're unsure how current your information is. Give your single best
answer as if this were the only chance to answer. If you are not fully
certain, still commit to your best answer rather than refusing.
```

### prompts/grounded_system.txt
```
Answer the question using ONLY the information in the sources below.
Do not use any other knowledge you may have. If the sources don't
contain the answer, say "Not found in sources" rather than guessing.

SOURCES:
{sources}
```
(`{sources}` gets filled in with numbered title+snippet pairs at call time)

### prompts/extractor_system.txt
```
You extract structured facts from a text answer. You will be given a
question, the fields to extract, and an answer to extract them from.

Rules:
- Extract only what the answer actually states. Do not infer or fill in
  from outside knowledge.
- For each field, return: the value, a confidence label, and a short
  verbatim quote from the answer that supports it.
- The quote must be one exact, contiguous substring of the answer. Never
  combine separate passages, insert ellipses, remove citation markers, or
  paraphrase. If no single verbatim substring supports the value, use value
  "unknown" and an empty quote.
- Confidence labels:
  - "stated" — answer directly and clearly gives this value
  - "hedged" — answer gives a value but with uncertainty language
    ("I believe," "possibly," "as of my last update")
  - "unknown" — answer does not address this field at all, or explicitly
    says it doesn't know
- Normalize dates to YYYY-MM-DD or YYYY-MM if only month/year is given.
- If a field doesn't apply to this answer, still include it with
  value "unknown" and an empty quote.
- Output valid JSON only. No prose before or after.

FIELDS TO EXTRACT: {field_list}
QUESTION: {question}
ANSWER: {answer_text}

OUTPUT FORMAT:
{
  "fields": [
    {"field": "<name>", "value": "<value or unknown>",
     "confidence": "stated|hedged|unknown", "quote": "<verbatim snippet>"}
  ]
}
```

## Diff verdict rules (for differ.py — I'll draft this myself first, but here's the target logic)

```
if grounded.value == "unknown" and ungrounded.value == "unknown":
    verdict = "no_data"
elif ungrounded.value == "unknown" and grounded.value != "unknown":
    verdict = "memory_gap"
elif grounded.value == "unknown":
    verdict = "grounded_no_data"
elif ungrounded.value != grounded.value:
    verdict = "memory_conflict"
else:
    verdict = "match"
```
`overall_verdict` for a question = worst case across its fields, in the
priority order: memory_conflict > memory_gap > error > grounded_no_data >
no_data > partial_match > match. Field-level pipeline errors are also counted
separately in the report.

## Session plan (do NOT jump ahead — build in this order)

**Session 1 — scaffold + vertical slice.** Set up repo structure, `.env.example`,
`requirements.txt`, `llm_client.py`. Build `ungrounded.py` and `grounded.py` for
ONE hardcoded question, printing raw text only. No extraction, no diffing yet.
Explain the API call structure (retries, timeouts, error handling) before I
accept the file.

**Session 2 — extraction (I draft first).** I'll share my own attempt at
`extractor.py` and a hand-written field_list for 2-3 questions from
`question_set.json`. Refine my draft; don't replace it wholesale.

**Session 3 — diffing + caching.** Read `docs/failure_modes.md` before starting
this session — it's the checklist of defenses to build in here, not an
afterthought. I'll draft `differ.py`'s verdict logic myself first. Build
`cache.py` (keyed by `question_id + stage + model_name`, flat JSON files under
`cache/`). Wire caching into `ungrounded.py` and `grounded.py` so re-runs
during development don't burn API calls. Every stage failure gets its own
visible verdict (`extraction_failed`, `extraction_unverified`, `call_failed`)
— never silently coerced into `unknown` or `no_data`.

**Session 4 — pipeline + report.** Wire everything together in `pipeline.py`
(skeleton provided separately — fill in the TODOs, don't restructure it
without discussing why). Generate `output/results.json` and a simple
`output/report.md` table: question | category | ungrounded | grounded | verdict.

## Explicit scope guardrails — do not build these

- No web frontend or dashboard — markdown/HTML report table is enough
- No database — flat JSON files under `output/` and `cache/`
- No dynamic/generic field-schema inference — field lists are hand-defined
  per question in `question_set.json`, and that's a deliberate, stated
  scope choice, not a shortcut to fix later
- No multi-model comparison in v1 — one model, one run
- No auth, no multi-user, no persistence beyond the single run's output

## After the build

Write `docs/methodology.md` covering: why schemas are hand-defined, how
dates are normalized, what counts as a "match" for partial-agreement cases,
and known limitations (small question set, single model, single run, no
inter-rater/human validation of the extractor's own accuracy).

README should open with a "Why This Matters" section connecting this to the
sensor project's core theme: a model's parametric memory is a sensor that
can silently return a stale, confident-sounding reading. Same discipline,
different sensor.
