"""
search_client.py — thin wrapper around the Tavily search API.

Plays the same role for web search that llm_client.py plays for Claude:
the rest of the pipeline calls search() and gets back plain dicts, never
touching the tavily SDK directly.
"""

import os
import time

from tavily import TavilyClient
from dotenv import load_dotenv

load_dotenv()

DEFAULT_MAX_RESULTS = 5
MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 2.0

_client = TavilyClient(api_key=os.environ["TAVILY_API_KEY"])


def search(query: str, max_results: int = DEFAULT_MAX_RESULTS) -> list[dict]:
    """Run a web search and return [{title, url, content}, ...].

    'content' is Tavily's extracted-and-cleaned page text (not just a SERP
    snippet), which is what makes it usable as the literal source text we
    hand to the grounded model — the whole point of the two-call design is
    that the model sees exactly this text and nothing else.

    The tavily SDK doesn't retry on its own, unlike the anthropic SDK, so
    we do a small manual retry for transient network errors. A failure
    after MAX_ATTEMPTS is raised, not swallowed into an empty result list —
    an empty source list would silently look like "no sources found"
    instead of "search API failed".
    """
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = _client.search(query=query, max_results=max_results)
            break
        except Exception as error:
            last_error = error
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_BACKOFF_SECONDS * attempt)
    else:
        raise last_error

    return [
        {"title": r["title"], "url": r["url"], "content": r["content"]}
        for r in response["results"]
    ]
