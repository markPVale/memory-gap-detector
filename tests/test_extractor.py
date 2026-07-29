import unittest
from unittest.mock import patch

from src.extractor import _strip_code_fence, extract_fields

# Captured verbatim from a real run's extraction_failed case
# (funding_ramp_valuation, ungrounded side): the extractor led with prose
# explaining its "date" reasoning before the JSON fence, which the old
# _strip_code_fence couldn't handle since it required the ENTIRE trimmed
# response to start with the fence.
REAL_PROSE_BEFORE_FENCE_RESPONSE = (
    "I don't have information beyond what's stated in the answer regarding "
    "the exact date of the funding round, so I'll mark date as unknown "
    "since no specific date is given.\n\n"
    "```json\n"
    "{\n"
    '  "fields": [\n'
    '    {"field": "valuation_usd", "value": "8,100,000,000", "confidence": "hedged", "quote": "valued at approximately **$8.1 billion**"},\n'
    '    {"field": "date", "value": "unknown", "confidence": "unknown", "quote": ""}\n'
    "  ]\n"
    "}\n"
    "```"
)


class StripCodeFenceTests(unittest.TestCase):
    def test_prose_before_fence_is_extracted(self):
        # This is the exact case that used to fail (extraction_failed) in
        # a real run — regression test against reoccurring.
        json_text = _strip_code_fence(REAL_PROSE_BEFORE_FENCE_RESPONSE)
        import json

        parsed = json.loads(json_text)
        self.assertEqual(len(parsed["fields"]), 2)
        self.assertEqual(parsed["fields"][0]["field"], "valuation_usd")

    def test_prose_after_fence_is_also_tolerated(self):
        response = '```json\n{"fields": []}\n```\n\nLet me know if you need anything else.'
        self.assertEqual(_strip_code_fence(response), '{"fields": []}')

    def test_whole_string_fence_still_works(self):
        # The old supported case — must not regress.
        response = '```json\n{"fields": []}\n```'
        self.assertEqual(_strip_code_fence(response), '{"fields": []}')

    def test_bare_json_with_no_fence_is_unchanged(self):
        response = '{"fields": []}'
        self.assertEqual(_strip_code_fence(response), response)

    def test_multiple_fences_are_left_unparsed(self):
        # Ambiguous — refuse to guess which block is the real answer rather
        # than silently picking one.
        response = '```json\n{"a": 1}\n```\nsome text\n```json\n{"b": 2}\n```'
        self.assertEqual(_strip_code_fence(response), response.strip())

    def test_uppercase_json_tag_is_accepted(self):
        response = '```JSON\n{"fields": []}\n```'
        self.assertEqual(_strip_code_fence(response), '{"fields": []}')

    def test_space_before_language_tag_is_accepted(self):
        response = '``` json\n{"fields": []}\n```'
        self.assertEqual(_strip_code_fence(response), '{"fields": []}')

    def test_unrelated_language_fence_does_not_count_as_ambiguous(self):
        # A ```python fence isn't a JSON candidate, so its presence
        # shouldn't block extracting the one real JSON fence.
        response = (
            "Here is the JSON:\n"
            "```json\n"
            '{"fields": []}\n'
            "```\n"
            "And the code that produced it:\n"
            "```python\n"
            'print("fields")\n'
            "```"
        )
        self.assertEqual(_strip_code_fence(response), '{"fields": []}')


class ExtractFieldsProseTolerantTests(unittest.TestCase):
    def test_real_prose_before_fence_response_extracts_successfully(self):
        question = {
            "id": "funding_ramp_valuation",
            "question": "What is Ramp's current valuation?",
            "field_list": ["valuation_usd", "date"],
        }
        answer_text = (
            "Ramp, the corporate card and spend management company, was "
            "valued at approximately **$8.1 billion** as of its most "
            "recent funding round."
        )
        with patch(
            "src.extractor.get_completion",
            return_value=REAL_PROSE_BEFORE_FENCE_RESPONSE,
        ):
            result = extract_fields(question, answer_text, "ungrounded")

        self.assertNotIn("extraction_status", result)
        self.assertEqual(len(result["fields"]), 2)
        valuation_field = next(f for f in result["fields"] if f["field"] == "valuation_usd")
        self.assertEqual(valuation_field["value"], "8,100,000,000")


if __name__ == "__main__":
    unittest.main()
