"""A saved line layout follows its operation bulletin.

A layout arranged by the bulletin has one station per Layout ID, and the
station's number *is* that id. The bulletin can change after the layout was
saved — a row gets another Layout ID, a row is added or removed — and the
saved layout would then show stations the bulletin no longer has. So the
saved layout is brought up to the bulletin (:func:`follow`) whenever it is
read to be worked on, saved to, or the bulletin itself is saved.

What a station was given by hand is its IoT device. A device belongs to the
process its machine sews, so it moves with the bulletin row: the device of
the old station stands, afterwards, on the station that holds that station's
first row now.

Only a layout that is arranged by the bulletin follows it. A balanced
("auto") layout has its own stations and is left alone, and so is a layout
whose bulletin has rows without a Layout ID (it cannot be arranged yet).
"""

from __future__ import annotations

from django.utils import timezone

from line_planner import erp_data, layout_store
from line_planner.balancer import layout_from_bulletin, layout_id_status


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _num(v):
    try:
        return round(float(v or 0), 4)
    except (TypeError, ValueError):
        return 0.0


def _text(v) -> str:
    return str(v or "").strip()


def _facts(slots) -> list:
    """What the bulletin says about these stations: each one's Layout ID and
    machine type, and the rows it does."""
    return [
        (
            _int(o.get("slot_no")), _int(o.get("layout_id")), _int(o.get("station_no")),
            _text(o.get("machine_type")),
            [
                (_int(op.get("id")), _text(op.get("operation_name")), _text(op.get("part_name")),
                 _text(op.get("machine_type")), _num(op.get("smv")), _text(op.get("attachment")),
                 sorted(_int(x) for x in (op.get("also_at") or [])))
                for op in (o.get("operations") or []) if isinstance(op, dict)
            ],
        )
        for o in slots or []
    ]


def follow(result, operations) -> tuple[dict, dict] | None:
    """The saved planner ``result`` as the bulletin's ``operations`` arrange
    the line now, with what changed — or ``None`` when it already stands as
    the bulletin says, or does not follow the bulletin at all.

    The second value tells the change: ``stations_before`` / ``stations``,
    ``moved`` (devices that went to another station number with their
    process), ``dropped`` (devices whose process left the bulletin, or whose
    station another device took) and ``new_stations`` (station numbers that
    hold no row of an old station).
    """
    if not isinstance(result, dict) or result.get("arranged_by") != "bulletin":
        return None
    old = list(result.get("operators") or [])
    if not old or not operations:
        return None
    inputs = result.get("inputs") or {}
    try:
        fresh = layout_from_bulletin(
            operations,
            target_per_hour=inputs.get("target_per_hour") or None,
            efficiency=float(inputs.get("efficiency") or 0.6),
            working_hours=float(inputs.get("working_hours") or 8.0),
        )
    except (TypeError, ValueError):
        return None  # a row without a Layout ID: the layout cannot follow yet
    slots = fresh["operators"]
    if _facts(slots) == _facts(old):
        return None

    # bulletin row -> where it stands now
    at_row = {}
    for i, s in enumerate(slots):
        for op in s["operations"]:
            at_row.setdefault(_int(op.get("id")), i)

    carried: dict[int, dict] = {}
    held = set()
    moved, dropped = [], []
    for o in old:
        row_ids = [_int(op.get("id")) for op in (o.get("operations") or []) if isinstance(op, dict)]
        target = next((at_row[r] for r in row_ids if r in at_row), None)
        if target is not None:
            held.add(target)
        machine_no = _text(o.get("machine_no"))
        if not machine_no:
            continue
        was = o.get("station_no") if o.get("station_no") is not None else o.get("slot_no")
        if target is None or target in carried:
            dropped.append({"machine_no": machine_no, "station_no": was})
            continue
        carried[target] = {k: o.get(k) for k in layout_store._DEVICE_KEYS}
        now = slots[target]["station_no"]
        if _int(now) != _int(was):
            moved.append({"machine_no": machine_no, "from": was, "to": now})

    placed = [layout_store._set_device(s, carried.get(i)) for i, s in enumerate(slots)]
    new = {
        **{k: v for k, v in result.items() if k not in ("stations", "operators")},
        **fresh,
        "layout_ids": layout_id_status(operations),
        "inputs": inputs,
    }
    if "assign_summary" not in new:
        new["assign_summary"] = {}
    new = layout_store._with_slots(new, "operators", placed)
    info = {
        "stations_before": len(old),
        "stations": len(placed),
        "moved": moved,
        "dropped": dropped,
        "new_stations": [s["station_no"] for i, s in enumerate(slots) if i not in held],
    }
    return new, info


def sync(obm_id: int, line_no=None, floor=None, *, user: str | None = None, refresh=None) -> list[dict]:
    """Bring the saved layouts of this bulletin up to it: the one of
    ``line_no`` + ``floor``, or every line's when no line is given. Returns
    one entry per layout that changed (``line_no``, ``floor`` and what
    :func:`follow` tells). Nothing is written for a layout that already
    stands as the bulletin says."""
    if line_no is None:
        keys = layout_store.lines_of(obm_id)
    else:
        keys = [(int(line_no), int(floor or 0))]
    if not keys:
        return []
    operations = erp_data.ob_operations(obm_id)
    if not operations:
        return []
    today = timezone.localdate().isoformat()
    out = []
    for ln, fl in keys:
        done = layout_store.follow_bulletin(
            obm_id, ln, fl, lambda result: follow(result, operations),
            layout_date=today, user=user, refresh=refresh,
        )
        if done:
            out.append({"line_no": ln, "floor": fl, **done["sync"]})
    return out


def quiet_sync(obm_id: int, line_no=None, floor=None, **kwargs) -> list[dict]:
    """:func:`sync` for a caller that must go on when the bulletin or the
    layout tables cannot be reached."""
    try:
        return sync(obm_id, line_no, floor, **kwargs)
    except Exception:
        return []
