"""Operation Bulletin — the ERP's "Operation Breakdown" edit screen, in the planner.

Reads and writes the same tables the ERP page
(``industrial_engineering/operation-breakdown``) uses:

* ``mbm_ie.operation_breakdown_master`` — one row per style + line
* ``mbm_ie.operation_breakdown_child``  — one row per operation
* ``mbm_ie.operation_configuration``    — the unit's operation library per part
  (source of the "Add Operations" picker)

Unlike the rest of ``erp_data`` this module WRITES to the ERP schema, so every
write is scoped to one OB master of the active unit and runs in a transaction.

Two deliberate differences from the ERP page:

* an operation removed here is deleted on Update (the ERP only updates / adds
  rows, so a removed row comes back when the OB is opened again);
* a row that an ERP line-layout plan already uses cannot be removed.

One column is this app's own: ``operation_breakdown_child.employee_id`` — the
operator of the operation (HR ``associate_id``), picked in the form's
"Employee ID" column. The ERP table does not have it until
``manage.py add_bulletin_employee_column`` has run; until then the bulletin
works as before, without the column.
"""

from django.db import connections, transaction

from line_planner.erp_data import _CONN, _rows, _unit_cond

# machine_library ids that are manual work (HELPER, IRON): their SMV is the
# "Manual SMV" and their head-count is HP, exactly as the ERP page treats them.
MANUAL_MC_IDS = (59, 60)


class BulletinError(Exception):
    """A save the user can fix (shown as the response's ``detail``)."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- reads

_MASTER_SQL = """
SELECT obm.id, obm.hr_unit_id, obm.buyer_id, obm.style_id, obm.line_id,
       obm.order_qty, obm.efficiency, obm.planed_working_hour,
       obm.target_hndrd_eff_ten_hrs, obm.target_given_eff_ten_hrs,
       obm.target_given_eff_one_hrs, obm.no_of_operator, obm.no_of_helper,
       obm.total_manpower, obm.machine_smv, obm.manual_smv, obm.total_smv,
       obm.planed_target, obm.pitch_time, obm.total_aml, obm.total_op,
       obm.total_hp, obm.updated_at,
       u.hr_unit_short_name AS unit_name,
       b.b_name             AS buyer_name,
       s.stl_no,
       se.se_name,
       l.hr_line_name,
       f.hr_floor_name
FROM mbm_ie.operation_breakdown_master AS obm
JOIN cuttingedgedb.hr_unit   AS u  ON obm.hr_unit_id = u.hr_unit_id
JOIN cuttingedgedb.mr_style  AS s  ON obm.style_id   = s.stl_id
LEFT JOIN cuttingedgedb.mr_season AS se ON s.mr_season_Se_id = se.se_id
JOIN cuttingedgedb.mr_buyer  AS b  ON obm.buyer_id   = b.b_id
JOIN cuttingedgedb.hr_line   AS l  ON obm.line_id    = l.hr_line_id
JOIN cuttingedgedb.hr_floor  AS f  ON l.hr_line_floor_id = f.hr_floor_id
WHERE obm.id = %s AND {unit}
"""

_CHILD_SQL = """
SELECT obc.id, obc.part_id, obc.operation_id, obc.mc_id, obc.smv,
       obc.tgt_per_hr, obc.tml, obc.aml, obc.op, obc.hp, obc.layout_id,
       {employee} AS employee_id,
       obc.pf_id, obc.folder_id, obc.guide_id, obc.oc_id, obc.remarks,
       opl.name AS part_name,
       ol.operation_name,
       ml.machine_short_name AS machine_name,
       pf.name AS pf_name, fo.name AS folder_name, g.name AS guide_name
