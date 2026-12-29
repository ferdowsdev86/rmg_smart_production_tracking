"""Who made a defect — the operator the QC inspector tapped on Quality Check.

Quality Check lists the people who scanned a part at the stations. Tapping
one of them before saving puts the defects found on that part against that
person: every defect-type row of the save (``hour_quality_diffect``) keeps
the operator's card, machine, station and process. Rows saved without a tap
keep these columns NULL, and the reports fall back to the save's own guess
(``day_qc_diffect``: the part's first machine and whoever is logged in there).

The columns are added with the ``add_qc_defect_operator_columns`` management
command (raw DDL — this venv's MySQL driver blocks migrations). Until then
everything works as before and a tap is reported back as not saved.
"""

from __future__ import annotations

from django.db import connections

_CONN = "default"
TABLE = "hour_quality_diffect"

# name → DDL, in the order they are added (after the table's last column)
COLUMNS = (
    ("operator_id", "VARCHAR(50) NULL DEFAULT NULL COMMENT 'card no. of the operator QC put the defect against'"),
    ("machin_id", "INT NULL DEFAULT NULL COMMENT 'machine that operator scanned the part on'"),
    ("machin_code", "VARCHAR(50) NULL DEFAULT NULL"),
    ("station_no", "INT NULL DEFAULT NULL COMMENT 'station of the machine in the line layout'"),
    ("process_name", "VARCHAR(255) NULL DEFAULT NULL COMMENT 'process of that station in the line layout'"),
)

_ready = False  # only a "yes" is remembered


def _missing() -> list[str]:
    with connections[_CONN].cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = %s",
            [TABLE],
        )
        have = {str(r[0]).lower() for r in cur.fetchall()}
    return [name for name, _ in COLUMNS if name not in have]


def ready() -> bool:
    """Whether the defect rows can hold the operator (columns are there)."""
    global _ready
    if not _ready:
        try:
            _ready = not _missing()
        except Exception:
            return False
    return _ready


def ensure_columns() -> list[str]:
    """Add the missing columns; returns the names added now."""
    ddl = dict(COLUMNS)
    added = _missing()
    if added:
        with connections[_CONN].cursor() as cur:
            cur.execute(
                f"ALTER TABLE {TABLE} "
                + ", ".join(f"ADD COLUMN {name} {ddl[name]}" for name in added)
            )
    return added


# ------------------------------------------------------------------ pure


def _either(h: str, d: str, col: str) -> str:
    """A text column taken from the defect row when QC tapped someone, else
    from the save. The two tables need not share a collation (the save's is
    utf8mb4_unicode_ci, the defect rows' the server default), and an IF()
    over two collations has none — MAX() / comparisons on it then fail with
    "Illegal mix of collations". CONVERT gives both sides the same one."""
    return (
        f"IF({h}.operator_id IS NULL, "
        f"CONVERT({d}.{col} USING utf8mb4), CONVERT({h}.{col} USING utf8mb4))"
    )


def exprs(is_ready: bool, h: str = "h", d: str = "d") -> dict[str, str]:
    """SQL for "who made this defect" of a defect row ``h`` joined to its save
    ``d``: the tapped operator when there is one, else the save's guess.
    ``marked`` is 1 when QC tapped the person."""
    if not is_ready:
        return {
            "operator_id": f"{d}.operator_id",
            "machin_id": f"{d}.machin_id",
            "machin_code": f"{d}.machin_code",
            "station_no": "NULL",
            "process_name": "NULL",
            "marked": "0",
        }
    return {
        "operator_id": _either(h, d, "operator_id"),
        "machin_id": f"IF({h}.operator_id IS NULL, {d}.machin_id, {h}.machin_id)",
        "machin_code": _either(h, d, "machin_code"),
        "station_no": f"{h}.station_no",
        "process_name": f"{h}.process_name",
        "marked": f"({h}.operator_id IS NOT NULL)",
    }


