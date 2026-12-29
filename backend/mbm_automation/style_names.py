"""One garment style is spelled several ways.

The bundle a machine scans carries the style as production knows it
(``623800001 P161 395``); the Operation Bulletin — and so the saved line
layout — carries the ERP style it was made for, which may be the same
garment under another spelling (``623800001P161395``,
``5818-623800001 P161 395-Winter-2026``) or another colour of it
(``2643-623800001 P161 950-Summer-2026``). Matching on the exact text alone
leaves such a style without its layout.

``style_match`` says whether a sewn style and a saved one are the same
garment, and how sure that is. Pure — no DB.
"""

from __future__ import annotations

import re
from typing import Any

EXACT = "exact"    # the same text
NAME = "name"      # the same style under another spelling
COLOUR = "colour"  # the same article and design, another colour
RANK = {EXACT: 0, NAME: 1, COLOUR: 2}

_SEASON = r"(?:SUMMER|WINTER|SPRING|AUTUMN|FALL|HOLIDAY)"
# "...-Summer-2026", "...-Summer-2026-Summer"
_TAIL = re.compile(rf"(?:\s*-\s*{_SEASON}(?:\s*-\s*\d{{2,4}})?)+\s*$")
# "2643-...", "12355-12113-4664-..."
_HEAD = re.compile(r"^\s*(?:\d{2,6}\s*-\s*)+")


def style_key(value: Any) -> str:
    """Comparable style number: trimmed, single-spaced, upper-cased."""
    return " ".join(str(value or "").split()).upper()


def style_core(value: Any) -> str:
    """The style number without what the ERP wraps around it: the season
    at the end and — only together with it — the order numbers in front."""
    key = style_key(value)
    cut = _TAIL.sub("", key)
    if cut != key:
        cut = _HEAD.sub("", cut)
    return cut.strip() or key


def _compact(text: str) -> str:
    return "".join(ch for ch in text if ch.isalnum())


def _is_colour(token: str) -> bool:
    return token.isdigit() and 2 <= len(token) <= 4


def style_match(sewn: Any, saved: Any) -> str | None:
    """How a sewn style and a saved one are the same garment — ``"exact"``,
    ``"name"`` or ``"colour"`` — or None when they are not.

    ``"colour"`` needs both written as article, design and colour (three or
    more parts, the last a short number) and everything but the colour equal:
    the operations of a garment do not change with its colour.
    """
    a, b = style_key(sewn), style_key(saved)
    if not a or not b:
        return None
    if a == b:
        return EXACT
    core_a, core_b = style_core(a), style_core(b)
    if _compact(core_a) == _compact(core_b):
        return NAME
    parts_a, parts_b = core_a.split(), core_b.split()
    if (
        len(parts_a) >= 3
        and len(parts_a) == len(parts_b)
        and parts_a[:-1] == parts_b[:-1]
        and _is_colour(parts_a[-1])
        and _is_colour(parts_b[-1])
    ):
        return COLOUR
    return None