FROM mbm_ie.operation_breakdown_child AS obc
JOIN mbm_ie.operation_part_list  AS opl ON obc.part_id      = opl.id
JOIN mbm_ie.operation_libraries  AS ol  ON obc.operation_id = ol.id
LEFT JOIN mbm_ie.machine_library AS ml  ON obc.mc_id        = ml.id
LEFT JOIN mbm_ie.pressure_foots  AS pf  ON pf.id = obc.pf_id
LEFT JOIN mbm_ie.folders         AS fo  ON fo.id = obc.folder_id
LEFT JOIN mbm_ie.guides          AS g   ON g.id  = obc.guide_id
WHERE obc.obm_id = %s
ORDER BY obc.id ASC
"""


# ---------------------------------------------------------------- employee column

_CHILD_TABLE = "operation_breakdown_child"
_EMPLOYEE_COLUMN = "employee_id"
_has_employee_column = False            # only a "yes" is remembered


def has_employee_column() -> bool:
    """Whether the ERP child table has this app's ``employee_id`` column."""
    global _has_employee_column
    if not _has_employee_column:
        _has_employee_column = bool(_rows(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = 'mbm_ie' "
            "AND table_name = %s AND column_name = %s",
            [_CHILD_TABLE, _EMPLOYEE_COLUMN],
        ))
    return _has_employee_column


def ensure_employee_column() -> bool:
    """Add ``employee_id`` after ``layout_id`` (True when it was added now).
    Same type as the other mbm_ie tables that hold an HR associate id."""
    if has_employee_column():
        return False
    with connections[_CONN].cursor() as cur:
        cur.execute(
            f"ALTER TABLE mbm_ie.{_CHILD_TABLE} ADD COLUMN {_EMPLOYEE_COLUMN} "
            "VARCHAR(19) NULL DEFAULT NULL "
            "COMMENT 'operator of the operation (hr_as_basic_info.associate_id)' "
            "AFTER layout_id"
        )
    return True


_EMPLOYEE_SQL = """
SELECT e.associate_id AS employee_id, e.as_name AS employee_name,
       d.hr_designation_name AS designation, l.hr_line_name AS line_name
FROM cuttingedgedb.hr_as_basic_info AS e
LEFT JOIN cuttingedgedb.hr_designation AS d ON d.hr_designation_id = e.as_designation_id
LEFT JOIN cuttingedgedb.hr_line AS l ON l.hr_line_id = e.as_line_id
"""


def employee_search(unit_id: int, text: str, line_id=None) -> list[dict]:
    """The unit's active employees whose id or name contains ``text`` — the
    bulletin line's own people first."""
    where = ["e.as_unit_id = %s", "e.as_status = 1", "e.deleted_at IS NULL",
             "e.associate_id IS NOT NULL", "e.associate_id <> ''"]
    params: list = [unit_id]
    if text:
        where.append("(e.associate_id LIKE %s OR e.as_name LIKE %s OR e.temp_id LIKE %s)")
        params += [f"%{text}%"] * 3
    return _rows(
        _EMPLOYEE_SQL + "WHERE " + " AND ".join(where)
        + " ORDER BY (e.as_line_id = %s) DESC, e.as_name, e.associate_id LIMIT 30",
        params + [str(line_id or "")],
    )


