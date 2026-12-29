"""Machine-wise ACTUAL efficiency from the saved Line Layout.

The saved layout of the style a machine is sewing says which process(es) its
station does, their SMV and the line's hour target:

    earned minutes = Σ over styles (pieces of the style × station SMV)
    efficiency %   = earned minutes ÷ worked minutes × 100
                     (pieces of a style without a layout cannot be valued:
                     the worked minutes are then shared by pieces and only
                     the valued share is used — an estimate)
    hour target    = layout target/hr × the station's share of its process
                     (a process shared by two stations gives each half)

A line often sews more than one style in a day. Every style's pieces are
valued with that style's OWN layout, so a machine's efficiency and hour
target follow how much of each style it actually produced.

A sewn style finds its layout by name: the same text, else the same style
under another spelling of the ERP, else another colour of the same article
(:mod:`mbm_automation.style_names`). A row says how it was matched
(``match``) and what the bundles call the style (``label``, ``sewn_as``).

Everything in this module is pure (no DB) except :func:`load_layout_rows`.
"""

from __future__ import annotations

import time
from typing import Any, Iterable

from mbm_automation import style_names
from mbm_automation.style_names import style_key  # noqa: F401  (used by callers)

# why a style's pieces could not be valued
NO_LAYOUT = "no_layout"          # nothing saved for this style on the line
NOT_IN_LAYOUT = "not_in_layout"  # a layout exists but this machine is not in it


