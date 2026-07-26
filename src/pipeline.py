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
from pathlib import Path
from datetime import datetime, timezone

from src.ungrounded import get_ungrounded_answer
from src.grounded import get_grounded_answer

# from src.extractor import extract_fields
# from src.differ import diff_fields, overall_verdict

QUESTIONS_PATH = Path("questions/question_set.json")
OUTPUT_PATH = Path("output/results.json")
REPORT_PATH = Path("output/report.md")


def load_questions() -> list[dict]:
    """Load and return the question list from question_set.json.

    Returns just the list under the "questions" key - the "_meta" block
    is informational only and not needed by the pipeline.
    """
    with open(QUESTIONS_PATH) as f:
        data = json.load(f)
    return data["questions"]


def run_single_question(question: dict, model_name: str) -> dict:
    """Run one question through the full pipeline and return a DiffResult.

    Steps (fill in as each session's module becomes available):
        1. ungrounded_text = get_ungrounded_answer(question["id"], question["question"], model_name)
        2. grounded_text, sources = get_grounded_answer(question["id"], question["question"], model_name)
        3. ungrounded_fields = extract_fields(question, ungrounded_text, source="ungrounded")
        4. grounded_fields = extract_fields(question, grounded_text, source="grounded")
        5. field_diffs = diff_fields(ungrounded_fields, grounded_fields)
        6. verdict = overall_verdict(field_diffs)

    Steps 1-2 already cache themselves internally (get_ungrounded_answer/
    get_grounded_answer check cache/ before calling out), keyed on
    (question["id"], stage_name, model_name), so repeated runs while
    iterating on differ.py don't re-spend API calls on those two stages.
    Extraction (steps 3-4) isn't cached yet — deliberately out of scope
    for Session 3, see status.md.

    TODO(session 1): implement steps 1-2 only, print raw text, return early.
    TODO(session 2): implement steps 3-4 once extractor.py exists.
    TODO(session 3): implement steps 5-6 once differ.py exists.
    """
    ungrounded_text = get_ungrounded_answer(question["id"], question["question"], model_name)
    grounded_text, grounded_sources = get_grounded_answer(
        question["id"], question["question"], model_name
    )

    print(f"  ungrounded: {ungrounded_text}")
    print(f"  grounded:   {grounded_text}")
    print(f"  sources:    {grounded_sources}")

    return {
        "question_id": question["id"],
        "ungrounded_text": ungrounded_text,
        "grounded_text": grounded_text,
        "grounded_sources": grounded_sources,
    }


def run_all(model_name: str = "claude-sonnet-4-6") -> list[dict]:
    """Run the full question set and return a list of DiffResult dicts.

    Deliberately sequential, not parallelized — this is a small, one-off
    run (15 questions x ~4 calls each), and sequential execution makes
    debugging and cache behavior much easier to reason about. Parallelizing
    would be a reasonable next step for a larger question set, not this one.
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


def write_report(results: list[dict]) -> None:
    """Write a human-readable markdown table to output/report.md.

    TODO(session 4): one row per question:
        | Question | Category | Ungrounded | Grounded | Verdict |
    Also compute and print summary stats at the top:
        - % match / memory_gap / memory_conflict / no_data, overall
        - Same breakdown split by category (control questions should skew
          toward "match"; leadership/pricing/funding should skew toward
          "conflict" or "gap" — that contrast is the point of the tool)
    """
    raise NotImplementedError("Build this in Session 4.")


if __name__ == "__main__":
    results = run_all()
    write_results(results)
    write_report(results)
    print(f"Done. {len(results)} questions processed. See {REPORT_PATH}")