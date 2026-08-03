"""
pipeline.py — orchestrates a full run of the memory-gap-detector.

Flow per question:
    Question -> (ungrounded_answer, grounded_answer) -> RawAnswers
    RawAnswers -> (extract each side) -> ExtractedFields x2
    ExtractedFields x2 -> diff -> DiffResult

This file wires the stages together. The actual logic for each stage lives
in its own module (ungrounded.py, grounded.py, extractor.py, differ.py) —
see CLAUDE.md for the build order. Don't inline that logic here; this file
should stay a thin orchestrator so the pipeline shape stays readable.
"""

import json
from collections import Counter
from pathlib import Path
from datetime import datetime, timezone

import anthropic
import tavily.errors as tavily_errors

from src.ungrounded import get_ungrounded_answer
from src.grounded import get_grounded_answer
from src.extractor import extract_fields
from src.differ import diff_fields, overall_verdict
from src.llm_client import NoTextInResponse, DEFAULT_MODEL

QUESTIONS_PATH = Path("questions/question_set.json")
OUTPUT_PATH = Path("output/results.json")
REPORT_PATH = Path("output/report.md")

# What actually counts as an external-call failure (-> a visible
# "call_failed" result), as opposed to a bug in our own code (which should
# crash loudly, not get mislabeled as call_failed and hidden inside a
# clean-looking report). anthropic.APIError is one clean base class
# covering every Anthropic failure mode (rate limits, timeouts, connection
# errors, 5xxs, ...). tavily-python has no equivalent common base — each
# error type subclasses Exception directly — so its error types are listed
# out individually; ConnectionError/TimeoutError catch raw network failures
# that occur below either SDK's own error wrapping. NoTextInResponse is a
# real external-call outcome too (the model returned nothing usable), not a
# bug in this codebase — see llm_client.py.
EXTERNAL_CALL_ERRORS = (
    anthropic.APIError,
    tavily_errors.BadRequestError,
    tavily_errors.ForbiddenError,
    tavily_errors.InvalidAPIKeyError,
    tavily_errors.KeylessUnsupportedEndpointError,
    tavily_errors.MissingAPIKeyError,
    tavily_errors.UsageLimitExceededError,
    tavily_errors.TimeoutError,
    ConnectionError,
    TimeoutError,
    NoTextInResponse,
)


def load_questions() -> list[dict]:
    """Load and return the question list from question_set.json.

    Returns just the list under the "questions" key - the "_meta" block
    is informational only and not needed by the pipeline.
    """
    with open(QUESTIONS_PATH) as f:
        data = json.load(f)
    return data["questions"]


