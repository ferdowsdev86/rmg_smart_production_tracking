"""Which saved line layout a line is read by. Pure — no DB."""

from __future__ import annotations

from mbm_automation.style_names import style_match


def _norm_style(text) -> str:
    return "".join(ch for ch in str(text or "").upper() if ch.isalnum())


def same_style(saved, running_styles) -> bool:
    """Is a saved / bulletin style one of the styles the line is running —
    also under another spelling of the ERP or as another colour of it?"""
    key = _norm_style(saved)
    if not key:
        return False
    for style in running_styles:
        r = _norm_style(style)
        if r and (key in r or r in key or style_match(style, saved)):
            return True
    return False


def running_layout(candidates: list[dict], running_styles) -> int | None:
    """The saved layout (its ``obm_id``) of the style the line is running.

    A line can run more than one style, each with its own saved layout.
    ``running_styles`` lists them oldest first, so the layout of the style
    that came on the line last is taken — not the layout that was saved
    last: giving a station of one style's layout its IoT device must not
    take the line away from the other style's layout. Only among several
    layouts of that one style does the newest save decide (``candidates``
    are newest first)."""
    for style in reversed([s for s in (running_styles or []) if s]):
        for c in candidates:
            if same_style(c["style_no"], [style]):
                return c["obm_id"]
    return None
