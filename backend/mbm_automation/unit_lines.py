"""The sewing lines the active unit runs.

A line belongs to the dashboards and reports of its unit when it has stations
in ``line_layout`` OR is registered as a tracked line (``unit_tracked_line``,
see ``core.units``) — the latter is how a line gets its ERP target on the
dashboard before any station device is installed on it.
"""

from __future__ import annotations

from core.units import tracked_line_keys
from mbm_automation.models import LineLayout


def unit_line_keys() -> list[tuple[int, int]]:
    """Sorted ``(floor, line_no)`` of every line of the active unit."""
    keys = {
        (int(f or 0), int(l or 0))
        for f, l in LineLayout.objects.values_list("floor", "line_no").distinct()
    }
    keys |= set(tracked_line_keys())
    return sorted(keys)


def is_unit_line(floor, line_no) -> bool:
    try:
        return (int(floor), int(line_no)) in set(unit_line_keys())
    except (TypeError, ValueError):
        return False