def run_single_question(question: dict, model_name: str) -> dict:
    """Run one question through the full pipeline and return a result dict.

    Steps:
        1. ungrounded_text = get_ungrounded_answer(question["id"], question["question"], model_name)
        2. grounded_text, sources = get_grounded_answer(question["id"], question["question"], model_name)
        3. ungrounded_fields = extract_fields(question, ungrounded_text, "ungrounded", model_name)
        4. grounded_fields = extract_fields(question, grounded_text, "grounded", model_name)
        5. field_diffs = diff_fields(ungrounded_fields, grounded_fields)
        6. verdict = overall_verdict(field_diffs)

    Steps 1-2 already cache themselves internally (get_ungrounded_answer/
    get_grounded_answer check cache/ before calling out). Extraction
    (steps 3-4) isn't cached — deliberately out of scope, see status.md.
    Both extraction calls use model_name too, the same model the run's
    answers came from — extract_fields() used to default silently to
    llm_client's DEFAULT_MODEL regardless of what model_name run_all() was
    given, which meant the answers and the extraction of those answers
    could quietly be two different models. Fixed by threading model_name
    through explicitly.

    Steps 1-4 each hit an external service (Anthropic or Tavily) and are
    tried individually, not as one block: a raised exception is only caught
    if it's in EXTERNAL_CALL_ERRORS (a real API/network failure), producing
    a visible overall_verdict="call_failed" result instead of crashing
    run_all() — one bad question must not cost the other 14 their results
    (failure_modes.md). Anything else (a KeyError, AttributeError, etc. —
    i.e. a bug in this codebase, not an external failure) is deliberately
    NOT caught here and propagates to crash the run loudly; mislabeling a
    real bug as "call_failed" would hide it inside a clean-looking report
    instead of surfacing it.

    Whatever stage fails, whichever earlier stages already succeeded are
    kept in the returned raw_answers/extracted_fields (never discarded just
    because a later stage failed) — so a call_failed result on, say, the
    second extraction still shows both raw answers, not nothing.

    The result carries more than the strict DiffResult schema
    (question_id/brand/category/field_diffs/overall_verdict): it also keeps
    raw_answers and extracted_fields so every verdict is auditable back to
    its source text (failure_modes.md: "log raw model output alongside
    parsed results for every stage").
    """
    base = {
        "question_id": question["id"],
        "question_text": question["question"],
        "brand": question["brand"],
        "category": question["category"],
    }
    raw_answers: dict = {}
    extracted_fields: dict = {}

    def call_failed(stage: str, exc: Exception) -> dict:
        print(f"  call_failed ({stage}): {question['id']}: {exc!r}")
        return {
            **base,
            "field_diffs": [],
            "overall_verdict": "call_failed",
            "failed_stage": stage,
            "error": repr(exc),
            # Partial evidence from whatever succeeded before this stage,
            # never discarded — None only if nothing had succeeded yet.
            "raw_answers": raw_answers or None,
            "extracted_fields": extracted_fields or None,
            "source_warnings": [],
        }

    try:
        ungrounded_text = get_ungrounded_answer(
            question["id"], question["question"], model_name
        )
    except EXTERNAL_CALL_ERRORS as exc:
        return call_failed("ungrounded_answer", exc)
    raw_answers["ungrounded_text"] = ungrounded_text

    try:
        grounded_text, grounded_sources = get_grounded_answer(
            question["id"], question["question"], model_name
        )
    except EXTERNAL_CALL_ERRORS as exc:
        return call_failed("grounded_answer", exc)
    raw_answers["grounded_text"] = grounded_text
    raw_answers["grounded_sources"] = grounded_sources
    raw_answers["question_id"] = question["id"]
    raw_answers["timestamp"] = datetime.now(timezone.utc).isoformat()
    raw_answers["model_name"] = model_name

    try:
        ungrounded_extracted = extract_fields(
            question, ungrounded_text, "ungrounded", model_name
        )
    except EXTERNAL_CALL_ERRORS as exc:
        return call_failed("extract_ungrounded", exc)
    extracted_fields["ungrounded"] = ungrounded_extracted

    try:
        grounded_extracted = extract_fields(question, grounded_text, "grounded", model_name)
    except EXTERNAL_CALL_ERRORS as exc:
        return call_failed("extract_grounded", exc)
    extracted_fields["grounded"] = grounded_extracted

    field_diffs = diff_fields(ungrounded_extracted, grounded_extracted)
    verdict = overall_verdict(field_diffs)
    source_warnings = _source_quality_warnings(
        grounded_text, grounded_sources, field_diffs
    )

    print(f"  ungrounded: {ungrounded_text}")
    print(f"  grounded:   {grounded_text}")
    print(f"  verdict:    {verdict}")

    return {
        **base,
        "field_diffs": field_diffs,
        "overall_verdict": verdict,
        "raw_answers": raw_answers,
        "extracted_fields": extracted_fields,
        "source_warnings": source_warnings,
    }


def run_all(model_name: str = DEFAULT_MODEL) -> list[dict]:
    """Run the full question set and return a list of DiffResult dicts.

    Deliberately sequential, not parallelized — this is a small, one-off
    run (15 questions x ~4 calls each), and sequential execution makes
    debugging and cache behavior much easier to reason about. Parallelizing
    would be a reasonable next step for a larger question set, not this one.

    Defaults to llm_client's DEFAULT_MODEL, same as every other module
    (ungrounded.py/grounded.py/extractor.py) — this used to hardcode its own
    separate "claude-sonnet-4-6", a model ID that doesn't match any current
    valid one, and drifted from llm_client's actual DEFAULT_MODEL
    ("claude-sonnet-5"). Calling run_all() with no argument (as __main__
    does) would have sent every question's calls to a bad model — likely a
    real API error on every single call, gracefully caught as call_failed
    per-question rather than crashing, but the whole run would have
    produced zero useful data.
    """
    questions = load_questions()
    results = []

    for question in questions:
        print(f"Running: {question['id']} ({question['category']})")
        result = run_single_question(question, model_name)
        results.append(result)

    return results


