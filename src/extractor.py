"""
extractor.py — pulls structured facts out of a free-text LLM answer.

Uses the extractor prompt in prompts/extractor_system.txt (see CLAUDE.md
for the exact prompt text) to ask an LLM to return structured JSON:
field name, value, confidence, and a verbatim quote supporting it.
"""

import json
from src.llm_client import get_completion, DEFAULT_MODEL  # your plain completion function

EXTRACTOR_PROMPT_PATH = "prompts/extractor_system.txt"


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
    for field in extracted["fields"]:
        quote = field.get("quote")
        if not isinstance(quote, str) or not _verify_quote(quote, answer_text):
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
    """Remove one complete outer Markdown code fence from an LLM response."""
    stripped = text.strip()
    if not stripped.startswith("```") or not stripped.endswith("```"):
        return stripped

    lines = stripped.splitlines()
    if len(lines) < 3 or lines[0] not in ("```", "```json") or lines[-1] != "```":
        return stripped

    return "\n".join(lines[1:-1]).strip()
