import unittest

from src.differ import diff_fields, overall_verdict


def extraction(source: str, fields: list[dict]) -> dict:
    return {
        "question_id": "test",
        "source": source,
        "field_names": [field["field"] for field in fields],
        "fields": fields,
    }


def field(name: str, value: str, confidence: str = "stated", **extra) -> dict:
    return {
        "field": name,
        "value": value,
        "confidence": confidence,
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
