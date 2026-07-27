"""
differ.py — compares ungrounded vs. grounded extractions and produces a
verdict per field and per question.

Verdict rules (from CLAUDE.md):
    both "unknown"                          -> no_data
    ungrounded "unknown", grounded has value -> memory_gap
    values differ                           -> memory_conflict
    values match                            -> match

Two things failure_modes.md calls out that this file must handle, not just
the happy path:
    - fields marked "extraction_status": "extraction_unverified" by
      extractor.py should not be blindly trusted in the diff
    - an ExtractedFields result with "extraction_status": "extraction_failed"
      (from extractor.py) needs its own visible verdict — never silently
      folded into "no_data", which is meant to mean "the model genuinely
      doesn't know," not "the pipeline broke"
"""


def diff_fields(ungrounded: dict, grounded: dict) -> list[dict]:
    """
    Args:
        ungrounded: an ExtractedFields dict from extractor.py, source="ungrounded"
        grounded: an ExtractedFields dict from extractor.py, source="grounded"

    Returns a list of field_diffs:
        [{"field": ..., "ungrounded_value": ..., "grounded_value": ...,
          "verdict": "match" | "memory_gap" | "memory_conflict" | "no_data" | "error"}]

    TODO 1: implemented — a whole-extraction failure returns an error verdict
            for every expected field.
    TODO 2: implemented — fields are paired by name; missing and duplicate
            fields become visible errors instead of being treated as unknown.
    TODO 3: implemented — each valid pair is compared using the documented
            unknown/gap/conflict/match rules.
    TODO 4: implemented — a field with extraction_status "extraction_unverified"
            on either side never reaches _compare_values. A quote that failed
            verification means the value itself isn't trustworthy, so a
            same-looking value could be a coincidence and a differing one
            could be a hallucination either way. Both get the same visible
            error instead of a confident-looking match/gap/conflict.
    """
    failed_sources = [
        result["source"]
        for result in (ungrounded, grounded)
        if result.get("extraction_status") == "extraction_failed"
    ]

    if failed_sources:
        # field_names survives even when extractor.py cannot parse any fields.
        # The fallback supports older ExtractedFields values created before
        # field_names was added.
        field_names = list(
            dict.fromkeys(
                ungrounded.get("field_names", [])
                + grounded.get("field_names", [])
                + [field.get("field") for field in ungrounded.get("fields", [])]
                + [field.get("field") for field in grounded.get("fields", [])]
            )
        )
        field_names = [name for name in field_names if name is not None]

        # Never let an extraction failure disappear as a clean empty result,
        # even if a legacy caller supplies no field-name metadata.
        if not field_names:
            field_names = ["_extraction"]

        return [
            {
                "field": field_name,
                "ungrounded_value": _field_value(ungrounded, field_name),
                "grounded_value": _field_value(grounded, field_name),
                "verdict": "error",
                "error_type": "extraction_failed",
                "failed_sources": failed_sources,
            }
            for field_name in field_names
        ]

    paired_fields, field_diffs = _pair_fields(ungrounded, grounded)

    for field_name, ungrounded_field, grounded_field in paired_fields:
        ungrounded_value = ungrounded_field.get("value")
        grounded_value = grounded_field.get("value")
        field_diffs.append(
            {
                "field": field_name,
                "ungrounded_value": ungrounded_value,
                "grounded_value": grounded_value,
                # Carried through (not used in _compare_values) so a report
                # can tell a "match" apart from a "hedged match" — see
                # failure_modes.md: a match is meaningless if either side
                # never actually committed to the value.
                "ungrounded_confidence": ungrounded_field.get("confidence"),
                "grounded_confidence": grounded_field.get("confidence"),
                "verdict": _compare_values(ungrounded_value, grounded_value),
            }
        )

    return field_diffs


def _compare_values(ungrounded_value: object, grounded_value: object) -> str:
    """Return the substantive diff verdict for one paired field."""
    if grounded_value == "unknown" and ungrounded_value == "unknown":
        return "no_data"
    if ungrounded_value == "unknown" and grounded_value != "unknown":
        return "memory_gap"
    if ungrounded_value != grounded_value:
        return "memory_conflict"
    return "match"


