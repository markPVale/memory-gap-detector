import unittest
from unittest.mock import patch

from src.grounded import get_grounded_answer


class GroundedSourceSnapshotTests(unittest.TestCase):
    def test_new_cache_shape_returns_full_source_snapshots(self):
        sources = [
            {"title": "Title", "url": "https://example.test", "content": "Snapshot"}
        ]
        with patch(
            "src.grounded.get_cached",
            return_value={"answer_text": "Answer", "sources": sources},
        ), patch("src.grounded.search") as search:
            answer, returned_sources = get_grounded_answer("q1", "Question?", "model")

        self.assertEqual(answer, "Answer")
        self.assertEqual(returned_sources, sources)
        search.assert_not_called()

    def test_legacy_url_only_cache_is_refreshed(self):
        sources = [
            {"title": "Title", "url": "https://example.test", "content": "Snapshot"}
        ]
        legacy = {
            "answer_text": "Old answer",
            "source_urls": ["https://old.example"],
        }
        with patch("src.grounded.get_cached", return_value=legacy), patch(
            "src.grounded.search", return_value=sources
        ) as search, patch(
            "src.grounded.get_completion", return_value="Fresh answer"
        ), patch(
            "src.grounded.set_cached"
        ) as set_cached:
            answer, returned_sources = get_grounded_answer("q1", "Question?", "model")

        self.assertEqual(answer, "Fresh answer")
        self.assertEqual(returned_sources, sources)
        search.assert_called_once_with("Question?")
        set_cached.assert_called_once_with(
            "q1",
            "grounded",
            "model",
            {"answer_text": "Fresh answer", "sources": sources},
        )


if __name__ == "__main__":
    unittest.main()