def wanted(defects) -> dict[str, tuple[int, str]]:
    """Part barcode → (machine, operator card) the save asks for. One person
    per part: the first usable one of the part's defect entries."""
    out: dict[str, tuple[int, str]] = {}
    for d in defects or []:
        if not isinstance(d, dict):
            continue
        barcode = str(d.get("barcode") or "").strip()
        uid = str(d.get("operator_id") or "").strip()
        try:
            mid = int(d.get("machin_id") or 0)
        except (TypeError, ValueError):
            continue
        if barcode and uid and mid > 0:
            out.setdefault(barcode, (mid, uid))
    return out


def match(asked: dict[str, tuple[int, str]], scanners: dict[str, list[dict]]) -> dict[str, dict]:
    """Keep only the asked people who really scanned the part.

    ``scanners`` — part barcode → the part's ``operators`` (see
    ``part_scanners.build``). Returns part barcode → what is stored with the
    part's defect rows."""
    out: dict[str, dict] = {}
    for barcode, (mid, uid) in (asked or {}).items():
        for o in scanners.get(barcode) or []:
            if int(o.get("machin_id") or 0) == mid and str(o.get("operator_id") or "") == uid:
                process = " + ".join(str(n).strip() for n in o.get("process") or [] if str(n).strip())
                out[barcode] = {
                    "operator_id": uid[:50],
                    "machin_id": mid,
                    "station_no": o.get("station_no"),
                    "process_name": process[:255] or None,
                    "name": o.get("name"),
                }
                break
    return out


def day_owner(entry_barcodes: list[str], operators: dict[str, dict]) -> dict | None:
    """The operator a whole save belongs to: only when EVERY defect entry of
    the save was put against the same person. A save with an untapped part,
    or with two different people, keeps its own guess."""
    seen = {}
    for barcode in entry_barcodes or []:
        who = (operators or {}).get(barcode)
        if not who:
            return None
        seen[(who["machin_id"], who["operator_id"])] = who
    return next(iter(seen.values())) if len(seen) == 1 else None


def by_operator(defect_rows: list[dict]) -> list[dict]:
    """Roll the report's defect rows up per person: the defects each operator
    made, most first. ``marked_qty`` is the part of ``total`` that QC put
    against the person by tapping them. Rows nobody is known for are left
    out."""
    people: dict[tuple, dict] = {}
    for r in defect_rows or []:
        card = str(r.get("operator_rfid") or "").strip()
        if not card:
            continue
        key = (card, int(r.get("machin_id") or 0))
        p = people.setdefault(
            key,
            {
                "operator_rfid": card,
                "operator_id": r.get("operator_id") or card,
                "operator_name": r.get("operator_name") or "",
                "photo_url": r.get("photo_url"),
                "designation": r.get("designation"),
                "machin_id": r.get("machin_id"),
                "machin_code": r.get("machin_code") or "",
                "station_no": None,
                "process_name": None,
                "marked": False,
                "marked_qty": 0,
                "total": 0,
                "defects": {},
            },
        )
        qty = int(r.get("total") or 0)
        p["total"] += qty
        name = r.get("defect_name") or "Unspecified"
        d = p["defects"].setdefault(name, {"name": name, "code": r.get("defect_code") or "", "qty": 0})
        d["qty"] += qty
        if r.get("marked"):
            p["marked"] = True
            p["marked_qty"] += qty
        if r.get("process_name") and not p["process_name"]:
            p["process_name"] = r["process_name"]
            p["station_no"] = r.get("station_no")
    out = []
    for p in people.values():
        if p["total"] <= 0:
            continue
        p["defects"] = sorted(p["defects"].values(), key=lambda d: (-d["qty"], d["name"]))
        out.append(p)
    # the people QC pointed at come first, then by how many defects
    out.sort(key=lambda p: (-p["marked_qty"], -p["total"], p["operator_name"]))
    return out