def write_results(results: list[dict]) -> None:
    """Write the full result list to output/results.json."""
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_timestamp": datetime.now(timezone.utc).isoformat(),
        "results": results,
    }
    with open(OUTPUT_PATH, "w") as f:
        json.dump(payload, f, indent=2)


REAL_VERDICTS = (
    "match",
    "partial_match",
    "memory_gap",
    "memory_conflict",
    "grounded_no_data",
    "no_data",
)
SUBSTANTIVE_BUCKETS = (
    "match",
    "hedged_match",
    "partial_match",
    "memory_gap",
    "memory_conflict",
    "grounded_no_data",
    "no_data",
)


def _has_field_error(result: dict) -> bool:
    """True if ANY field in this question hit a pipeline error, regardless
    of the question's overall_verdict.

    overall_verdict's rollup priority is memory_conflict > memory_gap >
    error > ... , so a question with one conflicting field and one errored
    field reports overall_verdict="memory_conflict" — correct for that
    function's own purpose, but it would make the report's error count
    silently understate real errors if the report only looked at
    overall_verdict. This checks field_diffs directly instead."""
    return any(fd.get("verdict") == "error" for fd in (result.get("field_diffs") or []))


def _has_hedged_match(result: dict) -> bool:
    """True if this question's fields all matched, but at least one side's
    confidence was "hedged" on at least one field — a clean-looking match
    that isn't actually meaningful, since the model never committed to the
    value (failure_modes.md: "don't count a match as meaningful ... if
    either side's confidence was hedged; report these separately")."""
    return any(
        fd.get("ungrounded_confidence") == "hedged" or fd.get("grounded_confidence") == "hedged"
        for fd in (result.get("field_diffs") or [])
    )


def _is_error(result: dict) -> bool:
    """True if this question has ANY error signal — call_failed, or at
    least one field-level `error` — independent of whatever substantive
    verdict it also has. Deliberately NOT mutually exclusive with
    _substantive_bucket(): a question can be both memory_conflict (a real
    disagreement on one field) AND an error (a different field's extraction
    failed). Errors must be counted separately from the match/gap/conflict
    breakdown, not by reassigning the question out of its real verdict —
    the required output for a question that is both is:
        Memory Conflict: 1
        Questions With Errors: 1
        Total: 1
    not "Errors: 1" with the memory_conflict silently dropped to 0.

    Checks overall_verdict == "error" directly, not just _has_field_error():
    overall_verdict() returns "error" for an empty field_diffs list too (its
    own defensive branch for "nothing to compare at all"), and with nothing
    in field_diffs, _has_field_error() would find nothing to scan and
    silently return False. Without this direct check that case wouldn't
    land in any substantive bucket either (not a REAL_VERDICTS value), so
    it would disappear from the report entirely — not miscounted, gone.
    Not reachable with today's question_set.json (every field_list is
    non-empty, so diff_fields() never actually returns []), but the code
    path exists and shouldn't be left unguarded.
    """
    return result["overall_verdict"] not in REAL_VERDICTS or _has_field_error(result)


def _substantive_bucket(result: dict) -> str | None:
    """Return this question's real verdict bucket, or None if it has no
    substantive verdict at all (call_failed, or an overall_verdict of
    "error" with no field_diffs to show — there's no fact-comparison
    outcome to report for either).

    A clean "match" is split into "match" vs "hedged_match" (see
    _has_hedged_match); no other verdict needs that split, since a hedged
    field that disagrees is already memory_gap/memory_conflict/no_data on
    its own merits, not a false clean signal. This is independent of
    _is_error() — a question can land in a substantive bucket here AND
    also count as an error; see _is_error's docstring.
    """
    verdict = result["overall_verdict"]
    if verdict not in REAL_VERDICTS:
        return None
    if verdict == "match" and _has_hedged_match(result):
        return "hedged_match"
    return verdict


