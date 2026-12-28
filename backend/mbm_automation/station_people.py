"""Who is ASSIGNED to each line-layout station and who is WORKING there.

For every station of the layout a line is listed by:

* ``assigned`` — the employee the Operation Bulletin puts on the station's
  process (the Employee ID written on its bulletin rows), with whether that
  person has the skill for the process and where they punched in today;
* ``working``  — everyone who punched into the station's machine today, each
  with whether THEY have the skill and whether they are the assigned person.

People on machines that are not placed in the layout are listed per machine,
with the station the bulletin assigns them to (when there is one).

:func:`build` is pure — the HR / skill-matrix lookups are passed in.
"""

from __future__ import annotations

from typing import Any, Callable

from line_planner.balancer import bulletin_employee

SKILL_LABEL = {
    "top": "Top skill",
    "has": "Skilled",
    "similar": "Similar skill",
    "none": "No skill",
    "ungraded": "Not graded",
}


def operator_pieces(scans, qty_of: Callable, wall: Callable | None = None) -> tuple[int, dict[str, int]]:
    """Pieces one operator produced on one machine, from their own scans.

    ``scans``  = [(logged_at, flag9), …] of that operator on that machine
    ``qty_of`` = bundle qty of a scanned barcode
    ``wall``   = logged_at → wall-clock datetime of the sewing floor

    Counted exactly like the machine's hourly output (bundle qty of every
    scanned barcode, bucketed by the hour of the scan), so the operators of
    a machine add up to the machine's output. Returns (total, {hour: pcs}).
    """
    by_hour: dict[int, int] = {}
    for logged_at, flag9 in scans:
        key = (flag9 or "").strip() if isinstance(flag9, str) else str(flag9 or "")
        if key in ("", "0"):
            continue
        at = (wall(logged_at) if wall else None) or logged_at
        by_hour[at.hour] = by_hour.get(at.hour, 0) + int(qty_of(flag9) or 0)
    return (
        int(sum(by_hour.values())),
        {str(h): int(v) for h, v in sorted(by_hour.items()) if v},
    )


def slot_key(plan: dict, slot: dict) -> str:
    """Stable key of one station of a plan (matches the dashboard rows)."""
    no = slot.get("slot_no") if slot.get("slot_no") is not None else slot.get("station_no")
    return f"{plan.get('floor')}-{plan.get('line')}-{no}"


def _same(a: Any, b: Any) -> bool:
    a, b = str(a or "").strip().upper(), str(b or "").strip().upper()
    return bool(a) and a == b


def _skill(profile: dict | None, slot: dict, match: Callable) -> dict:
    """Compact skill verdict of one person for one station."""
    ops = [
        {
            "operation_id": o.get("operation_id"),
            "operation_name": o.get("name") or o.get("operation_name") or "",
            "machine_type": o.get("machine_type") or slot.get("machine_type") or "",
        }
        for o in slot.get("operations") or []
    ]
    res = match(profile, ops, slot.get("machine_type")) or {}
    reason = res.get("reason") or "ungraded"
    assigned = res.get("assigned_skill") or {}
    eff = assigned.get("efficiency")
    if eff is None and profile:
        eff = profile.get("avg_efficiency")
    return {
        "level": res.get("level"),                    # green | yellow | red | None
        "reason": reason,                             # top | has | similar | none | ungraded
        "label": SKILL_LABEL.get(reason, "Not graded"),
        "has_skill": reason in ("top", "has"),
        "efficiency": eff,
        "matched_operation": assigned.get("operation_name"),
        "top_skill": (res.get("top_skill") or {}).get("operation_name"),
        "grade": (profile or {}).get("process_grade"),
    }