def line_people(unit_id: int, line_id) -> list[dict]:
    """The line's own active employees, each with what the skill matrix says
    of them: ``{employee_id, employee_name, average, skills: [{operation_id,
    operation_name, machine_type, efficiency, earn_point}]}``. A person graded
    more than once counts by their newest sheet; one the matrix does not grade
    has no skills."""
    if not line_id:
        return []
    hr = _rows(
        "SELECT associate_id, temp_id, as_name FROM cuttingedgedb.hr_as_basic_info "
        "WHERE as_unit_id = %s AND as_status = 1 AND deleted_at IS NULL "
        "AND associate_id IS NOT NULL AND associate_id <> '' AND as_line_id = %s",
        [unit_id, str(line_id)],
    )
    people = {
        str(p["associate_id"]).strip(): {
            "employee_id": str(p["associate_id"]).strip(),
            "employee_name": p.get("as_name") or "", "average": 0.0, "skills": [],
        }
        for p in hr
    }
    if not people:
        return []
    by_temp = {str(p["temp_id"]).strip(): str(p["associate_id"]).strip()
               for p in hr if str(p.get("temp_id") or "").strip()}

    who = ["employee_id IN (" + ",".join(["%s"] * len(people)) + ")"]
    params: list = list(people)
    if by_temp:
        who.append("temp_id IN (" + ",".join(["%s"] * len(by_temp)) + ")")
        params += list(by_temp)
    sheets = _rows(
        "SELECT id, employee_id, temp_id, average_efficiency FROM mbm_ie.skill_matrix_master "
        "WHERE " + " OR ".join(who),
        params,
    )
    newest: dict[str, dict] = {}
    for m in sheets:
        emp = str(m.get("employee_id") or "").strip()
        emp = emp if emp in people else by_temp.get(str(m.get("temp_id") or "").strip())
        if emp and (emp not in newest or int(m["id"]) > int(newest[emp]["id"])):
            newest[emp] = m
    if not newest:
        return list(people.values())

    owner = {int(m["id"]): emp for emp, m in newest.items()}
    for emp, m in newest.items():
        people[emp]["average"] = _num(m.get("average_efficiency"), 0)
    marks = ",".join(["%s"] * len(owner))
    for d in _rows(
        "SELECT d.master_id, d.operation_id, ol.operation_name, "
        "       ml.machine_short_name AS machine_type, d.efficiency_level, d.earn_point "
        "FROM mbm_ie.skill_matrix_details AS d "
        "LEFT JOIN mbm_ie.operation_libraries AS ol ON ol.id = d.operation_id "
        "LEFT JOIN mbm_ie.machine_library     AS ml ON ml.id = d.machine_id "
        f"WHERE d.master_id IN ({marks})",
        sorted(owner),
    ):
        if not d.get("operation_id"):
            continue
        people[owner[int(d["master_id"])]]["skills"].append({
            "operation_id": int(d["operation_id"]),
            "operation_name": (d.get("operation_name") or "").strip(),
            "machine_type": (d.get("machine_type") or "").strip().upper(),
            "efficiency": _num(d.get("efficiency_level"), 0),
            "earn_point": _num(d.get("earn_point"), 0),
        })
    return list(people.values())


def _employee_names(ids) -> dict:
    """associate_id → name (looked up apart from the child rows: the two
    schemas' collations differ, so they are not joined)."""
    ids = sorted({str(i) for i in ids if i})
    if not ids:
        return {}
    marks = ",".join(["%s"] * len(ids))
    return {
        r["associate_id"]: r["as_name"]
        for r in _rows(
            "SELECT associate_id, as_name FROM cuttingedgedb.hr_as_basic_info "
            f"WHERE associate_id IN ({marks})",
            ids,
        )
    }


def row_employees(obm_id: int) -> dict:
    """Bulletin row id → the employee id written on that row (rows without
    one are left out)."""
    if not has_employee_column():
        return {}
    return {
        int(r["id"]): str(r["employee_id"]).strip()
        for r in _rows(
            "SELECT id, employee_id FROM mbm_ie.operation_breakdown_child "
            "WHERE obm_id = %s AND employee_id IS NOT NULL AND employee_id <> ''",
            [obm_id],
        )
    }


def master(obm_id: int) -> dict | None:
    """The OB master of the active unit (None when it is another unit's)."""
    rows = _rows(_MASTER_SQL.format(unit=_unit_cond("obm.hr_unit_id")), [obm_id])
    if not rows:
        return None
    m = rows[0]
    m["style_name"] = " ".join(x for x in (m.get("stl_no"), m.get("se_name")) if x)
    m["line_name"] = f"{m.get('hr_line_name')} ({m.get('hr_floor_name')})"
    return m


def parts(obm_id: int) -> list[dict]:
    """Operations grouped by part, in the ERP's order: parts as they first
    appear, operations by id, one running serial over the whole bulletin."""
    grouped: dict = {}
    rows = _rows(
        _CHILD_SQL.format(employee="obc.employee_id" if has_employee_column() else "NULL"),
        [obm_id],
    )
    names = _employee_names(r["employee_id"] for r in rows)
    for r in rows:
        r["employee_name"] = names.get(r["employee_id"]) or ""
        g = grouped.setdefault(
            r["part_id"],
            {"part_id": r["part_id"], "part_name": r["part_name"], "operations": []},
        )
        g["operations"].append(r)
    sl = 0
    for g in grouped.values():
        for op in g["operations"]:
            sl += 1
            op["sl"] = sl
    return list(grouped.values())