def _field_report_bucket(field_diff: dict) -> str:
    """Split a field-level match into meaningful vs. hedged match."""
    if field_diff.get("verdict") == "match" and (
        field_diff.get("ungrounded_confidence") == "hedged"
        or field_diff.get("grounded_confidence") == "hedged"
    ):
        return "hedged_match"
    return field_diff.get("verdict", "error")


def _source_quality_warnings(
    grounded_text: str, grounded_sources: list[dict], field_diffs: list[dict]
) -> list[str]:
    """Return conservative warnings for demonstrably insufficient grounding.

    This does not pretend to score relevance automatically. It only flags
    objective conditions: no retrieved sources, an explicit "Not found in
    sources" answer, or a field whose grounded extraction was unknown while
    the ungrounded side asserted a value.
    """
    warnings = []
    if not grounded_sources:
        warnings.append("no_sources_retrieved")
    if grounded_text.strip().casefold().startswith("not found in sources"):
        warnings.append("grounded_answer_not_found")
    if any(fd.get("verdict") == "grounded_no_data" for fd in field_diffs):
        warnings.append("grounded_field_missing")
    return list(dict.fromkeys(warnings))


def _escape_cell(text: str) -> str:
    """Make arbitrary LLM-produced text safe inside a markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ")


def _format_field_cell(field_diffs: list[dict], value_key: str) -> str:
    """Render every field in a question as "field: value" lines, joined with
    <br> so a multi-field question still fits in one table row. Marks a
    value "(hedged)" inline when its side's confidence was hedged, so a
    reader doesn't need to cross-reference the summary stats to spot it."""
    if not field_diffs:
        return "*(no field data)*"

    confidence_key = value_key.replace("_value", "_confidence")
    temporal_status_key = value_key.replace("_value", "_temporal_status")
    lines = []
    for field_diff in field_diffs:
        value = field_diff.get(value_key)
        display_value = "*(no data)*" if value is None else _escape_cell(str(value))
        if field_diff.get(confidence_key) == "hedged":
            display_value += " *(hedged)*"
        if value_key == "grounded_value" and field_diff.get("comparison_method"):
            method = field_diff["comparison_method"].replace("_", " ")
            display_value += f" *(compared by {method})*"
        if field_diff.get(temporal_status_key) == "former":
            if value_key == "grounded_value":
                display_value += " *(sources say this is no longer current)*"
            else:
                display_value += " *(memory answer says this is no longer current)*"
        lines.append(f"{_escape_cell(field_diff['field'])}: {display_value}")
    return "<br>".join(lines)


def _build_summary_section(results: list[dict]) -> str:
    total = len(results)
    substantive_counts = Counter(
        b for b in (_substantive_bucket(r) for r in results) if b is not None
    )
    error_count = sum(1 for r in results if _is_error(r))

    lines = [
        "## Summary",
        "",
        f"Total questions: {total}",
        "",
        "| Verdict | Count | % of total |",
        "|---|---|---|",
    ]
    for bucket in SUBSTANTIVE_BUCKETS:
        count = substantive_counts.get(bucket, 0)
        pct = (count / total * 100) if total else 0.0
        lines.append(f"| {bucket.replace('_', ' ').title()} | {count} | {pct:.0f}% |")
    error_pct = (error_count / total * 100) if total else 0.0
    lines.append(f"| Questions With Errors | {error_count} | {error_pct:.0f}% |")

    lines.append("")
    lines.append(
        "*Questions With Errors is independent of the verdicts above, not a "
        "slice of them, and can overlap: a question with a real "
        "memory_conflict on one field and a failed extraction on a "
        "different field counts as BOTH memory_conflict=1 above AND a "
        "Questions With Errors=1 — the rows don't sum to Total. It covers "
        "call_failed (a raised API/search exception, no substantive verdict "
        "at all) and any question with at least one field-level `error` "
        "verdict, even if overall_verdict itself looks like a clean "
        "memory_conflict/memory_gap. `Grounded No Data` means the memory side "
        "asserted a value but the retrieved sources did not provide one; it "
        "is deliberately not called a conflict. `Partial Match` means two "
        "compatible date values differed only in precision. See "
        "`output/results.json` for detail. "
        "Hedged Match: every field matched, but the extractor marked at "
        "least one side's confidence \"hedged\" (e.g. \"I believe...\") — the "
        "model didn't actually commit to the value, so it's excluded from "
        "the meaningful Match count.*"
    )
    return "\n".join(lines)


