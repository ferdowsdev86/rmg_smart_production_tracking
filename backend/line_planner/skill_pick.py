"""Who sews what: an employee of the line for each station of a bulletin.

A station is the rows of one Layout ID (a row without one stands alone), and
one person works it; each person takes one station only. People are set in
order of how well they fit:

    exact   — graded in the skill matrix for the station's operation
    similar — graded for an operation of a like name
    machine — graded on the station's machine type
    list    — the line's remaining people: the graded ones by their average
              efficiency, then those the matrix does not grade

Inside one kind the higher efficiency goes first, and equal fits are settled
by chance. So the best-skilled people stand on the operations they know, and
the rest of the line fills the remaining stations — every station gets a
person while the line has people left.

Pure — the people, their grades and the random source are passed in.
"""

from __future__ import annotations

import random as _random
import re

BASES = ("list", "machine", "similar", "exact")   # weakest first

# words too generic to prove two operation names are alike
_STOP = {
    "by", "the", "and", "with", "for", "of", "to", "at", "on", "in",
    "join", "attach", "make", "sew", "stitch", "close", "mark", "set",
    "part", "single", "double", "both", "side", "top", "cut", "tack",
}


def _text(v) -> str:
    return str(v or "").strip()


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _words(name) -> frozenset:
    return frozenset(
        w for w in re.findall(r"[a-z0-9]+", _text(name).lower()) if len(w) >= 3 and w not in _STOP
    )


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


def _fit(person: dict, station: list[dict]) -> tuple:
    """How well the person fits the station: (kind, closeness, efficiency,
    earn point) — larger is better; kind indexes :data:`BASES`."""
    best = (0, 0, _f(person.get("average")), 1.0 if person.get("skills") else 0.0)
    for row in station:
        op_id = row.get("operation_id")
        want = _words(row.get("operation_name"))
        machine = _text(row.get("machine_name")).upper()
        for s in person.get("skills") or []:
            eff, earn = _f(s.get("efficiency")), _f(s.get("earn_point"))
            same_machine = 1 if machine and _text(s.get("machine_type")).upper() == machine else 0
            if op_id and s.get("operation_id") == op_id:
                fit = (3, 0, eff, earn)
            else:
                alike = len(want & _words(s.get("operation_name"))) if want else 0
                if alike:
                    fit = (2, alike * 2 + same_machine, eff, earn)
                elif same_machine:
                    fit = (1, 0, eff, earn)
                else:
                    continue
            best = max(best, fit)
    return best


def pick(rows, people, rng=None) -> dict:
    """Employees for the rows that have none.

    ``rows``: ``{key, operation_id, operation_name, machine_name, layout_id,
    employee_id}`` in bulletin order.
    ``people``: the line's employees, ``{employee_id, average, skills:
    [{operation_id, operation_name, machine_type, efficiency, earn_point}]}``.

    Returns ``{"picks": [{key, employee_id, basis, efficiency}], "kept": n,
    "unfilled": n, "by_basis": {basis: rows}}`` — ``kept`` rows already had an
    employee, ``unfilled`` rows found the line out of people. A row keeps the
    employee it has; a free row of a station that already has a person takes
    that person.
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
            picks += [{"key": r.get("key"), "employee_id": have[0], "basis": "station", "efficiency": None}
                      for r in free]
        else:
            open_stations.append(free)

    offers = []
    seen: set[str] = set()
    for person in people or []:
        emp = _text(person.get("employee_id"))
        if not emp or emp in taken or emp in seen:
            continue
        seen.add(emp)
        offers += [(_fit(person, station), rng.random(), i, emp) for i, station in enumerate(open_stations)]

    # the best fit first; chance settles equal fits
    settled: dict[int, tuple] = {}
    for fit, _, i, emp in sorted(offers, key=lambda o: (o[0], o[1]), reverse=True):
        if i in settled or emp in taken:
            continue
        settled[i] = (emp, fit)
        taken.add(emp)

    unfilled = 0
    by_basis: dict[str, int] = {}
    for i, station in enumerate(open_stations):
        if i not in settled:
            unfilled += len(station)
            continue
        emp, fit = settled[i]
        basis = BASES[fit[0]]
        by_basis[basis] = by_basis.get(basis, 0) + len(station)
        picks += [{"key": r.get("key"), "employee_id": emp, "basis": basis,
                   "efficiency": fit[2] if fit[0] else None} for r in station]
    return {"picks": picks, "kept": kept, "unfilled": unfilled, "by_basis": by_basis}
