"""Who sews what: the best-skilled employee for each station of a bulletin.

A station is the rows of one Layout ID (a row without one stands alone), and
one person works it. The skill matrix grades people per operation; the person
with the highest grade for a station's operation takes it, and each person
takes one station only. Equal grades are settled by chance.

Pure — the skill grades and the random source are passed in.
"""

from __future__ import annotations

import random as _random


def _text(v) -> str:
    return str(v or "").strip()


def _stations(rows) -> list[list[dict]]:
    """The rows grouped as stations, in bulletin order."""
    by_layout: dict[str, list[dict]] = {}
    out: list[list[dict]] = []
    for row in rows or []:
        layout = _text(row.get("layout_id"))
        if not layout:
            out.append([row])
        elif layout in by_layout:
            by_layout[layout].append(row)
        else:
            by_layout[layout] = [row]
            out.append(by_layout[layout])
    return out


def pick(rows, skills, rng=None) -> dict:
    """Employees for the rows that have none.

    ``rows``: ``{key, operation_id, layout_id, employee_id}`` in bulletin order.
    ``skills``: operation id → ``[{employee_id, efficiency, earn_point}]``.

    Returns ``{"picks": [{key, employee_id, efficiency}], "kept": n,
    "unskilled": n}`` — ``kept`` rows already had an employee, ``unskilled``
    rows found nobody graded for their operation who was still free.
    A row keeps the employee it has; a free row of a station that already has
    a person takes that person.
    """
    rng = rng or _random
    picks: list[dict] = []
    kept = 0
    taken: set[str] = set()
    open_stations: list[list[dict]] = []

    for station in _stations(rows):
        have = [_text(r.get("employee_id")) for r in station if _text(r.get("employee_id"))]
        kept += len(have)
        taken.update(have)
        free = [r for r in station if not _text(r.get("employee_id"))]
        if not free:
            continue
        if have:
            picks += [{"key": r.get("key"), "employee_id": have[0], "efficiency": None} for r in free]
        else:
            open_stations.append(free)

    # every (station, person) pair with the person's best grade for the station
    offers = []
    for i, station in enumerate(open_stations):
        best: dict[str, tuple] = {}
        for r in station:
            for s in skills.get(r.get("operation_id")) or []:
                emp = _text(s.get("employee_id"))
                if not emp or emp in taken:
                    continue
                grade = (float(s.get("efficiency") or 0), float(s.get("earn_point") or 0))
                if emp not in best or grade > best[emp]:
                    best[emp] = grade
        offers += [(grade, rng.random(), i, emp) for emp, grade in best.items()]

    # the highest grade first; chance settles equal grades
    settled: dict[int, tuple] = {}
    for grade, _, i, emp in sorted(offers, key=lambda o: (o[0], o[1]), reverse=True):
        if i in settled or emp in taken:
            continue
        settled[i] = (emp, grade[0])
        taken.add(emp)

    unskilled = 0
    for i, station in enumerate(open_stations):
        if i not in settled:
            unskilled += len(station)
            continue
        emp, eff = settled[i]
        picks += [{"key": r.get("key"), "employee_id": emp, "efficiency": eff} for r in station]
    return {"picks": picks, "kept": kept, "unskilled": unskilled}
