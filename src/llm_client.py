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


class NoTextInResponse(Exception):
    """Raised when the API returned no text content block, or a text block
    that's empty/whitespace-only.

    An empty completion is treated the same as a missing one — both are a
    failed call, not a valid "unknown" answer (failure_modes.md: don't
    conflate these; an empty ungrounded/grounded answer would otherwise
    flow straight into extract_fields() as a blank ANSWER, and the
    extractor would report every field "unknown" indistinguishable from
    the model genuinely not knowing, silently hiding a call that just
    returned nothing).

    A distinct type rather than a bare ValueError/RuntimeError, so callers
    (pipeline.py) can catch exactly this — an external-call outcome, same
    category as a timeout — without also catching an unrelated ValueError
    raised by a real bug somewhere else in the codebase.
    """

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
        # This project's prompts want one committed answer, not a visible
        # reasoning trace, and thinking tokens would otherwise eat into the
        # fixed max_tokens budget unpredictably before the real answer even
        # starts (this is what caused the bug below in the first place).
        thinking={"type": "disabled"},
    )
    # response.content[0] isn't reliably the text reply: if the model does
    # any extended thinking, a ThinkingBlock (.thinking, no .text) comes
    # first in the list. Find the actual TextBlock instead of assuming
    # position 0 — a malformed/missing text block should raise here, not
    # return None/garbage that later gets mistaken for a real answer. Kept
    # as a defensive backstop even with thinking disabled above.
    for block in response.content:
        if block.type == "text":
            if not block.text.strip():
                raise NoTextInResponse(f"Text block was empty/whitespace-only: {block!r}")
            return block.text
    raise NoTextInResponse(f"No text block in response.content: {response.content!r}")
