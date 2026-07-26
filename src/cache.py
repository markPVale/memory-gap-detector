"""
cache.py — on-disk cache for ungrounded/grounded answers, keyed by
question_id + stage + model_name.

Purely a development convenience: re-running the pipeline while iterating
on differ.py or pipeline.py shouldn't re-spend an API call for a question
that's already been answered under the same model. Not meant to affect
correctness, so it deliberately does the minimum:

- only ever stores a result after a real call succeeded (see ungrounded.py/
  grounded.py — set_cached() is called after get_completion()/search()
  return, never in an except block), so a failed call is never mistaken
  for a cached one and always gets retried on the next run
- no expiration — cache/ is gitignored and dev-only; delete files there by
  hand if you want a fresh call
"""

import hashlib
import json
import re
from pathlib import Path

CACHE_DIR = Path("cache")

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9_.-]")


def get_cached(question_id: str, stage: str, model_name: str) -> dict | None:
    """Return the cached result for this (question, stage, model), or None
    if nothing's been cached yet."""
    path = _cache_path(question_id, stage, model_name)
    if not path.exists():
        return None
    with path.open() as f:
        return json.load(f)


def set_cached(question_id: str, stage: str, model_name: str, data: dict) -> None:
    """Persist a successful result for this (question, stage, model)."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(question_id, stage, model_name)
    with path.open("w") as f:
        json.dump(data, f, indent=2)


def _cache_path(question_id: str, stage: str, model_name: str) -> Path:
    """Build the cache file path for a given key, sanitizing each component
    so a model_name like 'anthropic.claude-3-5:v2' can't escape cache/.

    The digest is computed from the original components, so two keys that
    sanitize to the same readable label still get different filenames.
    """
    parts = (question_id, stage, model_name)
    safe_parts = [_UNSAFE_CHARS.sub("_", part) for part in parts]
    readable_key = "__".join(safe_parts)
    raw_key = json.dumps(parts, separators=(",", ":"))
    digest = hashlib.sha256(raw_key.encode()).hexdigest()[:16]
    return CACHE_DIR / f"{readable_key}__{digest}.json"
