"""
ungrounded.py — the "answer from memory only" half of the pipeline.

Sends the question to Claude with no tools and no retrieved context, so
the answer reflects only what the model learned during training.
"""

from pathlib import Path

from src.llm_client import get_completion, DEFAULT_MODEL

SYSTEM_PROMPT = Path("prompts/ungrounded_system.txt").read_text()


def get_ungrounded_answer(question_text: str, model_name: str = DEFAULT_MODEL) -> str:
    """Return Claude's best-effort answer to question_text, memory only."""
    return get_completion(system=SYSTEM_PROMPT, user=question_text, model=model_name)


if __name__ == "__main__":
    from src.pipeline import load_questions

    question = next(q for q in load_questions() if q["id"] == "control_anthropic_hq")
    answer = get_ungrounded_answer(question["question"])
    print(f"Q: {question['question']}\n\nUngrounded answer:\n{answer}")
