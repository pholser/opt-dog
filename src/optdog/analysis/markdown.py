"""Wrap the prose of a generated Markdown report, so it meets the docs' line length (markdownlint MD013).

Tables, headings, code blocks and blank lines are left as they are; a bullet's continuation lines are
indented under its text.
"""

from __future__ import annotations

import re
import textwrap

WIDTH = 120

_BULLET = re.compile(r"^(\s*(?:[-*]|\d+\.)\s+)")


def wrap(text: str, width: int = WIDTH) -> str:
    out: list[str] = []
    fenced = False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        if fenced or len(line) <= width or line.lstrip().startswith(("|", "#", "```")):
            out.append(line)
            continue
        m = _BULLET.match(line)
        lead = m.group(1) if m else re.match(r"^\s*", line).group(0)  # type: ignore[union-attr]
        out.extend(
            textwrap.wrap(
                line[len(lead) :],
                width,
                initial_indent=lead,
                subsequent_indent=" " * len(lead),
                break_long_words=False,
                break_on_hyphens=False,
            )
        )
    return "\n".join(out)
