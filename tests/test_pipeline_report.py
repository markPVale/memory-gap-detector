import unittest

from src.pipeline import (
    _build_field_breakdown,
    _build_summary_section,
    _format_field_cell,
    _source_quality_warnings,
)


class PipelineReportRegressionTests(unittest.TestCase):
    def test_question_and_field_summaries_keep_partial_outcomes_visible(self):
        results = [
            {
                "overall_verdict": "no_data",
                "field_diffs": [
                    {"field": "current_name", "verdict": "match"},
                    {"field": "rebrand_year", "verdict": "no_data"},
                ],
            }
        ]
        summary = _build_summary_section(results)
        fields = _build_field_breakdown(results)

        self.assertIn("| No Data | 1 | 100% |", summary)
        self.assertIn("| Match | 1 | 50% |", fields)
        self.assertIn("| No Data | 1 | 50% |", fields)

    def test_grounded_no_data_creates_source_quality_warning(self):
        warnings = _source_quality_warnings(
            "Not found in sources.",
            [{"title": "Irrelevant", "url": "https://example.test", "content": "x"}],
            [{"field": "valuation_usd", "verdict": "grounded_no_data"}],
        )
        self.assertEqual(
            warnings,
            ["grounded_answer_not_found", "grounded_field_missing"],
        )

    def test_empty_sources_are_flagged(self):
        self.assertEqual(
            _source_quality_warnings("Answer", [], []),
            ["no_sources_retrieved"],
        )

    def test_former_status_is_flagged_inline_on_the_grounded_cell(self):
        field_diffs = [
            {
                "field": "ceo_name",
                "grounded_value": "Linda Yaccarino",
                "grounded_temporal_status": "former",
                "verdict": "memory_conflict",
            }
        ]
        cell = _format_field_cell(field_diffs, "grounded_value")
        self.assertIn("*(sources say this is no longer current)*", cell)

    def test_current_status_is_not_flagged(self):
        field_diffs = [
            {
                "field": "hq_city",
                "grounded_value": "San Francisco",
                "grounded_temporal_status": "not_applicable",
                "verdict": "match",
            }
        ]
        cell = _format_field_cell(field_diffs, "grounded_value")
        self.assertNotIn("no longer current", cell)

    def test_former_status_is_also_flagged_on_the_ungrounded_cell(self):
        field_diffs = [
            {
                "field": "ceo_name",
                "ungrounded_value": "Linda Yaccarino",
                "ungrounded_temporal_status": "former",
                "verdict": "memory_gap",
            }
        ]
        cell = _format_field_cell(field_diffs, "ungrounded_value")
        self.assertIn("*(memory answer says this is no longer current)*", cell)


if __name__ == "__main__":
    unittest.main()