def detail(obm_id: int) -> dict | None:
    m = master(obm_id)
    if not m:
        return None
    return {"master": m, "parts": parts(obm_id)}


def _active_unit() -> int:
    from core.units import current_unit_id

    unit = current_unit_id()
    if unit is None:
        raise BulletinError("Select a unit first.")
    return int(unit)


def unit_lines(unit_id: int) -> list[dict]:
    """The unit's sewing lines, named as the ERP names them: "A09 (G-FLR)"."""
    return _rows(
        "SELECT l.hr_line_id AS line_id, "
        "       CONCAT(l.hr_line_name, ' (', f.hr_floor_name, ')') AS line_name "
        "FROM cuttingedgedb.hr_line AS l "
        "JOIN cuttingedgedb.hr_floor AS f ON l.hr_line_floor_id = f.hr_floor_id "
        "WHERE l.hr_line_unit_id = %s AND l.opr_id = 2 "
        "ORDER BY l.hr_line_floor_id, l.hr_line_id",
        [unit_id],
    )


def style_search(buyer_id: int, text: str) -> list[dict]:
    """A buyer's styles whose number contains ``text`` (new-bulletin form)."""
    return _rows(
        "SELECT s.stl_id, CONCAT_WS(' ', s.stl_no, ms.se_name) AS stl_no "
        "FROM cuttingedgedb.mr_style AS s "
        "LEFT JOIN cuttingedgedb.mr_season AS ms ON s.mr_season_se_id = ms.se_id "
        "WHERE s.mr_buyer_b_id = %s AND s.stl_no LIKE %s "
        "ORDER BY s.stl_id DESC LIMIT 50",
        [buyer_id, f"%{text}%"],
    )


def style_qty(style_id: int) -> int:
    """Total order quantity of a style (the ERP's default Order Qty)."""
    rows = _rows(
        "SELECT COALESCE(SUM(order_qty), 0) AS qty FROM cuttingedgedb.mr_order_entry "
        "WHERE mr_style_stl_id = %s",
        [style_id],
    )
    return int(rows[0]["qty"] or 0)


def shipment_info(style_id: int) -> dict:
    """First sewing date and first shipment (ex-factory) date of a style."""
    sewing = _rows(
        "SELECT MIN(prod_date) AS d FROM cuttingedgedb.daily_productions "
        "WHERE stl_id = %s AND mr_operation_type_id = 2",
        [style_id],
    )
    ship = _rows(
        "SELECT MIN(po.po_ex_fty) AS d FROM cuttingedgedb.mr_purchase_order AS po "
        "JOIN cuttingedgedb.mr_order_entry AS o ON po.mr_order_entry_order_id = o.order_id "
        "WHERE o.mr_style_stl_id = %s",
        [style_id],
    )
    return {
        "sewing_date": str(sewing[0]["d"]) if sewing and sewing[0]["d"] else "",
        "shipment_date": str(ship[0]["d"]) if ship and ship[0]["d"] else "",
    }


def attributes() -> dict:
    """Pick lists of the bulletin: parts, pressure foots, folders, guides, and
    for a new bulletin the active unit, its lines and the buyers."""
    unit_id = _active_unit()
    unit = _rows(
        "SELECT hr_unit_id AS id, hr_unit_short_name AS name "
        "FROM cuttingedgedb.hr_unit WHERE hr_unit_id = %s",
        [unit_id],
    )
    return {
        "unit": unit[0] if unit else {"id": unit_id, "name": str(unit_id)},
        "lines": unit_lines(unit_id),
        "buyers": _rows("SELECT b_id, b_name FROM cuttingedgedb.mr_buyer ORDER BY b_name"),
        "parts": _rows("SELECT id, name FROM mbm_ie.operation_part_list ORDER BY name"),
        "pressure_foots": _rows("SELECT id, name FROM mbm_ie.pressure_foots ORDER BY id"),
        "folders": _rows("SELECT id, name FROM mbm_ie.folders ORDER BY id"),
        "guides": _rows("SELECT id, name FROM mbm_ie.guides ORDER BY id"),
        "layout_ids": list(range(1, 101)),
        "manual_mc_ids": list(MANUAL_MC_IDS),
    }


