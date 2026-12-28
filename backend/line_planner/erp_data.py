"""Live ERP data for the Sewing Line Layout Planner.

Reads the real operation breakdown from ``mbm_ie`` (joined with ``cuttingedgedb``
masters) and the active machine list from ``mbm_automation.line_layout``. All
three schemas live on the same MySQL server, so every query runs on the
``mbm_automation`` connection with fully-qualified ``schema.table`` names.

Read-only: nothing here creates or needs a local table, so the planner works
against the live database without a migration.
"""

from collections import defaultdict

from django.db import connections

from line_planner import machine_types

_CONN = "mbm_automation"


def _rows(sql, params=None):
    with connections[_CONN].cursor() as cur:
        cur.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


# ---------------------------------------------------------------- OB masters

_STYLE_SQL = """
SELECT obm.id              AS obm_id,
       obm.style_id,
       obm.line_id,
       obm.hr_unit_id,
       obm.efficiency,
       obm.planed_working_hour,
       obm.no_of_operator,
       obm.no_of_helper,
       obm.total_manpower,
       obm.machine_smv,
       obm.manual_smv,
       obm.total_smv,
       obm.planed_target,
       obm.pitch_time,
       obm.order_qty,
       s.stl_no,
       se.se_name,
       b.b_name           AS buyer_name,
       l.hr_line_name,
       l.hr_line_floor_id AS floor_id,
       f.hr_floor_name,
       u.hr_unit_short_name AS unit_name
FROM mbm_ie.operation_breakdown_master AS obm
JOIN cuttingedgedb.mr_style  AS s  ON obm.style_id   = s.stl_id
LEFT JOIN cuttingedgedb.mr_season AS se ON s.mr_season_Se_id = se.se_id
JOIN cuttingedgedb.mr_buyer  AS b  ON obm.buyer_id   = b.b_id
JOIN cuttingedgedb.hr_line   AS l  ON obm.line_id    = l.hr_line_id
JOIN cuttingedgedb.hr_floor  AS f  ON l.hr_line_floor_id = f.hr_floor_id
JOIN cuttingedgedb.hr_unit   AS u  ON obm.hr_unit_id = u.hr_unit_id
{where}
ORDER BY obm.id DESC
"""


def _unit_cond(column: str) -> str:
    """Unit-wise separation: ``<column> = <active unit>`` (or ``1=1`` when no
    unit is active). The unit id is an integer, so it is inlined."""
    from core.units import current_unit_id

    unit = current_unit_id()
    return "1=1" if unit is None else f"{column} = {int(unit)}"


def list_styles() -> list[dict]:
    """Every OB master (one per style+line) of the active unit."""
    return _rows(_STYLE_SQL.format(where=f"WHERE {_unit_cond('obm.hr_unit_id')}"))


def get_style(obm_id: int) -> dict | None:
    rows = _rows(
        _STYLE_SQL.format(where=f"WHERE obm.id = %s AND {_unit_cond('obm.hr_unit_id')}"),
        [obm_id],
    )
    return rows[0] if rows else None


# ---------------------------------------------------------------- OB children

_OB_SQL = """
SELECT obc.id,
       obc.part_id,
       obc.operation_id,
       obc.mc_id,
       obc.smv,
       obc.tgt_per_hr,
       obc.op,
       obc.hp,
       obc.layout_id,
       obc.remarks,
       opl.name AS part_name,
       ol.operation_name,
       ml.machine_short_name AS machine_name,
       pf.name AS pf_name,
       fo.name AS folder_name,
       g.name  AS guide_name
FROM mbm_ie.operation_breakdown_child AS obc
JOIN mbm_ie.operation_part_list  AS opl ON obc.part_id      = opl.id
JOIN mbm_ie.operation_libraries  AS ol  ON obc.operation_id = ol.id
JOIN mbm_ie.machine_library      AS ml  ON obc.mc_id        = ml.id
LEFT JOIN mbm_ie.pressure_foots  AS pf  ON pf.id = obc.pf_id
LEFT JOIN mbm_ie.folders         AS fo  ON fo.id = obc.folder_id
LEFT JOIN mbm_ie.guides          AS g   ON g.id  = obc.guide_id
WHERE obc.obm_id = %s
ORDER BY obc.id ASC
"""


