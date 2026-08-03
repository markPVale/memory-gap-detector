"""
extractor.py — pulls structured facts out of a free-text LLM answer.

Uses the extractor prompt in prompts/extractor_system.txt (see CLAUDE.md
for the exact prompt text) to ask an LLM to return structured JSON:
field name, value, confidence, temporal_status, and a verbatim quote
supporting it. temporal_status ("current"/"former"/"not_applicable") is
NOT validated here — differ.py owns that check (see its VALID_TEMPORAL_
STATUSES and the "invalid_temporal_status"/"inconsistent_temporal_
extraction" error types), the same way it already owns validating that
"value" is a string. This file's only temporal-specific responsibility is
verifying "temporal_quote" the same way it already verifies "quote": a
"former" claim with no verbatim textual support is exactly as untrustworthy
as a hallucinated value, so it gets the same extraction_unverified
treatment, not a silent pass.
"""

import json
import re
from src.llm_client import get_completion, DEFAULT_MODEL  # your plain completion function

EXTRACTOR_PROMPT_PATH = "prompts/extractor_system.txt"

_CODE_FENCE_PATTERN = re.compile(
    r"```\s*(?:json)?\s*\n(.*?)\n?```", re.DOTALL | re.IGNORECASE
)


def extract_fields(
    question: dict, answer_text: str, source: str, model_name: str = DEFAULT_MODEL
) -> dict:
    """
    Args:
        question: one entry from question_set.json (has "question" and "field_list")
        answer_text: the raw ungrounded or grounded answer to extract from
        source: "ungrounded" or "grounded" — gets stamped onto the result
        model_name: the model to extract with. Callers should pass the same
            model_name used for the ungrounded/grounded answer calls — this
            project runs one model per run (see CLAUDE.md scope), and
            defaulting silently to DEFAULT_MODEL here would extract with a
            different model than the one actually being measured.

    Returns an ExtractedFields dict:
        {"question_id": ..., "source": ..., "fields": [ {field, value, confidence, quote}, ... ]}
    """

    # Keep reusable extraction instructions in the system message and put
    # per-call data in the user message.
    system_prompt = _load_prompt_template()
    field_names = ", ".join(question["field_list"])
    user_prompt = (
        f"FIELDS TO EXTRACT: {field_names}\n\n"
        f"QUESTION: {question['question']}\n\n"
        f"ANSWER: {answer_text}"
    )

    raw_response = get_completion(
        system=system_prompt,
        user=user_prompt,
        model=model_name,
    )

    # 3. A malformed extractor response is a pipeline failure, not an
    # "unknown" answer. Tolerate a complete Markdown code fence, but keep the
    # original response so any genuine failure remains auditable.
    try:
        json_text = _strip_code_fence(raw_response)
        extracted = json.loads(json_text)
    except (json.JSONDecodeError, TypeError) as exc:
        return _extraction_failed(question, source, raw_response, str(exc))

    if (
        not isinstance(extracted, dict)
        or not isinstance(extracted.get("fields"), list)
        or not all(isinstance(field, dict) for field in extracted["fields"])
    ):
        return _extraction_failed(
            question,
            source,
            raw_response,
            'expected a JSON object containing a "fields" list of objects',
        )

    # 4. Verify the model's evidence rather than trusting a plausible-looking
    # quote. Keep its value for auditability, but differ.py must exclude fields
    # marked extraction_unverified from match/gap/conflict decisions.
    #
    # A "former" temporal_status gets the same treatment via "temporal_quote":
    # a claim that a value is no longer current is itself a claim that needs
    # textual support, not just the value's own quote (that quote only proves
    # the VALUE was said, not that it was said to be outdated).
    for field in extracted["fields"]:
        quote = field.get("quote")
        quote_verified = isinstance(quote, str) and _verify_quote(quote, answer_text)

        temporal_quote_verified = True
        if field.get("temporal_status") == "former":
            temporal_quote = field.get("temporal_quote")
            temporal_quote_verified = isinstance(temporal_quote, str) and bool(
                temporal_quote
            ) and _verify_quote(temporal_quote, answer_text)

        if not quote_verified or not temporal_quote_verified:
            field["extraction_status"] = "extraction_unverified"

    # 5. Stamp the extraction with enough context for the diffing stage to
    # identify which question and answer type these fields came from.
    return {
        "question_id": question["id"],
        "source": source,
        "field_names": question["field_list"],
        "fields": extracted["fields"],
    }


def _extraction_failed(
    question: dict, source: str, raw_output: object, reason: str
) -> dict:
    """Return an auditable failure result for unusable extractor output."""
    print(f"Extractor output failed validation: {reason}; raw output: {raw_output!r}")
    return {
        "question_id": question["id"],
        "source": source,
        "field_names": question["field_list"],
        "fields": [],
        "extraction_status": "extraction_failed",
        "raw_output": raw_output,
    }


def _load_prompt_template() -> str:
    """Read prompts/extractor_system.txt and return it as a string."""
    with open(EXTRACTOR_PROMPT_PATH) as f:
        template = f.read()
    return template


def _verify_quote(quote: str, answer_text: str) -> bool:
    """Check that `quote` actually appears in `answer_text`, verbatim."""
    return quote in answer_text


def _strip_code_fence(text: str) -> str:
    """Extract the JSON body from a Markdown code fence, tolerating prose
    the model added before/after it (e.g. "I don't have the exact date, so
    I'll mark it unknown.\n\n```json\n{...}\n```" — a real captured
    extractor response that used to fail here: the old version required
    the ENTIRE trimmed response to start and end with the fence, so any
    surrounding prose meant it fell through unchanged and failed to
    parse as JSON, marked extraction_failed even though a single
    well-formed JSON block was right there).

    If the response contains no candidate JSON fence at all, return it
    unchanged (the normal "bare JSON" case the prompt asks for). If it
    contains more than one candidate (a fence with no language tag, or
    "json"/"JSON"/etc.), refuse to guess which one is the real answer —
    return the text unchanged so it fails to parse as JSON and surfaces as
    extraction_failed, rather than silently picking the wrong block. A
    fence tagged as something else entirely (e.g. ```python) isn't a JSON
    candidate and doesn't count against this — only ambiguity between
    plausible JSON blocks matters here, not the mere presence of other
    fenced content in the response.
    """
    stripped = text.strip()
    matches = _CODE_FENCE_PATTERN.findall(stripped)
    if len(matches) == 1:
        return matches[0].strip()
    return stripped
