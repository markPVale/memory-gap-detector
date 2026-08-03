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

A third case, added after the first real run: either side can say a value
is explicitly superseded ("temporal_status": "former" from extractor.py),
not just silent about it. Without this, a stale belief that happens to name
the same value the other side calls former (e.g. both say "Linda
Yaccarino" — one as current CEO, one as the person who just stepped down)
reads as a clean "match". That's wrong: one side is confidently wrong about
the value still being current, which is exactly what memory_conflict means.
The check is symmetric: when one side treats the same candidate as current
and the other calls it former, the result is a conflict in either direction.
Otherwise a former candidate is treated as unavailable for answering the
current-fact question, then the ordinary unknown/gap/conflict/match rules
run on the remaining effective values. See _compare_values.

temporal_status itself is validated here, not trusted from extractor.py: a
missing or garbled value defaulting silently to "no signal" would recreate
the exact bug this feature exists to close, just through a different door
(VALID_TEMPORAL_STATUSES, "invalid_temporal_status" below). A value of
"unknown" paired with temporal_status "former" is also rejected as a
distinct, visible error ("inconsistent_temporal_extraction") rather than
falling into "grounded_no_data" — "former" with no named value would
silently discard the one thing this feature is meant to preserve: that a
claim was actively contradicted, not just unconfirmed.
"""

import re


DATE_FIELDS = {"date", "ipo_date", "shutdown_date"}
PRICE_FIELDS = {"price_usd_per_month", "monthly_month_to_month_price_usd"}
VALID_TEMPORAL_STATUSES = {"current", "former", "not_applicable"}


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
        ungrounded_status = ungrounded_field.get("temporal_status")
        grounded_status = grounded_field.get("temporal_status")
        verdict = _compare_values(
            field_name, ungrounded_value, grounded_value, ungrounded_status, grounded_status
        )
        field_diff = {
            "field": field_name,
            "ungrounded_value": ungrounded_value,
            "grounded_value": grounded_value,
            # Carried through (not used in value comparison) so a report can
            # tell a "match" apart from a "hedged match".
            "ungrounded_confidence": ungrounded_field.get("confidence"),
            "grounded_confidence": grounded_field.get("confidence"),
            # Carried through the same way, for the same reason: a report
            # can flag "grounded sources say this is no longer current" even
            # on a field whose raw values still string-compare equal.
            "ungrounded_temporal_status": ungrounded_status,
            "grounded_temporal_status": grounded_status,
            "verdict": verdict,
        }
        if ungrounded_value != grounded_value and verdict in ("match", "partial_match"):
            field_diff["comparison_method"] = _comparison_method(field_name)
        field_diffs.append(field_diff)

    expected_order = list(
        dict.fromkeys(
            ungrounded.get("field_names", [])
            + grounded.get("field_names", [])
            + [field_diff["field"] for field_diff in field_diffs]
        )
    )
    order_index = {field_name: index for index, field_name in enumerate(expected_order)}
    field_diffs.sort(key=lambda field_diff: order_index[field_diff["field"]])

    return field_diffs


def _compare_values(
    field_name: str,
    ungrounded_value: object,
    grounded_value: object,
    ungrounded_status: object = None,
    grounded_status: object = None,
) -> str:
    """Return the substantive verdict using conservative, field-specific rules."""
    # If both sides name the exact same candidate but disagree about whether
    # it is still current, that disagreement is substantive even though the
    # raw strings match. Keep this deliberately exact: a broader equivalence
    # decision belongs in a named field comparator, not in temporal logic.
    if (
        ungrounded_value == grounded_value
        and (ungrounded_status == "former") != (grounded_status == "former")
    ):
        return "memory_conflict"

    # A former candidate is useful evidence, but it does not answer a question
    # asking for the current fact. Treat it as unknown for the ordinary value
    # comparison. This prevents a former CEO from creating a memory_gap when
    # neither side actually names the current CEO, or a clean match when both
    # sides merely agree about the same former CEO.
    effective_ungrounded = (
        "unknown" if ungrounded_status == "former" else ungrounded_value
    )
    effective_grounded = "unknown" if grounded_status == "former" else grounded_value

    return _compare_current_values(field_name, effective_ungrounded, effective_grounded)


def _compare_current_values(
    field_name: str, ungrounded_value: object, grounded_value: object
) -> str:
    """Compare values after temporal status has been resolved."""
    if grounded_value == "unknown" and ungrounded_value == "unknown":
        return "no_data"
    if ungrounded_value == "unknown" and grounded_value != "unknown":
        return "memory_gap"
    if grounded_value == "unknown":
        return "grounded_no_data"
    if ungrounded_value == grounded_value:
        return "match"

    if field_name in DATE_FIELDS:
        return _compare_dates(ungrounded_value, grounded_value)
    if field_name == "hq_city":
        return _compare_hq_city(ungrounded_value, grounded_value)
    if field_name in PRICE_FIELDS:
        return _compare_monthly_price(ungrounded_value, grounded_value)
    if field_name == "business_category":
        return _compare_business_category(ungrounded_value, grounded_value)

    return "memory_conflict"


def _comparison_method(field_name: str) -> str:
    """Describe the targeted comparator used when unequal raw values agree."""
    if field_name in DATE_FIELDS:
        return "date_precision"
    if field_name == "hq_city":
        return "city_component"
    if field_name in PRICE_FIELDS:
        return "monthly_price"
    if field_name == "business_category":
        return "business_category_alias"
    return "exact"


def _compare_dates(ungrounded_value: object, grounded_value: object) -> str:
    """Treat compatible YYYY / YYYY-MM / YYYY-MM-DD precision as a partial match."""
    date_pattern = re.compile(r"^\d{4}(?:-\d{2})?(?:-\d{2})?$")
    if not isinstance(ungrounded_value, str) or not isinstance(grounded_value, str):
        return "memory_conflict"
    if not date_pattern.fullmatch(ungrounded_value) or not date_pattern.fullmatch(
        grounded_value
    ):
        return "memory_conflict"

    shorter, longer = sorted((ungrounded_value, grounded_value), key=len)
    if longer.startswith(shorter + "-"):
        return "partial_match"
    return "memory_conflict"


def _compare_hq_city(ungrounded_value: object, grounded_value: object) -> str:
    """Compare only the city component because the field is explicitly hq_city."""
    if not isinstance(ungrounded_value, str) or not isinstance(grounded_value, str):
        return "memory_conflict"
    ungrounded_city = ungrounded_value.split(",", 1)[0].strip().casefold()
    grounded_city = grounded_value.split(",", 1)[0].strip().casefold()
    return "match" if ungrounded_city == grounded_city else "memory_conflict"


def _compare_monthly_price(ungrounded_value: object, grounded_value: object) -> str:
    """Compare the first stated numeric monthly price, ignoring display wording."""
    if not isinstance(ungrounded_value, str) or not isinstance(grounded_value, str):
        return "memory_conflict"

    def first_amount(value: str) -> str | None:
        match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)", value.replace(",", ""))
        return match.group(1) if match else None

    ungrounded_amount = first_amount(ungrounded_value)
    grounded_amount = first_amount(grounded_value)
    if ungrounded_amount is None or grounded_amount is None:
        return "memory_conflict"
    return "match" if ungrounded_amount == grounded_amount else "memory_conflict"


def _compare_business_category(
    ungrounded_value: object, grounded_value: object
) -> str:
    """Normalize only the demonstrated fintech/financial-technology synonym."""
    if not isinstance(ungrounded_value, str) or not isinstance(grounded_value, str):
        return "memory_conflict"

    def category(value: str) -> str | None:
        normalized = value.casefold().replace("-", " ")
        if "fintech" in normalized or "financial technology" in normalized:
            return "fintech"
        return None

    ungrounded_category = category(ungrounded_value)
    grounded_category = category(grounded_value)
    if ungrounded_category is None or grounded_category is None:
        return "memory_conflict"
    return "match" if ungrounded_category == grounded_category else "memory_conflict"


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

        invalid_temporal_sources = []
        if ungrounded_field.get("temporal_status") not in VALID_TEMPORAL_STATUSES:
            invalid_temporal_sources.append("ungrounded")
        if grounded_field.get("temporal_status") not in VALID_TEMPORAL_STATUSES:
            invalid_temporal_sources.append("grounded")

        if invalid_temporal_sources:
            # A missing/garbled temporal_status must not silently degrade to
            # "no signal" — that's exactly how the original false-match bug
            # could recur through a different door. Surface it instead of
            # guessing what the extractor meant.
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "invalid_temporal_status",
                    "error_sources": invalid_temporal_sources,
                }
            )
            continue

        inconsistent_sources = []
        if (
            ungrounded_field.get("value") == "unknown"
            and ungrounded_field.get("temporal_status") == "former"
        ):
            inconsistent_sources.append("ungrounded")
        if (
            grounded_field.get("value") == "unknown"
            and grounded_field.get("temporal_status") == "former"
        ):
            inconsistent_sources.append("grounded")

        if inconsistent_sources:
            # "former" with no named value is self-contradictory — you can't
            # say a value is no longer current without naming what it was.
            # The extractor prompt requires naming the last-known value
            # whenever it marks something "former" specifically to avoid
            # this combination, but this is a defensive backstop in case the
            # model doesn't comply: without it, this would silently fall
            # into "grounded_no_data" (or "no_data"), discarding the one
            # thing this feature exists to preserve — that a claim was
            # actively contradicted, not just unconfirmed.
            field_diffs.append(
                {
                    "field": field_name,
                    "ungrounded_value": _field_value(ungrounded, field_name),
                    "grounded_value": _field_value(grounded, field_name),
                    "verdict": "error",
                    "error_type": "inconsistent_temporal_extraction",
                    "error_sources": inconsistent_sources,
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
    grounded_no_data > no_data > partial_match > match.

    TODO 5: implemented — the highest-priority field verdict becomes the
            question's overall verdict.
    """
    priority = {
        "match": 0,
        "partial_match": 1,
        "no_data": 2,
        "grounded_no_data": 3,
        "error": 4,
        "memory_gap": 5,
        "memory_conflict": 6,
    }

    if not field_diffs:
        return "error"

    worst_verdict = "match"

    for field_diff in field_diffs:
        verdict = field_diff["verdict"]

        if priority[verdict] > priority[worst_verdict]:
            worst_verdict = verdict

    return worst_verdict