def part_operations(unit_id: int, part_id: int) -> list[dict]:
    """The unit's configured operations of one part ("Add Operations" list)."""
    return _rows(
        """
        SELECT oc.id AS oc_id, oc.part AS part_id, opl.name AS part_name,
               ol.operation_name, oc.operation_id, oc.mc AS mc_id,
               ml.machine_short_name AS machine_name,
               oc.smv, oc.capacity AS tgt_per_hr,
               oc.pf_id, oc.folder_id, oc.guide_id,
               pf.name AS pf_name, fo.name AS folder_name, g.name AS guide_name
        FROM mbm_ie.operation_configuration AS oc
        JOIN mbm_ie.operation_part_list AS opl ON oc.part = opl.id
        JOIN mbm_ie.operation_libraries AS ol  ON oc.operation_id = ol.id
        LEFT JOIN mbm_ie.machine_library AS ml ON oc.mc = ml.id
        LEFT JOIN mbm_ie.pressure_foots AS pf  ON pf.id = oc.pf_id
        LEFT JOIN mbm_ie.folders AS fo         ON fo.id = oc.folder_id
        LEFT JOIN mbm_ie.guides  AS g          ON g.id  = oc.guide_id
        WHERE oc.deleted_at IS NULL AND oc.unit_id = %s AND oc.part = %s
        ORDER BY oc.id
        """,
        [unit_id, str(part_id)],
    )


# ---------------------------------------------------------------- save

def _num(value, default=None):
    """A float from user input ('' / None / junk → default)."""
    if value is None or value == "":
        return default
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    return n if n == n and abs(n) != float("inf") else default


def _int(value, default=None):
    n = _num(value)
    return default if n is None else int(n)


def _id(value):
    """A positive integer id, or None."""
    n = _int(value)
    return n if n and n > 0 else None


def _same_key(*values) -> tuple:
    """Values normalised for an "is anything different?" comparison."""
    out = []
    for v in values:
        if v is None or v == "":
            out.append(None)
        elif isinstance(v, str):
            out.append(v.strip())
        else:
            out.append(round(float(v), 6))
    return tuple(out)


_MASTER_NUMBERS = (
    # column, integer?, required (NOT NULL in the ERP table)
    ("order_qty", True, False),
    ("efficiency", False, True),
    ("planed_working_hour", False, True),
    ("target_hndrd_eff_ten_hrs", False, True),
    ("target_given_eff_ten_hrs", False, True),
    ("target_given_eff_one_hrs", False, True),
    ("no_of_operator", True, True),
    ("no_of_helper", True, False),
    ("total_manpower", True, True),
    ("machine_smv", False, False),
    ("manual_smv", False, False),
    ("total_smv", False, True),
    ("planed_target", True, False),
    ("pitch_time", False, True),
    ("total_aml", False, False),
    ("total_op", False, False),
    ("total_hp", False, False),
)


def _collect_ops(data: dict) -> list:
    ops = []
    for part in data.get("parts") or []:
        part_id = _id(part.get("part_id"))
        for op in part.get("operations") or []:
            ops.append((part_id, op))
    if not ops:
        raise BulletinError("Please add at least one operation.")
    return ops


def _master_values(fields: dict) -> dict:
    values = {}
    for column, is_int, required in _MASTER_NUMBERS:
        if column == "order_qty" and "order_qty" not in fields:
            raw = fields.get("style_qty")          # the ERP page's own field name
        else:
            raw = fields.get(column)
        n = _int(raw) if is_int else _num(raw)
        if n is None and required:
            n = 0
        if n is not None and n < 0:
            raise BulletinError(f"{column.replace('_', ' ')} cannot be negative.")
        values[column] = n
    if not values["total_manpower"]:
        raise BulletinError("Total manpower is required.")
    if not values["planed_working_hour"]:
        raise BulletinError("Planned working hour is required.")
    return values