def build(
    *,
    plans: list[dict],
    row_employees: dict[int, dict],
    staff: dict[str, list[dict]],
    hr_for_uid: Callable[[str], dict | None],
    hr_for_associate: Callable[[str], dict | None],
    skill_profile: Callable[[str | None, Any], dict | None],
    match: Callable,
) -> dict:
    """``plans``         the layouts the lines are listed by (``station_plans``)
    ``row_employees`` {obm_id: {bulletin row id: employee id}}
    ``staff``         {machine no: [punch row, …]} from ``staff_punch_summary``
    """
    # everyone who punched today, with their HR identity
    working: dict[str, list[dict]] = {}
    punched_at: dict[str, list[int]] = {}  # associate id → machines punched
    for mid, rows in (staff or {}).items():
        people = []
        for row in rows or []:
            uid = str(row.get("operator_id") or "").strip()
            hr = hr_for_uid(uid) or {}
            assoc = str(hr.get("hr_associate_id") or "").strip()
            people.append(
                {
                    "uid": uid,
                    "card_no": assoc or uid,
                    "associate_id": assoc,
                    "name": row.get("name") or hr.get("operator_name") or uid,
                    "designation": row.get("designation") or "",
                    "photo_url": hr.get("operator_photo_url"),
                    "in_time": row.get("in_time"),
                    "out_time": row.get("out_time"),
                    "still_in": bool(row.get("still_in")),
                    "working_display": row.get("working_display"),
                    "actual_display": row.get("actual_display"),
                    "_temp": hr.get("hr_temp_id"),
                }
            )
            if assoc:
                punched_at.setdefault(assoc.upper(), []).append(int(mid))
        working[str(mid)] = people

    stations: dict[str, dict] = {}
    placed: set[str] = set()
    assigned_station: dict[str, tuple[dict, dict]] = {}  # associate id → (plan, slot)

    for plan in plans or []:
        employees = row_employees.get(int(plan.get("obm_id") or 0)) or {}
        for slot in plan.get("stations") or []:
            emp = bulletin_employee(slot.get("operations"), employees)
            assigned = None
            if emp:
                hr = hr_for_associate(emp) or {}
                machines_today = punched_at.get(emp.upper(), [])
                assigned = {
                    "card_no": emp,
                    "associate_id": emp,
                    "name": hr.get("operator_name") or emp,
                    "designation": hr.get("operator_designation") or "",
                    "photo_url": hr.get("operator_photo_url"),
                    "skill": _skill(skill_profile(emp, hr.get("hr_temp_id")), slot, match),
                    "present": bool(machines_today),
                    # where they punched today when it is not this station's machine
                    "at_machines": [m for m in machines_today if m != slot.get("machine_no")],
                }
                assigned_station.setdefault(emp.upper(), (plan, slot))

            people = []
            mno = slot.get("machine_no")
            if mno is not None and str(mno) not in placed:
                placed.add(str(mno))
                for p in working.get(str(mno), []):
                    q = {k: v for k, v in p.items() if not k.startswith("_")}
                    q["skill"] = _skill(skill_profile(p["associate_id"] or None, p["_temp"]), slot, match)
                    q["is_assigned"] = _same(p["associate_id"], emp)
                    people.append(q)
            stations[slot_key(plan, slot)] = {"assigned": assigned, "working": people}

    # machines that are not placed in a layout: who works there, and the
    # station the bulletin assigns that person to (their skill is for it)
    machines: dict[str, list[dict]] = {}
    for mid, people in working.items():
        if mid in placed:
            continue
        out = []
        for p in people:
            q = {k: v for k, v in p.items() if not k.startswith("_")}
            q["is_assigned"] = False
            hit = assigned_station.get(p["associate_id"].upper()) if p["associate_id"] else None
            if hit:
                plan, slot = hit
                q["assigned_station"] = slot.get("station_no")
                q["assigned_process"] = " + ".join(o.get("name") or "" for o in slot.get("operations") or [])
                q["skill"] = _skill(skill_profile(p["associate_id"], p["_temp"]), slot, match)
            else:
                q["assigned_station"] = None
                q["skill"] = None  # no station to judge the skill against
            out.append(q)
        machines[mid] = out

    return {"stations": stations, "machines": machines}