def _pair_fields(
    ungrounded: dict, grounded: dict
) -> tuple[list[tuple[str, dict, dict]], list[dict]]:
    """Pair valid fields by name and return visible errors for bad pairings."""
    ungrounded_by_name, ungrounded_duplicates = _index_fields(ungrounded)
    grounded_by_name, grounded_duplicates = _index_fields(grounded)

    field_names = list(
        dict.fromkeys(
            ungrounded.get("field_names", [])
            + grounded.get("field_names", [])
            + list(ungrounded_by_name)
            + list(grounded_by_name)
        )
    )

    paired_fields = []
    field_diffs = []

    for field_name in field_names:
        ungrounded_field = ungrounded_by_name.get(field_name)
        grounded_field = grounded_by_name.get(field_name)

        duplicate_sources = []
        if field_name in ungrounded_duplicates:
            duplicate_sources.append("ungrounded")
        if field_name in grounded_duplicates:
            duplicate_sources.append("grounded")

        if duplicate_sources:
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "duplicate_field",
                    "error_sources": duplicate_sources,
                }
            )
            continue

        missing_sources = []
        if ungrounded_field is None:
            missing_sources.append("ungrounded")
        if grounded_field is None:
            missing_sources.append("grounded")

        if missing_sources:
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "missing_field",
                    "error_sources": missing_sources,
                }
            )
            continue

        unverified_sources = []
        if ungrounded_field.get("extraction_status") == "extraction_unverified":
            unverified_sources.append("ungrounded")
        if grounded_field.get("extraction_status") == "extraction_unverified":
            unverified_sources.append("grounded")

        if unverified_sources:
            # A quote that failed verification means the value can't be
            # trusted on that side. Don't let it reach _compare_values, where
            # it could produce a confident-looking match/gap/conflict built
            # on a possibly-hallucinated value.
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "extraction_unverified",
                    "error_sources": unverified_sources,
                }
            )
            continue

        malformed_sources = []
        if not isinstance(ungrounded_field.get("value"), str):
            malformed_sources.append("ungrounded")
        if not isinstance(grounded_field.get("value"), str):
            malformed_sources.append("grounded")

        if malformed_sources:
            # extract_fields() only validates that each field entry is *a
            # dict* — it doesn't check the dict actually has a "value" key,
            # or that the value is a string as the documented ExtractedFields
            # shape requires. Without this check, a missing/non-string value
            # (None from .get()) reaches _compare_values as a real value:
            # both sides missing "value" compares None != None -> False ->
            # "match" (a garbage extraction reported as a confident clean
            # match); one side missing compares None != "real value" ->
            # "memory_conflict" (a data-quality problem mislabeled as the
            # model holding a conflicting belief). Neither is acceptable —
            # this must be its own visible error, not a substantive verdict.
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "malformed_field",
                    "error_sources": malformed_sources,
                }
            )
            continue

        paired_fields.append((field_name, ungrounded_field, grounded_field))

    return paired_fields, field_diffs


def _index_fields(extraction: dict) -> tuple[dict[str, dict], set[str]]:
    """Index fields by name without silently overwriting duplicate names."""
    fields_by_name = {}
    duplicates = set()

    for field in extraction.get("fields", []):
        field_name = field.get("field")
        if field_name in fields_by_name:
            duplicates.add(field_name)
        else:
            fields_by_name[field_name] = field

    return fields_by_name, duplicates


def _field_value(extraction: dict, field_name: str) -> object:
    """Return a field value when available; failures and missing fields use None."""
    for field in extraction.get("fields", []):
        if field.get("field") == field_name:
            return field.get("value")
    return None


def overall_verdict(field_diffs: list[dict]) -> str:
    """
    Roll up a list of field-level verdicts into one verdict for the question.

    Priority order (worst case wins): memory_conflict > memory_gap > error >
    no_data > match — i.e. if ANY field conflicts, the question's overall
    verdict is "memory_conflict", even if other fields matched.

    TODO 5: implemented — the highest-priority field verdict becomes the
            question's overall verdict.
    """
    priority = {
        "match": 0,
        "no_data": 1,
        "error": 2,
        "memory_gap": 3,
        "memory_conflict": 4,
    }

    if not field_diffs:
        return "error"

    worst_verdict = "match"

    for field_diff in field_diffs:
        verdict = field_diff["verdict"]

        if priority[verdict] > priority[worst_verdict]:
            worst_verdict = verdict

    return worst_verdict
