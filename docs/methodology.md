# Methodology

## Web search / grounding design

The grounded answer is produced by two separate API calls, not one:

1. **Search.** `search_client.search()` calls the Tavily API and gets back
   real, current page text for the question (title, URL, and extracted
   page content — not just a search-result snippet).
2. **Constrained answer.** `grounded.py` builds a numbered sources block
   from that text and sends it to Claude with a system prompt
   (`prompts/grounded_system.txt`) that explicitly forbids using any
   knowledge outside the provided sources, falling back to
   "Not found in sources" rather than guessing.

**Why not use Claude's built-in web_search tool instead?** It was the
first option considered, since it needs no second API key and Claude
already knows how to use it. It was rejected for a specific technical
reason: the tool's `web_search_tool_result` content blocks return
`url` and `title`, but the actual page content comes back as
`encrypted_content` — opaque to the caller, decryptable only by the
model itself for citation purposes. That makes it impossible to inspect
or control exactly what text the model is being shown. A single call
with that tool would really be "Claude answers using search," which
conflates two different things: what the sources actually say, and how
the model chooses to synthesize them.

**Why this distinction matters for the tool's actual claim.** The
thesis here is that a divergence between the ungrounded and grounded
answers is attributable to the model's stale/wrong parametric memory.
That claim only holds if the grounded answer is provably constrained to
the source text — otherwise a skeptic could reasonably argue any
observed "gap" might just be synthesis variance between two different
call styles (tool-augmented vs. not), rather than a memory gap at all.
The two-call design with plain-text sources we control removes that
objection: we can always point to the literal source text the model
was given and show the answer didn't come from anywhere else.

**Tradeoffs accepted:** an extra API key/account (Tavily) and vendor
dependency for search quality, and slightly more orchestration code
than a single tool-augmented call would need. Considered acceptable
given the methodology this tool is trying to demonstrate is the point,
not search UX.

<!--
Remaining sections to fill in after the full build (see CLAUDE.md):
- why field schemas are hand-defined per question, not inferred
- how dates are normalized
- what counts as a "match" for partial-agreement cases
- known limitations (small question set, single model, single run,
  no inter-rater/human validation of the extractor's own accuracy)
-->
