"""Deterministic cleanup of a composed dispatch body before it is sent.

The agent loop *composes* a dispatch; this module normalizes it into a clean,
ready-to-send plain-text message. It runs at compose time, so the dry-run output
and the vault delivery record show exactly what will be delivered. It never calls
the LLM.

The pipeline is an ordered list of small, named steps. Adding a step later (for
example a Markdown -> HTML renderer for an HTML email channel) is a one-line
append; nothing here is hard-wired to the current set.
"""

from __future__ import annotations

import re
from typing import Callable, List, Optional, Tuple


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


_FENCE_RE = re.compile(r"^\s*```[^\n]*\n(.*?)\n\s*```\s*$", re.DOTALL)


def unwrap_code_fences(text: str) -> str:
    """If the whole body is wrapped in a single ``` fence, drop the fence."""
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text


# A leading line is treated as preamble only when it is a stray routing header
# (To/From/Cc/Bcc) or explicitly names the artifact ("Here is the dispatch:",
# "Draft:"). This avoids eating real content like "Here is the new schedule:".
# Note: a leading "Subject:" line is NOT stripped here — it is parsed into the
# real subject by split_subject().
_PREAMBLE_RE = re.compile(
    r"^[ \t]*("
    r"(?:to|from|cc|bcc)\s*:.*"
    r"|(?:sure[,!]?\s+)?here(?:'s| is| are)\b[^\n]*"
    r"\b(?:dispatch|message|draft|announcement|email|notice)\b[^\n]*:"
    r"|(?:draft|dispatch|message|announcement|body)\s*:"
    r")[ \t]*\n",
    re.IGNORECASE,
)


def strip_preamble(text: str) -> str:
    """Drop leading chatty preamble / stray header lines the model sometimes adds."""
    prev = None
    while prev != text:
        prev = text
        text = _PREAMBLE_RE.sub("", text, count=1)
    return text


def markdown_to_text(text: str) -> str:
    """Flatten Markdown to readable plain text (composed output ships as prose, not Markdown)."""
    out_lines = []
    for line in text.split("\n"):
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)          # ## Heading -> Heading
        line = re.sub(r"^\s{0,3}>\s?", "", line)               # > quote -> quote
        line = re.sub(r"^(\s*)[-*+]\s+", r"\1• ", line)   # - item -> • item
        line = re.sub(r"^\s{0,3}([-*_])\1{2,}\s*$", "", line)  # --- rule -> (blank)
        out_lines.append(line)
    text = "\n".join(out_lines)

    text = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1 (\2)", text)  # image before link
    text = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", text)   # [text](url) -> text (url)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)               # **bold**
    text = re.sub(r"__([^_]+)__", r"\1", text)                   # __bold__
    text = re.sub(r"\*([^*]+)\*", r"\1", text)                   # *italic*
    text = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", text)        # _italic_
    text = re.sub(r"`([^`]+)`", r"\1", text)                     # `code`
    return text


_QUOTES = {
    "“": '"', "”": '"', "„": '"',
    "‘": "'", "’": "'", "‚": "'",
}


def house_style(text: str) -> str:
    """Straight quotes, no em dashes, plain ellipsis (the for-humanity house style)."""
    for fancy, plain in _QUOTES.items():
        text = text.replace(fancy, plain)
    text = re.sub(r"\s*—\s*", ", ", text)  # em dash -> ", "
    text = text.replace("–", "-")           # en dash -> hyphen
    text = text.replace("…", "...")         # ellipsis -> ...
    text = re.sub(r",\s*,", ",", text)           # tidy any ", ," the em-dash swap made
    return text


def normalize_whitespace(text: str) -> str:
    """Strip trailing spaces, collapse 3+ blank lines, trim the ends."""
    text = "\n".join(line.rstrip() for line in text.split("\n"))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Ordered pipeline. Append here to add a step (e.g. an HTML renderer) later.
# markdown_to_text runs before strip_preamble so a "**Subject:**"-style line is
# flattened to "Subject:" and recognized.
PIPELINE: List[Tuple[str, Callable[[str], str]]] = [
    ("normalize_newlines", _normalize_newlines),
    ("unwrap_code_fences", unwrap_code_fences),
    ("markdown_to_text", markdown_to_text),
    ("strip_preamble", strip_preamble),
    ("house_style", house_style),
    ("normalize_whitespace", normalize_whitespace),
]


def clean_body(text: str) -> str:
    """Run the full cleanup pipeline over a composed dispatch body."""
    if not text:
        return ""
    for _name, step in PIPELINE:
        text = step(text)
    return text


_SUBJECT_RE = re.compile(r"^[ \t]*subject[ \t]*:[ \t]*(.+?)[ \t]*$", re.IGNORECASE)


def split_subject(body: str) -> Tuple[Optional[str], str]:
    """Pull a leading ``Subject: ...`` line off the body.

    Returns ``(subject, body_without_that_line)``. If the first non-empty line is
    not a Subject line, returns ``(None, body)`` unchanged. A consumer whose
    answer prompt asks for a leading Subject line; this turns it into the real
    email subject instead of leaving it in the message text.
    """
    if not body:
        return None, body
    lines = body.split("\n")
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        m = _SUBJECT_RE.match(line)
        if not m:
            return None, body
        rest = "\n".join(lines[i + 1:]).lstrip("\n")
        return m.group(1).strip(), rest
    return None, body
