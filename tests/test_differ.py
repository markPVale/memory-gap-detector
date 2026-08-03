import unittest

from src.differ import diff_fields, overall_verdict


def extraction(source: str, fields: list[dict]) -> dict:
    return {
        "question_id": "test",
        "source": source,
        "field_names": [field["field"] for field in fields],
        "fields": fields,
    }


def field(
    name: str,
    value: str,
    confidence: str = "stated",
    temporal_status: str = "current",
    **extra,
) -> dict:
    return {
        "field": name,
        "value": value,
        "confidence": confidence,
        "temporal_status": temporal_status,
        "quote": value if value != "unknown" else "",
        **extra,
    }


class DiffRegressionTests(unittest.TestCase):
    def compare(self, name: str, ungrounded: str, grounded: str) -> dict:
        result = diff_fields(
            extraction("ungrounded", [field(name, ungrounded)]),
            extraction("grounded", [field(name, grounded)]),
        )
        self.assertEqual(len(result), 1)
        return result[0]

    def compare_with_temporal_status(
        self,
        name: str,
        ungrounded_value: str,
        ungrounded_status: str,
        grounded_value: str,
        grounded_status: str,
    ) -> dict:
        result = diff_fields(
            extraction(
                "ungrounded",
                [field(name, ungrounded_value, temporal_status=ungrounded_status)],
            ),
            extraction(
                "grounded",
                [field(name, grounded_value, temporal_status=grounded_status)],
            ),
        )
        self.assertEqual(len(result), 1)
        return result[0]

    def test_grounded_unknown_is_not_a_memory_conflict(self):
        result = self.compare("valuation_usd", "8.1 billion", "unknown")
        self.assertEqual(result["verdict"], "grounded_no_data")

    def test_compatible_date_precision_is_partial_match(self):
        result = self.compare("ipo_date", "2025", "2025-07-21")
        self.assertEqual(result["verdict"], "partial_match")
        self.assertEqual(result["comparison_method"], "date_precision")

    def test_hq_city_ignores_extra_state_component(self):
        result = self.compare("hq_city", "San Francisco", "San Francisco, California")
        self.assertEqual(result["verdict"], "match")
        self.assertEqual(result["comparison_method"], "city_component")

    def test_monthly_price_uses_month_to_month_amount(self):
        result = self.compare(
            "monthly_month_to_month_price_usd",
            "$20",
            "$20/month (month-to-month) or $17/month (billed annually)",
        )
        self.assertEqual(result["verdict"], "match")
        self.assertEqual(result["comparison_method"], "monthly_price")

    def test_fintech_aliases_match(self):
        result = self.compare(
            "business_category",
            "Fintech company",
            "financial technology/financial services company",
        )
        self.assertEqual(result["verdict"], "match")
        self.assertEqual(result["comparison_method"], "business_category_alias")

    def test_unverified_composite_quote_stays_an_error(self):
        result = diff_fields(
            extraction("ungrounded", [field("competitor_names", "A, B")]),
            extraction(
                "grounded",
                [
                    field(
                        "competitor_names",
                        "A, C",
                        extraction_status="extraction_unverified",
                    )
                ],
            ),
        )[0]
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["error_type"], "extraction_unverified")
        self.assertEqual(result["error_sources"], ["grounded"])

    def test_errors_do_not_reorder_expected_fields(self):
        results = diff_fields(
            extraction(
                "ungrounded",
                [field("is_public", "true"), field("ipo_date", "2025")],
            ),
            extraction(
                "grounded",
                [
                    field("is_public", "true"),
                    field(
                        "ipo_date",
                        "unknown",
                        extraction_status="extraction_unverified",
                    ),
                ],
            ),
        )
        self.assertEqual(
            [result["field"] for result in results],
            ["is_public", "ipo_date"],
        )

    def test_grounded_former_status_overrides_a_string_equal_match(self):
        # The real leadership_x_ceo case: both sides say "Linda Yaccarino",
        # but only the grounded side knows she's since stepped down.
        result = diff_fields(
            extraction(
                "ungrounded",
                [field("ceo_name", "Linda Yaccarino", temporal_status="current")],
            ),
            extraction(
                "grounded",
                [field("ceo_name", "Linda Yaccarino", temporal_status="former")],
            ),
        )[0]
        self.assertEqual(result["verdict"], "memory_conflict")
        self.assertEqual(result["grounded_temporal_status"], "former")
        self.assertEqual(result["ungrounded_temporal_status"], "current")

    def test_ungrounded_former_status_also_overrides_a_string_equal_match(self):
        # The reverse direction: the ungrounded side believes the value is
        # no longer current, but current grounded sources confirm it still
        # is (e.g. a reported departure that didn't happen, or was reversed).
        # This must be just as much a memory_conflict as the grounded-former
        # direction — the check is symmetric, not grounded-only.
        result = diff_fields(
            extraction(
                "ungrounded",
                [field("ceo_name", "Linda Yaccarino", temporal_status="former")],
            ),
            extraction(
                "grounded",
                [field("ceo_name", "Linda Yaccarino", temporal_status="current")],
            ),
        )[0]
        self.assertEqual(result["verdict"], "memory_conflict")

    def test_both_sides_only_naming_a_former_value_is_no_data(self):
        result = self.compare_with_temporal_status(
            "ceo_name",
            "Linda Yaccarino",
            "former",
            "Linda Yaccarino",
            "former",
        )
        self.assertEqual(result["verdict"], "no_data")

    def test_unknown_memory_and_former_grounded_candidate_is_no_data(self):
        result = self.compare_with_temporal_status(
            "ceo_name", "unknown", "current", "Linda Yaccarino", "former"
        )
        self.assertEqual(result["verdict"], "no_data")

    def test_current_memory_and_unrelated_former_grounded_candidate_is_grounded_no_data(
        self,
    ):
        result = self.compare_with_temporal_status(
            "ceo_name", "Bob", "current", "Linda Yaccarino", "former"
        )
        self.assertEqual(result["verdict"], "grounded_no_data")

    def test_former_memory_candidate_and_current_grounded_value_is_memory_gap(self):
        result = self.compare_with_temporal_status(
            "ceo_name", "Linda Yaccarino", "former", "Bob", "current"
        )
        self.assertEqual(result["verdict"], "memory_gap")

    def test_not_applicable_status_does_not_affect_ordinary_fields(self):
        result = diff_fields(
            extraction(
                "ungrounded",
                [field("founding_year", "2015", temporal_status="not_applicable")],
            ),
            extraction(
                "grounded",
                [field("founding_year", "2015", temporal_status="not_applicable")],
            ),
        )[0]
        self.assertEqual(result["verdict"], "match")

    def test_missing_temporal_status_is_a_visible_error_not_a_silent_default(self):
        # A missing/garbled temporal_status must NOT silently degrade to "no
        # signal" — that would recreate the original false-match bug through
        # a different door. It has to surface as its own error instead.
        result = diff_fields(
            extraction("ungrounded", [field("business_category", "Fintech")]),
            extraction(
                "grounded",
                [{"field": "business_category", "value": "Fintech", "confidence": "stated",
                  "quote": "Fintech"}],  # no temporal_status key at all
            ),
        )[0]
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["error_type"], "invalid_temporal_status")
        self.assertEqual(result["error_sources"], ["grounded"])

    def test_garbled_temporal_status_string_is_also_a_visible_error(self):
        result = self.compare_with_temporal_status(
            "ceo_name", "X", "current", "X", "left the company"
        )
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["error_type"], "invalid_temporal_status")
        self.assertEqual(result["error_sources"], ["grounded"])

    def test_former_status_with_unknown_value_is_a_visible_error(self):
        # "former" with no named value is self-contradictory — you can't say
        # a value is no longer current without ever naming what it was.
        # Must not silently fall into grounded_no_data, which would discard
        # the explicit contradiction this feature exists to preserve.
        result = self.compare_with_temporal_status(
            "ceo_name", "Linda Yaccarino", "current", "unknown", "former"
        )
        self.assertEqual(result["verdict"], "error")
        self.assertEqual(result["error_type"], "inconsistent_temporal_extraction")
        self.assertEqual(result["error_sources"], ["grounded"])

    def test_overall_rollup_includes_new_verdicts(self):
        self.assertEqual(
            overall_verdict(
                [{"verdict": "match"}, {"verdict": "partial_match"}]
            ),
            "partial_match",
        )
        self.assertEqual(
            overall_verdict(
                [{"verdict": "partial_match"}, {"verdict": "grounded_no_data"}]
            ),
            "grounded_no_data",
        )


if __name__ == "__main__":
    unittest.main()