def ob_rows(obm_id: int) -> list[dict]:
    """OB operations in bulletin order: parts as they first appear, then by id
    (an operation added to an earlier part later still sits with its part)."""
    rows = _rows(_OB_SQL, [obm_id])
    part_order: dict = {}
    for r in rows:
        part_order.setdefault(r["part_id"], len(part_order))
    rows.sort(key=lambda r: (part_order[r["part_id"]], r["id"]))
    return rows


def ob_operations(obm_id: int) -> list[dict]:
    """OB children mapped to the balancer's operation dicts (seq-ordered)."""
    out = []
    for i, r in enumerate(ob_rows(obm_id), start=1):
        attachment = r.get("folder_name") or r.get("guide_name") or r.get("pf_name") or ""
        out.append(
            {
                "id": r["id"],
                "operation_id": r.get("operation_id"),
                "seq": i,
                "operation_name": (r.get("operation_name") or "").strip(),
                "part_name": (r.get("part_name") or "").strip(),
                "machine_type": (r.get("machine_name") or "").strip(),
                "smv": float(r.get("smv") or 0),
                "section": (r.get("part_name") or "").strip(),
                "attachment": attachment,
                # the position the bulletin gives this row on the line (or None)
                "layout_id": int(r["layout_id"]) if r.get("layout_id") else None,
            }
        )
    return out


# ---------------------------------------------------------------- machines

def _machine_rows(where="", params=None) -> list[dict]:
    where = (where + " AND " if where else "WHERE ") + _unit_cond("unit_id")
    sql = (
        "SELECT id, machin_no, machin_name, floor, line_no, unit_id "
        "FROM line_layout " + where + " ORDER BY line_no, machin_no"
    )
    rows = _rows(sql, params)
    _learn_library_names()
    listed = _machine_list_types([r["machin_no"] for r in rows])
    for r in rows:
        # the Machine List is where a machine's type is kept up to date; the
        # station row's own name is the fallback
        r["machin_name"] = listed.get(int(r["machin_no"])) or r["machin_name"]
    return rows


_library_names_learnt = False


def _learn_library_names() -> None:
    """Once per process: the ERP machine library's full names mean the same
    machine as their short names (the bulletin uses the short ones)."""
    global _library_names_learnt
    if _library_names_learnt:
        return
    try:
        rows = _rows("SELECT machine_full_name, machine_short_name FROM mbm_ie.machine_library")
        machine_types.register_aliases((r["machine_full_name"], r["machine_short_name"]) for r in rows)
        _library_names_learnt = True
    except Exception:
        pass


def _machine_list_types(machin_nos) -> dict[int, str]:
    """Machine type by machine number from the Machine List (machin_library),
    for the machines that are entered there with a name."""
    nos = [int(n) for n in machin_nos if n is not None]
    if not nos:
        return {}
    try:
        from floors.models import MachinLibrary

        return {
            int(no): name.strip()
            for no, name in MachinLibrary.objects.filter(machin_no__in=nos)
            .exclude(is_active=MachinLibrary.STATUS_INACTIVE)
            .values_list("machin_no", "machin_name")
            if (name or "").strip()
        }
    except Exception:
        return {}


def _norm(row) -> dict:
    return {
        "id": row["id"],
        "machine_no": str(row["machin_no"]),
        "machine_type": (row["machin_name"] or "").strip(),
        "line_no": row["line_no"],
        "floor": row["floor"],
        "status": "Idle",  # line_layout carries no status; treat as available
    }


def line_machines(line_no: int, floor=None) -> list[dict]:
    """Active machines on one line, from mbm_automation.line_layout."""
    where = "WHERE line_no = %s"
    params = [line_no]
    if floor is not None:
        where += " AND floor = %s"
        params.append(floor)
    return [_norm(r) for r in _machine_rows(where, params)]


def all_machines() -> list[dict]:
    return [_norm(r) for r in _machine_rows()]


def available_lines() -> list[dict]:
    rows = _rows(
        "SELECT line_no, floor, COUNT(*) AS machines FROM line_layout "
        f"WHERE {_unit_cond('unit_id')} "
        "GROUP BY line_no, floor ORDER BY line_no"
    )
    return rows