def _build_field_breakdown(results: list[dict]) -> str:
    """Report field-level totals so question rollup does not hide partial results."""
    field_diffs = [
        field_diff
        for result in results
        for field_diff in (result.get("field_diffs") or [])
    ]
    counts = Counter(_field_report_bucket(field_diff) for field_diff in field_diffs)
    buckets = SUBSTANTIVE_BUCKETS + ("error",)
    total = len(field_diffs)

    lines = [
        "## Field-Level Breakdown",
        "",
        f"Total fields: {total}",
        "",
        "| Field Verdict | Count | % of fields |",
        "|---|---|---|",
    ]
    for bucket in buckets:
        count = counts.get(bucket, 0)
        pct = (count / total * 100) if total else 0.0
        lines.append(f"| {bucket.replace('_', ' ').title()} | {count} | {pct:.0f}% |")
    return "\n".join(lines)


def _build_category_breakdown(results: list[dict]) -> str:
    categories = sorted({r["category"] for r in results})

    lines = [
        "## By Category",
        "",
        "| Category | Match | Hedged Match | Partial Match | Memory Gap | Memory Conflict | Grounded No Data | No Data | Errors | Total |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for category in categories:
        rows = [r for r in results if r["category"] == category]
        substantive_counts = Counter(
            b for b in (_substantive_bucket(r) for r in rows) if b is not None
        )
        error_count = sum(1 for r in rows if _is_error(r))
        cells = [str(substantive_counts.get(bucket, 0)) for bucket in SUBSTANTIVE_BUCKETS]
        cells.append(str(error_count))
        # Total is len(rows), not a sum of the cells above — Errors overlaps
        # the substantive columns rather than partitioning alongside them.
        lines.append(f"| {category} | " + " | ".join(cells) + f" | {len(rows)} |")
    return "\n".join(lines)


def _build_results_table(results: list[dict]) -> str:
    lines = [
        "## Results",
        "",
        "| Question | Category | Ungrounded | Grounded | Verdict | Source Warnings |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        ungrounded_cell = _format_field_cell(r["field_diffs"], "ungrounded_value")
        grounded_cell = _format_field_cell(r["field_diffs"], "grounded_value")
        verdict_cell = r["overall_verdict"]
        # overall_verdict alone can't show a mixed case (e.g. a real
        # memory_conflict on one field plus a different field's extraction
        # error) — call_failed/error already say it plainly, so only flag
        # the ones that would otherwise look like a clean substantive verdict.
        if r["overall_verdict"] in REAL_VERDICTS and _has_field_error(r):
            verdict_cell += " *(also has a field error — see results.json)*"
        warnings = r.get("source_warnings") or []
        warning_cell = (
            "<br>".join(_escape_cell(warning.replace("_", " ")) for warning in warnings)
            if warnings
            else "—"
        )
        lines.append(
            f"| {_escape_cell(r['question_text'])} | {r['category']} | "
            f"{ungrounded_cell} | {grounded_cell} | {verdict_cell} | {warning_cell} |"
        )
    return "\n".join(lines)


def write_report(results: list[dict]) -> None:
    """Write a human-readable markdown report to output/report.md: overall
    summary stats, a per-category breakdown, then one table row per question
    (multi-field questions render every field within the row — see
    _format_field_cell).

    Control questions are expected to skew toward "match"; leadership/
    pricing/funding questions toward "memory_gap"/"memory_conflict" — that
    contrast across categories is the point of the tool.
    """
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    sections = [
        "# Memory Gap Detector — Report",
        _build_summary_section(results),
        _build_field_breakdown(results),
        _build_category_breakdown(results),
        _build_results_table(results),
    ]
    with open(REPORT_PATH, "w") as f:
        f.write("\n\n".join(sections) + "\n")


if __name__ == "__main__":
    results = run_all()
    write_results(results)
    write_report(results)
    print(f"Done. {len(results)} questions processed. See {REPORT_PATH}")