def _child_row(op: dict) -> dict:
    """The editable figures of one operation row, cleaned."""
    row = {
        "tml": _num(op.get("tml"), 0),
        "aml": _num(op.get("aml")),
        "op": _num(op.get("op")),
        "hp": _num(op.get("hp")),
        "layout_id": _id(op.get("layout_id")),
        "employee_id": (str(op.get("employee_id") or "").strip() or None),
        "pf_id": _id(op.get("pf_id")),
        "folder_id": _id(op.get("folder_id")),
        "guide_id": _id(op.get("guide_id")),
        "remarks": (str(op.get("remarks") or "").strip()[:191] or None),
    }
    for key in ("tml", "aml", "op", "hp"):
        if row[key] is not None and row[key] < 0:
            raise BulletinError(f"{key.upper()} cannot be negative.")
    return row


def smv_change(op: dict, stored_smv):
    """The SMV a saved row is to take, as ``(smv, tgt_per_hr)`` — or None when
    it stays as stored. A row sent without an SMV (a screen from before SMV
    could be typed) keeps its own; a blank or negative one is refused. The
    hourly target follows the SMV: 60 minutes over the minutes of one piece."""
    if "smv" not in op:
        return None
    smv = _num(op.get("smv"))
    if smv is None:
        raise BulletinError("SMV is required for every operation.")
    if smv < 0:
        raise BulletinError("SMV cannot be negative.")
    if stored_smv is not None and round(float(stored_smv), 4) == round(smv, 4):
        return None
    return smv, (round(60 / smv) if smv > 0 else 0)


def _insert_child(cur, obm_id: int, part_id, op: dict, row: dict, part_ids: set) -> int:
    operation_id = _id(op.get("operation_id"))
    mc_id = _int(op.get("mc_id"))
    smv = _num(op.get("smv"))
    if part_id not in part_ids:
        raise BulletinError("Unknown part in a new operation.")
    if not operation_id or mc_id is None or smv is None or smv < 0:
        raise BulletinError("A new operation is missing its operation, machine or SMV.")
    cur.execute("SELECT 1 FROM mbm_ie.operation_libraries WHERE id = %s", [operation_id])
    if not cur.fetchone():
        raise BulletinError("A new operation is not in the operation library.")
    cur.execute(
        "INSERT INTO mbm_ie.operation_breakdown_child "
        "(obm_id, part_id, operation_id, mc_id, smv, tgt_per_hr, tml, aml, "
        " op, hp, remarks, pf_id, folder_id, guide_id, oc_id, layout_id, "
        " created_at, updated_at) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),NOW())",
        [obm_id, part_id, operation_id, mc_id, smv,
         _num(op.get("tgt_per_hr"), 0), row["tml"], row["aml"], row["op"],
         row["hp"], row["remarks"], row["pf_id"], row["folder_id"],
         row["guide_id"], _id(op.get("oc_id")), row["layout_id"]],
    )
    return int(cur.lastrowid)


def _check_employees(cur, ids: set) -> None:
    """Newly picked employee ids must be on the HR list."""
    if not ids:
        return
    if not has_employee_column():
        raise BulletinError(
            "Employee ID cannot be saved yet — the ERP table has no employee "
            "column. Ask the administrator to run add_bulletin_employee_column."
        )
    marks = ",".join(["%s"] * len(ids))
    cur.execute(
        f"SELECT associate_id FROM cuttingedgedb.hr_as_basic_info WHERE associate_id IN ({marks})",
        sorted(ids),
    )
    known = {r[0] for r in cur.fetchall()}
    unknown = sorted(ids - known)
    if unknown:
        raise BulletinError("Unknown employee ID: " + ", ".join(unknown[:5]))


def _set_employee(cur, obm_id: int, child_id: int, employee_id) -> None:
    cur.execute(
        "UPDATE mbm_ie.operation_breakdown_child SET employee_id=%s, updated_at=NOW() "
        "WHERE id=%s AND obm_id=%s",
        [employee_id, child_id, obm_id],
    )