# ---------------------------------------------------------------- operator slots

def operator_slots(stations: list[dict]) -> list[dict]:
    """Expand balanced stations into one slot per operator (= manpower).

    A station with ``operator_count`` N becomes N operator cards that share the
    same operation(s) and machine type, so the floor view shows exactly as many
    positions as the manpower entered and each one can be assigned its own
    machine.
    """
    slots: list[dict] = []
    n = 0
    for st in stations:
        count = max(1, int(st.get("operator_count") or 1))
        for k in range(count):
            n += 1
            slots.append(
                {
                    "slot_no": n,
                    "station_no": st.get("station_no"),
                    "sub_index": k + 1,            # k-th operator of this station
                    "operator_count": count,       # operators sharing the station
                    "machine_type": st.get("machine_type"),
                    "operations": st.get("operations"),
                    "smv_load": st.get("smv_load"),
                    "smv_total": st.get("smv_total"),
                    "row": st.get("row"),
                    "side": st.get("side"),
                    "is_bottleneck": st.get("is_bottleneck"),
                }
            )
    return slots


# ---------------------------------------------------------------- assignment

def assign_machines(line_no: int, stations: list[dict], floor=None) -> dict:
    """Give each position a machine of its type from this line.

    Types are compared by meaning, not by spelling (``S/N`` = ``SNAL`` = "Single
    Needle Lock Stitch" — see ``machine_types``). When the line is short of a
    type, one is borrowed from another line (a transfer suggestion). Positions
    still unmatched are flagged ``machine_missing``; helper and iron positions
    need no machine. Returns the positions, the transfers and a summary.
    """
    mine = line_machines(line_no, floor)
    others = [m for m in all_machines() if str(m["line_no"]) != str(line_no)]
    return machine_types.assign(stations, mine, others)


def available_machines(line_no: int, machine_type: str, exclude=None, floor=None) -> list[dict]:
    """Machines for the per-position change dropdown: this line's machines of
    the position's type first, then its other machines, then machines of that
    type on other lines."""
    exclude = {str(x) for x in (exclude or [])}
    out = []
    for m in line_machines(line_no, floor):
        if m["machine_no"] in exclude:
            continue
        out.append({**m, "same_line": True,
                    "type_match": machine_types.match_level(machine_type, m["machine_type"]) > 0})
    out.sort(key=lambda m: not m["type_match"])      # stable: matching machines first
    for m in all_machines():
        if str(m["line_no"]) == str(line_no) or m["machine_no"] in exclude:
            continue
        if machine_types.match_level(machine_type, m["machine_type"]) > 0:
            out.append({**m, "same_line": False, "type_match": True})
    return out


def resolve_machine(code, line_no: int, machine_type: str = "") -> tuple[dict | None, str]:
    """The machine a scanned / typed code names, for the per-station IoT
    assignment. Returns ``(machine, "")`` or ``(None, reason)`` with reason
    ``unreadable`` (not a machine code) or ``not_found`` (no such machine among
    the active unit's IoT machines in ``line_layout``)."""
    from line_planner import machine_scan

    parsed = machine_scan.parse_code(code)
    if not parsed:
        return None, "unreadable"
    kind, value = parsed
    machine_no = value
    if kind == "library_id":
        # the Machine List QR carries the list row; the row names the machine
        try:
            from floors.models import MachinLibrary

            machine_no = (
                MachinLibrary.objects.filter(id=value).values_list("machin_no", flat=True).first()
            )
        except Exception:
            machine_no = None
        if machine_no is None:
            return None, "not_found"
    hit = next((m for m in all_machines() if m["machine_no"] == str(machine_no)), None)
    if not hit:
        return None, "not_found"
    return (
        machine_scan.describe(hit, line_no=line_no, wanted_type=machine_type,
                              match_level=machine_types.match_level),
        "",
    )


def machine_availability(line_no: int, types: list[str], floor=None) -> dict:
    """How many of the line's machines can serve each wanted type."""
    return machine_types.availability(types, line_machines(line_no, floor))
