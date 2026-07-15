"""
llm_client.py — thin wrapper around the Anthropic API.

Every other module that needs a text completion from Claude goes through
get_completion() rather than importing the anthropic SDK directly, so the
rest of the pipeline never touches SDK-specific types.
"""

import os

from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

DEFAULT_MODEL = "claude-sonnet-5"
DEFAULT_MAX_TOKENS = 1024
REQUEST_TIMEOUT_SECONDS = 30.0

# The SDK already retries rate limits, connection errors, and 5xxs with
# exponential backoff before raising — we just raise the ceiling slightly
# above the default (2) since a couple of extra attempts is cheap relative
# to burning a whole pipeline run on a blip.
_client = Anthropic(timeout=REQUEST_TIMEOUT_SECONDS, max_retries=4)


def get_completion(
    system: str,
    user: str,
    model: str = DEFAULT_MODEL,
    max_tokens: int = DEFAULT_MAX_TOKENS,
) -> str:
    """Send a single system+user message to Claude and return the text reply.

    Raises whatever the SDK raises (anthropic.APIStatusError,
    anthropic.APIConnectionError, ...) after its internal retries are
    exhausted — callers should let this surface rather than coercing it
    into a fake result, so a failed call is never mistaken for "unknown".
    """
    response = _client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return response.content[0].text