def _part_ids(cur) -> set:
    cur.execute("SELECT id FROM mbm_ie.operation_part_list")
    return {int(r[0]) for r in cur.fetchall()}


def save(obm_id: int, data: dict) -> dict:
    """Update one bulletin: master figures, changed / new operations, and the
    operations the user removed. Returns the bulletin as stored."""
    m = master(obm_id)
    if not m:
        raise BulletinError("Operation bulletin not found.", status=404)

    ops = _collect_ops(data)
    values = _master_values(data.get("master") or {})
    removed = sorted({i for i in (_id(x) for x in data.get("removed_ids") or []) if i})

    with transaction.atomic(using=_CONN):
        with connections[_CONN].cursor() as cur:
            cur.execute(
                "SELECT id, tml, aml, op, hp, layout_id, pf_id, folder_id, guide_id, "
                "remarks FROM mbm_ie.operation_breakdown_child "
                "WHERE obm_id = %s FOR UPDATE",
                [obm_id],
            )
            stored = {int(r[0]): _same_key(*r[1:]) for r in cur.fetchall()}
            own_ids = set(stored)
            cur.execute(
                "SELECT id, smv FROM mbm_ie.operation_breakdown_child WHERE obm_id = %s",
                [obm_id],
            )
            stored_smv = {int(r[0]): r[1] for r in cur.fetchall()}
            employees = {}
            if has_employee_column():
                cur.execute(
                    "SELECT id, employee_id FROM mbm_ie.operation_breakdown_child "
                    "WHERE obm_id = %s",
                    [obm_id],
                )
                employees = {int(r[0]): (r[1] or None) for r in cur.fetchall()}

            sent_ids = [_id(op.get("id")) for _, op in ops if _id(op.get("id"))]
            foreign = [i for i in sent_ids if i not in own_ids]
            if foreign:
                raise BulletinError(
                    "This bulletin changed in the ERP since it was opened. "
                    "Reload it and try again.",
                    status=409,
                )
            removed = [i for i in removed if i in own_ids and i not in sent_ids]

            if removed:
                marks = ",".join(["%s"] * len(removed))
                cur.execute(
                    "SELECT DISTINCT ol.operation_name "
                    "FROM mbm_ie.line_layout_machine_operations AS llmo "
                    "JOIN mbm_ie.operation_breakdown_child AS obc ON obc.id = llmo.obc_id "
                    "JOIN mbm_ie.operation_libraries AS ol ON ol.id = obc.operation_id "
                    f"WHERE llmo.obc_id IN ({marks})",
                    removed,
                )
                used = [r[0] for r in cur.fetchall()]
                if used:
                    raise BulletinError(
                        "Cannot remove " + ", ".join(used[:5])
                        + (" …" if len(used) > 5 else "")
                        + " — an ERP line layout plan uses it.",
                        status=409,
                    )

            part_ids = _part_ids(cur)
            cleaned = [(part_id, op, _child_row(op)) for part_id, op in ops]
            _check_employees(cur, {
                row["employee_id"] for _, op, row in cleaned
                if row["employee_id"] and row["employee_id"] != employees.get(_id(op.get("id")))
            })
            for part_id, op, row in cleaned:
                child_id = _id(op.get("id"))
                if not child_id:
                    child_id = _insert_child(cur, obm_id, part_id, op, row, part_ids)
                    if row["employee_id"]:
                        _set_employee(cur, obm_id, child_id, row["employee_id"])
                    continue
                if employees and row["employee_id"] != employees.get(child_id):
                    _set_employee(cur, obm_id, child_id, row["employee_id"])
                changed = smv_change(op, stored_smv.get(child_id))
                if changed:
                    cur.execute(
                        "UPDATE mbm_ie.operation_breakdown_child SET "
                        "smv=%s, tgt_per_hr=%s, updated_at=NOW() WHERE id=%s AND obm_id=%s",
                        [changed[0], changed[1], child_id, obm_id],
                    )
                # an untouched row keeps its updated_at
                if stored[child_id] == _same_key(
                    row["tml"], row["aml"], row["op"], row["hp"], row["layout_id"],
                    row["pf_id"], row["folder_id"], row["guide_id"], row["remarks"],
                ):
                    continue
                cur.execute(
                    "UPDATE mbm_ie.operation_breakdown_child SET "
                    "tml=%s, aml=%s, op=%s, hp=%s, layout_id=%s, pf_id=%s, "
                    "folder_id=%s, guide_id=%s, remarks=%s, updated_at=NOW() "
                    "WHERE id=%s AND obm_id=%s",
                    [row["tml"], row["aml"], row["op"], row["hp"],
                     row["layout_id"], row["pf_id"], row["folder_id"],
                     row["guide_id"], row["remarks"], child_id, obm_id],
                )

            if removed:
                marks = ",".join(["%s"] * len(removed))
                cur.execute(
                    "DELETE FROM mbm_ie.operation_breakdown_child "
                    f"WHERE obm_id = %s AND id IN ({marks})",
                    [obm_id, *removed],
                )

            columns = [c for c, _, _ in _MASTER_NUMBERS]
            if _same_key(*(values[c] for c in columns)) != _same_key(*(m.get(c) for c in columns)):
                cur.execute(
                    "UPDATE mbm_ie.operation_breakdown_master SET "
                    + ", ".join(f"{c}=%s" for c in columns)
                    + ", updated_at=NOW() WHERE id=%s",
                    [values[c] for c in columns] + [obm_id],
                )

    return detail(obm_id)


