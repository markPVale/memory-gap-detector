import unittest

from src.pipeline import (
    _build_field_breakdown,
    _build_summary_section,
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


if __name__ == "__main__":
    unittest.main()