def _num(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return 0.0
    return out if out == out else 0.0  # NaN → 0


def layout_slots(result: dict | None) -> list[dict]:
    """Every position of one saved layout ``result`` in line order — also
    the ones without a machine: station, process(es), SMV and hour target
    (the line target × the position's share of a shared process)."""
    result = result if isinstance(result, dict) else {}
    target = _num(result.get("target_per_hour"))
    out: list[dict] = []
    for slot in result.get("operators") or []:
        if not isinstance(slot, dict):
            continue
        try:
            machine_no = int(str(slot.get("machine_no") or "").strip())
        except ValueError:
            machine_no = None
        ops = [
            {
                "name": str(o.get("operation_name") or "").strip(),
                "smv": round(_num(o.get("smv")), 3),
                # bulletin row id + operation id: who the bulletin assigns
                # to the process and the skill-matrix match
                **({"id": o["id"]} if o.get("id") is not None else {}),
                **({"operation_id": o["operation_id"]} if o.get("operation_id") is not None else {}),
            }
            for o in slot.get("operations") or []
            if isinstance(o, dict)
        ]
        smv = _num(slot.get("smv_total")) or sum(o["smv"] for o in ops)
        load = _num(slot.get("smv_load"))
        count = max(1, int(_num(slot.get("operator_count")) or 1))
        share = min(1.0, load / smv) if smv > 0 and load > 0 else 1.0 / count
        out.append(
            {
                "slot_no": slot.get("slot_no"),
                "station_no": slot.get("station_no"),
                "layout_id": slot.get("layout_id"),
                "machine_no": machine_no,
                "machine_type": str(slot.get("machine_type") or ""),
                "operations": ops,
                "smv": round(smv, 3),
                "target_per_hour": round(target * share, 1) if target > 0 else 0.0,
            }
        )
    out.sort(key=lambda s: (_num(s["station_no"]), _num(s["slot_no"])))
    return out


def machine_slots(result: dict | None) -> dict[int, dict]:
    """``{machine no: station info}`` from one saved layout ``result``.

    A machine that sits on more than one position does all of them: its
    processes are joined, the SMVs added and the smaller target kept.
    """
    out: dict[int, dict] = {}
    for slot in layout_slots(result):
        machine_no = slot["machine_no"]
        if machine_no is None:
            continue
        info = {k: slot[k] for k in ("station_no", "layout_id", "machine_type", "smv", "target_per_hour")}
        info["operations"] = list(slot["operations"])
        prev = out.get(machine_no)
        if prev is None:
            out[machine_no] = info
            continue
        prev["operations"] = prev["operations"] + info["operations"]
        prev["smv"] = round(prev["smv"] + info["smv"], 3)
        targets = [t for t in (prev["target_per_hour"], info["target_per_hour"]) if t > 0]
        prev["target_per_hour"] = min(targets) if targets else 0.0
    return out


def build_index(layout_rows: Iterable[dict]) -> dict[tuple[int, int, str], dict]:
    """``{(floor, line, style key): layout}`` — the newest save wins when a
    style has more than one layout on the same line."""
    index: dict[tuple[int, int, str], dict] = {}
    for row in layout_rows or []:
        result = row.get("result") if isinstance(row.get("result"), dict) else {}
        style_no = str((result.get("style") or {}).get("stl_no") or row.get("style_no") or "").strip()
        key = (int(_num(row.get("floor"))), int(_num(row.get("line_no"))), style_key(style_no))
        if not key[2]:
            continue
        entry = {
            "obm_id": int(_num(row.get("obm_id"))) or None,
            "style_no": style_no,
            "target_per_hour": round(_num(result.get("target_per_hour")), 1),
            "updated_at": str(row.get("updated_at") or ""),
            "machines": machine_slots(result),
            "slots": layout_slots(result),
        }
        prev = index.get(key)
        if prev is None or entry["updated_at"] >= prev["updated_at"]:
            index[key] = entry
    return index


def resolve(index: dict, line_key: tuple[int, int], style: Any) -> tuple[str, str | None]:
    """The layout on a line that a sewn style belongs to: ``(style key of the
    layout in the index, how it matched)``. Without one the style keeps its
    own key and the match is None. The closest match wins, then the newest
    save."""
    skey = style_key(style)
    if not skey:
        return "", None
    line_key = (int(line_key[0]), int(line_key[1]))
    if (line_key[0], line_key[1], skey) in index:
        return skey, style_names.EXACT
    best: tuple[int, str, str] | None = None  # (rank, updated_at, key)
    for (floor, line, key), entry in index.items():
        if (floor, line) != line_key:
            continue
        how = style_names.style_match(skey, key)
        if how is None:
            continue
        rank, saved = style_names.RANK[how], entry["updated_at"]
        if best is None or rank < best[0] or (rank == best[0] and saved > best[1]):
            best = (rank, saved, key)
    if best is None:
        return skey, None
    return best[2], next(h for h, r in style_names.RANK.items() if r == best[0])


def _latest_layout_with(index: dict, line_key: tuple[int, int], machine_no: int) -> str:
    """Style key of the newest layout on the line that holds this machine."""
    best = ("", "")
    for (floor, line, skey), entry in index.items():
        if (floor, line) == line_key and machine_no in entry["machines"]:
            if entry["updated_at"] >= best[0]:
                best = (entry["updated_at"], skey)
    return best[1]


def compute(
    *,
    machines: dict[int, tuple[int, int]],
    pieces: dict[int, dict[str, dict[int, int]]],
    index: dict[tuple[int, int, str], dict],
    worked: dict[int, tuple[float, str]],
    last_style: dict[int, str] | None = None,
    line_last_style: dict[tuple[int, int], str] | None = None,
) -> dict[str, dict]:
    """Per-machine process, SMV, hour target and actual efficiency.

    ``machines``        {machine no: (floor, line)}
    ``pieces``          {machine no: {style no: {hour: pieces}}}
    ``worked``          {machine no: (worked minutes, "punch" | "clock")}
    ``last_style``      {machine no: style of its latest scan}
    ``line_last_style`` {(floor, line): style of the line's latest scan}
    """
    last_style = last_style or {}
    line_last_style = line_last_style or {}
    out: dict[str, dict] = {}
    resolved: dict[tuple, tuple[str, str | None]] = {}

    def layout_of(line_key: tuple[int, int], style: Any) -> tuple[str, str | None]:
        """The key a sewn style is listed under — its layout's when it has one."""
        key = (line_key, style_key(style))
        if key not in resolved:
            resolved[key] = resolve(index, line_key, style)
        return resolved[key]

    for machine_no, line_key in machines.items():
        line_key = (int(line_key[0]), int(line_key[1]))
        # the style this machine is on NOW: its own latest scan, else the
        # line's latest scan, else the newest layout that holds the machine
        current = (
            layout_of(line_key, last_style.get(machine_no))[0]
            or layout_of(line_key, line_last_style.get(line_key))[0]
            or _latest_layout_with(index, line_key, machine_no)
        )

        rows: dict[str, dict] = {}

        def row_for(skey: str, label: str) -> dict:
            row = rows.get(skey)
            if row is not None:
                return row
            entry = index.get((line_key[0], line_key[1], skey)) if skey else None
            slot = entry["machines"].get(machine_no) if entry else None
            row = {
                "style": (entry or {}).get("style_no") or label or "Unknown style",
                # what the bundles call the style ({name: pieces}) and how
                # that name found the layout
                "sewn": {},
                "match": None,
                "obm_id": (entry or {}).get("obm_id"),
                "mapped": slot is not None,
                "reason": None if slot is not None else (NOT_IN_LAYOUT if entry else NO_LAYOUT),
                "station_no": (slot or {}).get("station_no"),
                "layout_id": (slot or {}).get("layout_id"),
                "operations": (slot or {}).get("operations") or [],
                "smv": (slot or {}).get("smv") or 0.0,
                "target_per_hour": (slot or {}).get("target_per_hour") or 0.0,
                "pcs": 0,
                "by_hour": {},
                "earned_min": 0.0,
                "current": bool(skey) and skey == current,
            }
            rows[skey] = row
            return row

        for style, by_hour in (pieces.get(machine_no) or {}).items():
            pcs = sum(int(v or 0) for v in by_hour.values())
            if pcs <= 0:
                continue
            # pieces without a style (legacy pulse) follow the current style
            name = str(style or "").strip()
            skey, how = layout_of(line_key, name)
            if not skey:
                skey, how = current, None
            row = row_for(skey, name)
            row["pcs"] += pcs
            if name:
                row["sewn"][name] = row["sewn"].get(name, 0) + pcs
            if how and style_names.RANK[how] > style_names.RANK.get(row["match"], -1):
                row["match"] = how
            for hour, qty in by_hour.items():
                if qty:
                    row["by_hour"][int(hour)] = row["by_hour"].get(int(hour), 0) + int(qty)

        if not rows and current:
            row_for(current, "")  # nothing sewn yet: show the planned process

        earned = 0.0
        mapped_pcs = unmapped_pcs = 0
        hours_needed = 0.0  # Σ pieces ÷ target = hours the output should take
        hour_num: dict[int, float] = {}
        hour_den: dict[int, float] = {}
        for row in rows.values():
            if not row["mapped"]:
                unmapped_pcs += row["pcs"]
                continue
            mapped_pcs += row["pcs"]
            row["earned_min"] = round(row["pcs"] * row["smv"], 1)
            earned += row["pcs"] * row["smv"]
            target = row["target_per_hour"]
            if target > 0:
                hours_needed += row["pcs"] / target
                for hour, qty in row["by_hour"].items():
                    hour_num[hour] = hour_num.get(hour, 0.0) + qty
                    hour_den[hour] = hour_den.get(hour, 0.0) + qty / target

        ordered = sorted(rows.values(), key=lambda r: (not r["current"], -r["pcs"], r["style"]))
        for row in ordered:
            row["by_hour"] = {str(h): q for h, q in sorted(row["by_hour"].items())}
            row["label"], row["sewn_as"] = _names(row["style"], row["sewn"])
        lead = next((r for r in ordered if r["mapped"]), None)

        if hours_needed > 0:
            target_per_hour = round(mapped_pcs / hours_needed, 1)
        else:
            target_per_hour = (lead or {}).get("target_per_hour") or None

        minutes, basis = worked.get(machine_no) or (0.0, "clock")
        minutes = max(0.0, _num(minutes))
        # Pieces of a style that could not be valued still took time: the
        # worked minutes are shared by pieces, and only the valued share
        # counts against the earned minutes (an estimate — flagged partial).
        total_pcs = mapped_pcs + unmapped_pcs
        valued_min = minutes * mapped_pcs / total_pcs if total_pcs else 0.0
        eff = round(earned / valued_min * 100, 1) if valued_min > 0 else None

        out[str(machine_no)] = {
            "styles": ordered,
            "current_style": next((r["style"] for r in ordered if r["current"]), None),
            "smv": (lead or {}).get("smv") or None,
            "target_per_hour": target_per_hour,
            "hour_targets": {
                str(h): round(hour_num[h] / hour_den[h], 1)
                for h in sorted(hour_num)
                if hour_den.get(h, 0) > 0
            },
            "earned_min": round(earned, 1),
            "worked_min": int(round(minutes)),
            "worked_basis": basis,
            "valued_min": int(round(valued_min)),
            "eff_pct": eff,
            "eff_partial": eff is not None and unmapped_pcs > 0,
            "mapped_pcs": mapped_pcs,
            "unmapped_pcs": unmapped_pcs,
        }
    return out


def _names(style: str, sewn: dict[str, int]) -> tuple[str, list[str]]:
    """``(label, sewn_as)``: the name most pieces were scanned under, and the
    names scanned that are not the layout's own."""
    names = sorted(sewn, key=lambda n: (-sewn[n], n))
    return (names[0] if names else style), [n for n in names if style_key(n) != style_key(style)]


def summarise(per_machine: dict[str, dict]) -> dict:
    """Line roll-up: efficiency over the machines that could be valued and
    the styles sewn today with whether each has a layout."""
    earned = worked = 0.0
    valued = not_valued = 0
    styles: dict[str, dict] = {}
    for info in per_machine.values():
        if info.get("eff_pct") is not None:
            earned += info["earned_min"]
            worked += info["valued_min"]
            valued += 1
        if info.get("unmapped_pcs", 0) > 0:
            not_valued += 1
        for row in info.get("styles") or []:
            if row["pcs"] <= 0:
                continue
            s = styles.setdefault(
                style_key(row["style"]),
                {"style": row["style"], "obm_id": row["obm_id"], "has_layout": False,
                 "pcs": 0, "mapped_pcs": 0, "machines": 0, "mapped_machines": 0,
                 "sewn": {}, "match": None},
            )
            s["pcs"] += row["pcs"]
            s["machines"] += 1
            for name, qty in (row.get("sewn") or {}).items():
                s["sewn"][name] = s["sewn"].get(name, 0) + qty
            how = row.get("match")
            if how and style_names.RANK[how] > style_names.RANK.get(s["match"], -1):
                s["match"] = how
            if row["reason"] != NO_LAYOUT:
                s["has_layout"] = True
                s["obm_id"] = s["obm_id"] or row["obm_id"]
            if row["mapped"]:
                s["mapped_pcs"] += row["pcs"]
                s["mapped_machines"] += 1
    for s in styles.values():
        s["label"], s["sewn_as"] = _names(s["style"], s["sewn"])
    return {
        "eff_pct": round(earned / worked * 100, 1) if worked > 0 else None,
        "earned_min": int(round(earned)),
        "worked_min": int(round(worked)),
        "machines": valued,
        "machines_with_unvalued_pcs": not_valued,
        "styles": sorted(styles.values(), key=lambda s: -s["pcs"]),
    }


def station_plans(
    *,
    index: dict[tuple[int, int, str], dict],
    machines: dict[int, tuple[int, int]],
    per_machine: dict[str, dict],
    line_last_style: dict[tuple[int, int], str] | None = None,
) -> list[dict]:
    """The line layouts each line can be listed by — per line, the layout of
    every style it sewed today that has one, the ``default`` one first.

    The default is the layout of the style the line sews NOW; when that
    style has none, the layout of the style with the most pieces today;
    else the newest layout saved for the line. ``stations`` are all the
    positions of a layout in line order with their process(es), SMV, hour
    target and machine (or None); ``pcs`` = pieces of the style today.
    """
    line_last_style = line_last_style or {}
    pcs: dict[tuple[int, int, str], int] = {}
    scanned_as: dict[tuple[int, int, str], dict[str, int]] = {}
    for machine_no, line_key in machines.items():
        for row in (per_machine.get(str(machine_no)) or {}).get("styles") or []:
            key = (int(line_key[0]), int(line_key[1]), style_key(row["style"]))
            pcs[key] = pcs.get(key, 0) + int(row["pcs"] or 0)
            names = scanned_as.setdefault(key, {})
            for name, qty in (row.get("sewn") or {}).items():
                names[name] = names.get(name, 0) + qty

    plans = []
    for line_key in sorted({(int(f), int(ln)) for f, ln in machines.values()}):
        layouts = {k[2]: v for k, v in index.items() if (k[0], k[1]) == line_key}
        if not layouts:
            continue
        now = resolve(index, line_key, line_last_style.get(line_key))[0]
        sewn = sorted(
            (k for k in layouts if pcs.get((*line_key, k), 0) > 0),
            key=lambda k: (-pcs[(*line_key, k)], k),
        )
        if now in layouts:
            lead = now
        elif sewn:
            lead = sewn[0]
        else:
            lead = max(layouts, key=lambda k: layouts[k]["updated_at"])
        for skey in [lead, *(k for k in sewn if k != lead)]:
            entry = layouts[skey]
            label, sewn_as = _names(entry["style_no"], scanned_as.get((*line_key, skey), {}))
            plans.append(
                {
                    "floor": line_key[0],
                    "line": line_key[1],
                    "style": entry["style_no"],
                    "label": label,
                    "sewn_as": sewn_as,
                    "obm_id": entry["obm_id"],
                    "target_per_hour": entry["target_per_hour"],
                    "default": skey == lead,
                    "pcs": pcs.get((*line_key, skey), 0),
                    "stations": entry["slots"],
                }
            )
    return plans


def clock_minutes(now_wall, on_date, *, start_hour: int, day_minutes: int,
                  break_minutes: int, break_from_hour: int) -> int:
    """Worked minutes by the clock for a machine without a punch: from the
    shift start until now (the whole shift for a past day), less the lunch
    break once it is over."""
    if now_wall.date() == on_date:
        start = now_wall.replace(hour=start_hour, minute=0, second=0, microsecond=0)
        minutes = int((now_wall - start).total_seconds() // 60)
        minutes = max(0, min(minutes, day_minutes))
        ended_hour = now_wall.hour
    else:
        minutes = day_minutes
        ended_hour = 23
    if ended_hour >= break_from_hour:
        minutes = max(0, minutes - break_minutes)
    return minutes


# --- saved layouts (DB) -----------------------------------------------------
_LAYOUT_CACHE: dict[tuple, tuple[float, list[dict]]] = {}
_LAYOUT_CACHE_TTL_SECONDS = 60.0


def load_layout_rows(line_keys: Iterable[tuple[int, int]], on_date) -> list[dict]:
    """Saved layouts of these (floor, line) keys as of ``on_date`` — cached
    for a minute because the dashboard polls every few seconds."""
    keys = tuple(sorted({(int(f), int(ln)) for f, ln in line_keys}))
    if not keys:
        return []
    cache_key = (keys, str(on_date))
    hit = _LAYOUT_CACHE.get(cache_key)
    if hit and (time.time() - hit[0]) < _LAYOUT_CACHE_TTL_SECONDS:
        return hit[1]
    try:
        from line_planner.layout_store import layouts_for_lines

        rows = layouts_for_lines(keys, on_date)
    except Exception:
        rows = []
    if len(_LAYOUT_CACHE) > 40:
        _LAYOUT_CACHE.clear()
    _LAYOUT_CACHE[cache_key] = (time.time(), rows)
    return rows