def create(data: dict) -> dict:
    """A new bulletin for a style + line of the active unit (the ERP's "Add
    New"): one master row and its operations. Returns it as stored."""
    unit_id = _active_unit()
    fields = data.get("master") or {}
    buyer_id = _id(fields.get("buyer_id"))
    style_id = _id(fields.get("style_id"))
    line_id = _id(fields.get("line_id"))
    if not buyer_id or not style_id or not line_id:
        raise BulletinError("Buyer, style and line are required.")
    if not _rows(
        "SELECT 1 FROM cuttingedgedb.mr_style WHERE stl_id = %s AND mr_buyer_b_id = %s",
        [style_id, buyer_id],
    ):
        raise BulletinError("This style does not belong to the buyer.")
    if not _rows(
        "SELECT 1 FROM cuttingedgedb.hr_line WHERE hr_line_id = %s AND hr_line_unit_id = %s",
        [line_id, unit_id],
    ):
        raise BulletinError("This line does not belong to the unit.")
    if _rows(
        "SELECT 1 FROM mbm_ie.operation_breakdown_master "
        "WHERE hr_unit_id = %s AND style_id = %s AND line_id = %s",
        [unit_id, style_id, line_id],
    ):
        raise BulletinError(
            "A bulletin for this style and line already exists — edit that one.", status=409
        )

    ops = _collect_ops(data)
    values = _master_values(fields)
    columns = [c for c, _, _ in _MASTER_NUMBERS]

    with transaction.atomic(using=_CONN):
        with connections[_CONN].cursor() as cur:
            cur.execute(
                "INSERT INTO mbm_ie.operation_breakdown_master "
                "(hr_unit_id, buyer_id, style_id, line_id, " + ", ".join(columns)
                + ", created_at, updated_at) VALUES (%s,%s,%s,%s,"
                + ",".join(["%s"] * len(columns)) + ",NOW(),NOW())",
                [unit_id, buyer_id, style_id, line_id] + [values[c] for c in columns],
            )
            obm_id = int(cur.lastrowid)
            part_ids = _part_ids(cur)
            cleaned = [(part_id, op, _child_row(op)) for part_id, op in ops]
            _check_employees(cur, {row["employee_id"] for _, _, row in cleaned if row["employee_id"]})
            for part_id, op, row in cleaned:
                child_id = _insert_child(cur, obm_id, part_id, op, row, part_ids)
                if row["employee_id"]:
                    _set_employee(cur, obm_id, child_id, row["employee_id"])

    return detail(obm_id)
