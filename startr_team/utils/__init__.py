"""Generic utilities shared across the framework."""

import textwrap
from typing import Any


def no(value: Any) -> bool:
    """Return the logical negation of ``value`` for readability helpers."""
    return not value


def strip_or_empty(value: Any) -> str:
    """Return ``value`` stripped as text, or ``""`` when missing."""
    if value is None:
        return ""
    return str(value).strip()


def indent_multiline(text: str, indent: int = 0, indent_first: bool = False) -> str:
    """Dedent and re-indent multi-line text to match f-string substitution position.

    This function solves the problem where multi-line variables inserted into f-strings
    don't inherit the horizontal indentation. It:
    1. Dedents the text to remove the common leading whitespace
    2. Re-indents all lines to match the substitution position
    3. Preserves the internal formatting (like bullet points, nested indentation)
    """
    if not text:
        return text

    dedented = textwrap.dedent(text)
    lines = dedented.splitlines()

    if len(lines) <= 1:
        return dedented.strip()

    indent_str = " " * indent

    result = []
    for i, line in enumerate(lines):
        if i == 0:
            if indent_first:
                result.append(indent_str + line if line else "")
            else:
                result.append(line)
        else:
            if line:
                result.append(indent_str + line)
            else:
                result.append("")  # Preserve empty lines

    return "\n".join(result).rstrip()


def format_for_template(template: str, **kwargs) -> str:
    """Format a template string while auto-detecting indentation for multi-line values.

    Improves upon str.format() by detecting the indentation level of each
    placeholder and applying :func:`indent_multiline` to multi-line values so
    their internal formatting survives substitution.
    """
    import re

    formatted_kwargs = {}

    for key, value in kwargs.items():
        if not isinstance(value, str) or "\n" not in value:
            formatted_kwargs[key] = value
            continue

        pattern = rf"^(\s*)(.*)?\{{{key}\}}"
        indent_detected = False

        for line in template.split("\n"):
            match = re.match(pattern, line)
            if match:
                line_indent = len(match.group(1))
                before_placeholder = match.group(2) or ""

                if not before_placeholder.strip():
                    formatted_kwargs[key] = indent_multiline(value, line_indent)
                else:
                    placeholder_column = len(match.group(1)) + len(before_placeholder)
                    formatted_kwargs[key] = indent_multiline(value, placeholder_column)

                indent_detected = True
                break

        if not indent_detected:
            formatted_kwargs[key] = value

    return template.format(**formatted_kwargs)


__all__ = ["no", "strip_or_empty", "indent_multiline", "format_for_template"]
