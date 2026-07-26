"""
grounded.py — the "answer from retrieved sources only" half of the pipeline.

Deliberately two calls, not one:
  1. search_client.search() gets real, current page text for the question.
  2. llm_client.get_completion() answers using ONLY that text, via a system
     prompt that forbids falling back on other knowledge.

Splitting it this way means we know exactly what the model was shown,
so any divergence from the ungrounded answer can be attributed to the
model's memory rather than to search-vs-synthesis variance.
"""

from pathlib import Path

from src.cache import get_cached, set_cached
from src.llm_client import get_completion, DEFAULT_MODEL
from src.search_client import search

SYSTEM_PROMPT_TEMPLATE = Path("prompts/grounded_system.txt").read_text()


def _format_sources(results: list[dict]) -> str:
    """Render search results as the numbered title+snippet block the
    grounded system prompt expects in place of {sources}."""
    blocks = []
    for i, result in enumerate(results, start=1):
        blocks.append(
            f"[{i}] {result['title']}\n"
            f"URL: {result['url']}\n"
            f"{result['content']}"
        )
    return "\n\n".join(blocks)


def get_grounded_answer(
    question_id: str, question_text: str, model_name: str = DEFAULT_MODEL
) -> tuple[str, list[str]]:
    """Return (answer_text, source_urls) for question_text, sources only.

    Checks the on-disk cache first; only a real, successful call (search +
    answer) gets written back, so a failed call is never mistaken for a
    cached one.
    """
    cached = get_cached(question_id, "grounded", model_name)
    if cached is not None:
        return cached["answer_text"], cached["source_urls"]

    results = search(question_text)
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(sources=_format_sources(results))
    answer = get_completion(system=system_prompt, user=question_text, model=model_name)
    source_urls = [r["url"] for r in results]

    set_cached(
        question_id,
        "grounded",
        model_name,
        {"answer_text": answer, "source_urls": source_urls},
    )
    return answer, source_urls


if __name__ == "__main__":
    from src.pipeline import load_questions

    question = next(q for q in load_questions() if q["id"] == "control_anthropic_hq")
    answer, sources = get_grounded_answer(question["id"], question["question"])
    print(f"Q: {question['question']}\n\nGrounded answer:\n{answer}\n\nSources:")
    for url in sources:
        print(f"  {url}")
