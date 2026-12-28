"""Pure line-balancing calculation — no Django, no DB.

Kept dependency-free so it can be unit-tested in isolation and mirrored to
JavaScript (frontend/src/lib/lineBalance.js) for live drag-and-drop recalc.

An ``operation`` is a plain dict with at least:
    {"seq": int, "operation_name": str, "machine_type": str, "smv": float}
optionally section / skill_grade / id.

balance_line(...) returns:
    {
      "total_smv", "target_per_hour", "takt_time", "working_hours", "day_target",
      "manpower_used", "station_count", "balance_pct", "bottleneck_station",
      "machine_requirement": {type: count},
      "stations": [ {station_no, machine_type, operations[], operator_count,
                     smv_total, smv_load, row, position, is_bottleneck} ],
    }
"""

from __future__ import annotations

import math
from typing import Optional


def _combine_adjacent(operations: list[dict], takt: float) -> list[dict]:
    """Group adjacent operations with the SAME machine type whose combined SMV
    fits within one takt — i.e. one operator can do them all. Sequence order is
    preserved."""
    groups: list[dict] = []
    current: Optional[dict] = None
    for op in operations:
        mt = op.get("machine_type") or ""
        smv = float(op.get("smv") or 0)
        if (
            current is not None
            and current["machine_type"] == mt
            and current["smv_total"] + smv <= takt + 1e-9
        ):
            current["operations"].append(op)
            current["smv_total"] += smv
        else:
            current = {"machine_type": mt, "operations": [op], "smv_total": smv}
            groups.append(current)
    return groups


def _load(group: dict) -> float:
    """Per-operator cycle time of a station."""
    return group["smv_total"] / max(1, group["operator_count"])


def _balance_to_manpower(groups: list[dict], manpower: int) -> None:
    """Add operators to the most-loaded station / remove from the least-loaded
    until the total operator count equals ``manpower`` (floor = one per
    station)."""
    total = sum(g["operator_count"] for g in groups)

    # add operators where they relieve the most load
    while total < manpower:
        target = max(groups, key=_load)
        target["operator_count"] += 1
        total += 1

    # remove operators from the least-loaded stations that still have spare
    while total > manpower:
        candidates = [g for g in groups if g["operator_count"] > 1]
        if not candidates:
            break  # every station is already at one operator
        target = min(candidates, key=_load)
        target["operator_count"] -= 1
        total -= 1


def _assign_flow(groups: list[dict], shape: str) -> None:
    """Number stations in sequence and lay them out in a snake flow."""
    n = len(groups)
    half = math.ceil(n / 2) if n else 0
    for i, g in enumerate(groups):
        g["station_no"] = i + 1
        g["position"] = i
        if shape == "straight":
            g["row"] = "A" if i < half else "B"
        else:  # u-shape / zig-zag also use two rows, snake back on row B
            g["row"] = "A" if i < half else "B"
        g["side"] = "input" if i == 0 else ("output" if i == n - 1 else "")


def balance_line(
    operations: list[dict],
    *,
    manpower: Optional[int] = None,
    target_per_hour: Optional[float] = None,
    efficiency: float = 0.6,
    working_hours: float = 8.0,
    shape: str = "straight",
) -> dict:
    """Balance an OB into stations. Provide manpower OR target_per_hour."""
    operations = sorted(operations, key=lambda o: o.get("seq", 0))
    total_smv = round(sum(float(o.get("smv") or 0) for o in operations), 4)
    if total_smv <= 0:
        raise ValueError("total SMV must be greater than zero")

    if not target_per_hour or target_per_hour <= 0:
        if not manpower or manpower <= 0:
            raise ValueError("provide either manpower or target_per_hour")
        target_per_hour = manpower * 60.0 * efficiency / total_smv
    target_per_hour = round(target_per_hour, 2)
    takt_time = round(60.0 / target_per_hour, 4)

    groups = _combine_adjacent(operations, takt_time)
    for g in groups:
        g["operator_count"] = max(1, round(g["smv_total"] / takt_time))
    if manpower and manpower > 0:
        _balance_to_manpower(groups, manpower)

    _assign_flow(groups, shape)

    loads = [_load(g) for g in groups] or [0]
    max_load = max(loads) or 1
    balance_pct = round((sum(loads) / len(loads)) / max_load * 100, 1)
    bottleneck_no = max(groups, key=_load)["station_no"] if groups else None

    machine_requirement: dict[str, int] = {}
    for g in groups:
        machine_requirement[g["machine_type"]] = (
            machine_requirement.get(g["machine_type"], 0) + g["operator_count"]
        )

    stations = [
        {
            "station_no": g["station_no"],
            "machine_type": g["machine_type"],
            "operations": g["operations"],
            "operator_count": g["operator_count"],
            "smv_total": round(g["smv_total"], 4),
            "smv_load": round(_load(g), 4),
            "row": g["row"],
            "side": g["side"],
            "position": g["position"],
            "is_bottleneck": g["station_no"] == bottleneck_no,
        }
        for g in groups
    ]

    return {
        "total_smv": total_smv,
        "target_per_hour": target_per_hour,
        "takt_time": takt_time,
        "working_hours": working_hours,
        "day_target": round(target_per_hour * working_hours),
        "manpower_used": sum(g["operator_count"] for g in groups),
        "station_count": len(stations),
        "balance_pct": balance_pct,
        "bottleneck_station": bottleneck_no,
        "machine_requirement": machine_requirement,
        "stations": stations,
    }


