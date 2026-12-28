"""Who scanned a bundle part at the sewing stations — for Quality Check.

A part's slip barcode is scanned on the IoT device of every machine that
sews it. Each scan row of the sewing log carries the operator's card (RFID)
number, so the people who worked on the part are known: who, on which
machine, when — and, from the saved line layout of the bundle's style, which
process that machine does.

Pure: the callers hand in the rows and the lookups.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable


def build(
    stations: Iterable[dict],
    scans: Iterable[tuple],
    *,
    hr_for_uid: Callable[[str], dict | None],
    process_for: Callable[[int, Any, Any, Any], dict | None],
    wall: Callable[[Any], Any] = lambda dt: dt,
) -> list[dict]:
    """The people who scanned ONE part, in the order they scanned it.

    ``stations`` — the part's production-count rows ``{machin_id, floor, line,
    date}``; ``scans`` — the sewing-log scans of the part's barcode
    ``(machin_id, machin_user, logged_at)``. One entry per machine + operator
    (a re-scan keeps the first time and counts up). A station nobody's card is
    known for still gets an entry, without a person.

    ``hr_for_uid(uid)`` → HR profile or ``None``; ``process_for(machin_id,
    floor, line, date)`` → ``{station_no, names, smv}`` or ``None``;
    ``wall(dt)`` → factory wall-clock datetime.
    """
    by_machine: dict[int, dict] = {}
    for s in stations or []:
        try:
            mid = int(s.get("machin_id") or 0)
        except (TypeError, ValueError):
            continue
        if mid > 0:
            by_machine.setdefault(mid, s)

    people: dict[tuple[int, str], dict] = {}
    for mid, uid, logged_at in sorted(scans or [], key=lambda r: (r[2] is None, r[2])):
        try:
            mid = int(mid or 0)
        except (TypeError, ValueError):
            continue
        uid = str(uid or "").strip()
        if mid <= 0 or not uid:
            continue
        key = (mid, uid)
        if key in people:
            people[key]["scans"] += 1
            continue
        st = by_machine.get(mid) or {}
        when = wall(logged_at) if logged_at else None
        day = when.date() if when else st.get("date")
        people[key] = _entry(mid, st, day, when, uid, hr_for_uid(uid), process_for)

    out = list(people.values())
    seen = {mid for mid, _ in people}
    for mid, st in by_machine.items():
        if mid not in seen:
            out.append(_entry(mid, st, st.get("date"), None, "", None, process_for))
    return out


def _entry(mid, st, day, when, uid, profile, process_for) -> dict:
    proc = process_for(mid, st.get("floor"), st.get("line"), day) or {}
    profile = profile or {}
    name = (profile.get("operator_name") or "").strip()
    return {
        "machin_id": mid,
        "floor": st.get("floor"),
        "line": st.get("line"),
        "date": day.isoformat() if hasattr(day, "isoformat") else (str(day) if day else None),
        "time": _ampm(when),
        "scans": 1 if uid else 0,
        "operator_id": uid or None,
        "card_no": profile.get("hr_associate_id") or profile.get("hr_temp_id") or uid or None,
        "name": name if name and name != "—" else (f"Card {uid}" if uid else None),
        "designation": profile.get("operator_designation") or None,
        "photo_url": profile.get("operator_photo_url") or None,
        "station_no": proc.get("station_no"),
        "process": list(proc.get("names") or []),
        "smv": proc.get("smv"),
    }


def _ampm(when) -> str | None:
    if not when:
        return None
    return f"{when.hour % 12 or 12}:{when.minute:02d} {'AM' if when.hour < 12 else 'PM'}"