# ---------------------------------------------------------------- bulletin layout

def layout_id_status(operations: list[dict]) -> dict:
    """How far the bulletin's Layout ID column is filled in."""
    with_id = sum(1 for o in operations if o.get("layout_id"))
    return {"total": len(operations), "with_id": with_id,
            "complete": bool(operations) and with_id == len(operations)}


def _same_operation(op: dict) -> tuple:
    return (op.get("part_name") or "", op.get("operation_id") or op.get("operation_name") or "",
            op.get("machine_type") or "", float(op.get("smv") or 0))


def layout_from_bulletin(
    operations: list[dict],
    *,
    target_per_hour: Optional[float] = None,
    efficiency: float = 0.6,
    working_hours: float = 8.0,
) -> dict:
    """Arrange the line exactly as the bulletin says: every operation row sits
    at the position its Layout ID names.

    The bulletin is written one row per operator, so an operation that needs
    three operators appears on three rows with three layout ids — it is one
    operation (its SMV counts once) shared by three positions. Two rows with
    the same layout id are one position doing two operations.

    Returns what ``balance_line`` returns, plus ``operators`` (one per position,
    in layout-id order, each with its ``layout_id``), ``bottleneck_position``
    and ``arranged_by = "bulletin"``. Every row needs a layout id.
    """
    if not operations or any(not o.get("layout_id") for o in operations):
        raise ValueError("every operation needs a layout id")

    # operation -> the positions that do it, in layout order; numbered as stations
    by_op: dict[tuple, list[int]] = {}
    for o in sorted(operations, key=lambda o: (o["layout_id"], o.get("seq", 0))):
        ids = by_op.setdefault(_same_operation(o), [])
        if o["layout_id"] not in ids:
            ids.append(o["layout_id"])
    station_of = {key: i + 1 for i, key in enumerate(by_op)}

    total_smv = round(sum(key[3] for key in by_op), 4)
    if total_smv <= 0:
        raise ValueError("total SMV must be greater than zero")

    positions: dict[int, list[dict]] = {}
    for o in sorted(operations, key=lambda o: (o["layout_id"], o.get("seq", 0))):
        positions.setdefault(o["layout_id"], []).append(o)
    n = len(positions)

    if not target_per_hour or target_per_hour <= 0:
        target_per_hour = n * 60.0 * efficiency / total_smv
    target_per_hour = round(target_per_hour, 2)
    takt_time = round(60.0 / target_per_hour, 4)

    half = math.ceil(n / 2)
    slots = []
    for i, (layout_id, ops) in enumerate(positions.items()):
        first = _same_operation(ops[0])
        sharing = by_op[first]
        slots.append({
            "slot_no": i + 1,
            "layout_id": layout_id,
            "station_no": station_of[first],
            "sub_index": sharing.index(layout_id) + 1,     # k-th operator of this operation
            "operator_count": len(sharing),                # operators sharing it
            "machine_type": ops[0].get("machine_type") or "",
            "operations": ops,
            "smv_total": round(sum(float(o.get("smv") or 0) for o in ops), 4),
            # this operator's own share of the work at the position
            "smv_load": round(sum(float(o.get("smv") or 0) / len(by_op[_same_operation(o)]) for o in ops), 4),
            "row": "A" if i < half else "B",
            "side": "input" if i == 0 else ("output" if i == n - 1 else ""),
            "position": i,
        })

    loads = [s["smv_load"] for s in slots]
    max_load = max(loads) or 1
    for s in slots:
        s["is_bottleneck"] = s["smv_load"] >= max_load - 1e-9
    worst = next(s for s in slots if s["is_bottleneck"])

    machine_requirement: dict[str, int] = {}
    for s in slots:
        machine_requirement[s["machine_type"]] = machine_requirement.get(s["machine_type"], 0) + 1

    stations = []
    for key, ids in by_op.items():
        mine = [s for s in slots if s["layout_id"] in ids]
        stations.append({
            "station_no": station_of[key],
            "machine_type": key[2],
            "operations": [o for o in mine[0]["operations"] if _same_operation(o) == key],
            "operator_count": len(ids),
            "layout_ids": ids,
            "smv_total": round(key[3], 4),
            "smv_load": round(key[3] / len(ids), 4),
            "row": mine[0]["row"],
            "side": mine[0]["side"],
            "position": mine[0]["position"],
            "is_bottleneck": worst["layout_id"] in ids,
        })

    return {
        "total_smv": total_smv,
        "target_per_hour": target_per_hour,
        "takt_time": takt_time,
        "working_hours": working_hours,
        "day_target": round(target_per_hour * working_hours),
        "manpower_used": n,
        "station_count": len(stations),
        "balance_pct": round((sum(loads) / len(loads)) / max_load * 100, 1),
        "bottleneck_station": worst["station_no"],
        "bottleneck_position": worst["layout_id"],
        "machine_requirement": machine_requirement,
        "stations": stations,
        "operators": slots,
        "arranged_by": "bulletin",
    }
