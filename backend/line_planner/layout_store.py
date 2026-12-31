"""Persist saved line layouts in the default DB (smartfinishinfloor).

Three tables:
  * ``mastar_line_layout`` — the master (current) layout, one row per
    style(OB)+line+floor. Re-saving the same style+line updates this row.
  * ``child_line_layout``  — a date-wise snapshot written every time the layout
    is saved/changed, one row per master+date (re-saving the same date replaces
    it), so the layout keeps a per-day history.
  * ``line_layout_iot_device`` — the IoT device (machine) of every station of
    the current layout, one row per master+station. Saving the layout rewrites
    the rows, so a station always carries the device it was given last; a
    station that lost its device loses its row.

The whole planner ``result`` (inputs, summary, operator slots with machine
assignments) is stored as JSON in ``layout_json``; a few columns are pulled out
for querying/listing. The device table is what the current layout is shown
with: its rows are laid over the JSON when the layout is read. Tables are
created with raw DDL because this venv's MySQL driver blocks Django migrations.

Several screens can have one layout open. A station's device is therefore
saved on its own (``save_station_device``): the change is applied to the
layout as it is stored now, never to the copy a screen happens to hold, so
two people scanning different stations cannot wipe each other's devices.
"""

from __future__ import annotations

import json

from django.db import connections, transaction
from django.utils import timezone

from line_planner import machine_types

_CONN = "default"

MASTER_TABLE = "mastar_line_layout"
CHILD_TABLE = "child_line_layout"
DEVICE_TABLE = "line_layout_iot_device"

_CREATE_MASTER = f"""
CREATE TABLE IF NOT EXISTS {MASTER_TABLE} (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  obm_id INT NOT NULL,
  line_no INT NOT NULL DEFAULT 0,
  floor INT NOT NULL DEFAULT 0,
  style_no VARCHAR(120) NULL,
  buyer_name VARCHAR(190) NULL,
  line_name VARCHAR(120) NULL,
  manpower INT NULL,
  target_per_hour DECIMAL(10,2) NULL,
  efficiency DECIMAL(7,4) NULL,
  working_hours DECIMAL(6,2) NULL,
  shape VARCHAR(20) NULL,
  total_smv DECIMAL(10,2) NULL,
  station_count INT NULL,
  balance_pct DECIMAL(6,2) NULL,
  bottleneck_station INT NULL,
  layout_json LONGTEXT NULL,
  created_by VARCHAR(120) NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_master (obm_id, line_no, floor)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_CREATE_CHILD = f"""
CREATE TABLE IF NOT EXISTS {CHILD_TABLE} (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  master_id BIGINT NOT NULL,
  obm_id INT NOT NULL,
  line_no INT NOT NULL DEFAULT 0,
  floor INT NOT NULL DEFAULT 0,
  layout_date DATE NOT NULL,
  manpower INT NULL,
  target_per_hour DECIMAL(10,2) NULL,
  efficiency DECIMAL(7,4) NULL,
  working_hours DECIMAL(6,2) NULL,
  shape VARCHAR(20) NULL,
  total_smv DECIMAL(10,2) NULL,
  station_count INT NULL,
  balance_pct DECIMAL(6,2) NULL,
  layout_json LONGTEXT NULL,
  created_by VARCHAR(120) NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_child (master_id, layout_date),
  KEY idx_child_lookup (obm_id, line_no, floor, layout_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""

_CREATE_DEVICE = f"""
CREATE TABLE IF NOT EXISTS {DEVICE_TABLE} (
  id BIGINT AUTO_INCREMENT PRIMARY KEY,
  master_id BIGINT NOT NULL,
  obm_id INT NOT NULL,
  line_no INT NOT NULL DEFAULT 0,
  floor INT NOT NULL DEFAULT 0,
  slot_no INT NOT NULL,
  layout_id INT NULL,
  station_no INT NULL,
  station_type VARCHAR(60) NULL,
  operation VARCHAR(255) NULL,
  machine_no VARCHAR(40) NOT NULL,
  machine_id BIGINT NULL,
  machine_type VARCHAR(60) NULL,
  type_match VARCHAR(20) NULL,
  from_line INT NULL,
  updated_by VARCHAR(120) NULL,
  created_at DATETIME NULL,
  updated_at DATETIME NULL,
  UNIQUE KEY uq_station (master_id, slot_no),
  KEY idx_device_machine (machine_no),
  KEY idx_device_line (line_no, floor)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""


_tables_ready = False


def ensure_tables() -> None:
    """Create the tables once per process. (In MySQL a CREATE TABLE commits
    the transaction it runs in, so it must not run on every read.)"""
    global _tables_ready
    if _tables_ready:
        return
    with connections[_CONN].cursor() as cur:
        cur.execute(_CREATE_MASTER)
        cur.execute(_CREATE_CHILD)
        cur.execute(_CREATE_DEVICE)
    _tables_ready = True


def _rows(sql, params=None):
    with connections[_CONN].cursor() as cur:
        cur.execute(sql, params or [])
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def _summary_cols(result: dict) -> dict:
    style = result.get("style") or {}
    line = result.get("line") or {}
    inputs = result.get("inputs") or {}
    return {
        "obm_id": int(inputs.get("obm_id") or style.get("obm_id") or 0),
        "line_no": int(line.get("line_no") or inputs.get("line_no") or 0),
        "floor": int(line.get("floor") or inputs.get("floor") or 0),
        "style_no": str(style.get("stl_no") or "")[:120] or None,
        "buyer_name": str(style.get("buyer_name") or "")[:190] or None,
        "line_name": str(style.get("hr_line_name") or "")[:120] or None,
        "manpower": inputs.get("manpower") or result.get("manpower_used"),
        "target_per_hour": result.get("target_per_hour"),
        "efficiency": inputs.get("efficiency"),
        "working_hours": inputs.get("working_hours") or result.get("working_hours"),
        "shape": str(inputs.get("shape") or "straight")[:20],
        "total_smv": result.get("total_smv"),
        "station_count": result.get("station_count"),
        "balance_pct": result.get("balance_pct"),
        "bottleneck_station": result.get("bottleneck_station"),
    }


class LayoutExists(Exception):
    """A layout is already saved for this style and line."""


class NotSaved(LookupError):
    """No layout is saved for this style and line."""


class NoSuchStation(LookupError):
    """The saved layout has no such station."""


def _locked_master(cur, obm_id, line_no, floor):
    """``(id, result)`` of the saved master, its row locked until the
    transaction ends so saves of one layout run one after another. The result
    carries the devices of the device table. ``None`` when nothing is saved."""
    cur.execute(
        f"SELECT id, layout_json FROM {MASTER_TABLE} "
        f"WHERE obm_id=%s AND line_no=%s AND floor=%s FOR UPDATE",
        [obm_id, line_no, floor],
    )
    row = cur.fetchone()
    if not row:
        return None
    try:
        result = json.loads(row[1] or "null")
    except (TypeError, ValueError):
        result = None
    master_id = int(row[0])
    if isinstance(result, dict):
        result = apply_devices(result, devices_of([master_id]).get(master_id, []))
    return master_id, result


def save_layout(
    result: dict,
    *,
    layout_date: str,
    user: str | None = None,
    expect_new: bool = False,
    keep_devices: bool = False,
) -> dict:
    """Upsert the master layout, write/replace the date-wise child snapshot
    and rewrite the IoT device of every station — all or nothing.

    ``expect_new``: the screen believes nothing is saved yet; when a layout
    was saved meanwhile :class:`LayoutExists` is raised instead of replacing
    it. ``keep_devices``: the layout is saved already, so its stations keep
    the devices that are stored now (each is saved on its own) whatever the
    screen holds.
    """
    ensure_tables()
    cols = _summary_cols(result)
    if not cols["obm_id"]:
        raise ValueError("result has no obm_id")
    now = timezone.now()
    conn = connections[_CONN]

    with transaction.atomic(using=_CONN), conn.cursor() as cur:
        if expect_new or keep_devices:
            stored = _locked_master(cur, cols["obm_id"], cols["line_no"], cols["floor"])
            if stored and expect_new:
                raise LayoutExists("A layout is already saved for this style and line.")
            if stored and keep_devices and isinstance(stored[1], dict):
                result = with_devices_of(result, stored[1])
        saved = _write(cur, result, layout_date, user, now)
    return {**saved, "result": result}


def save_station_device(
    obm_id: int,
    line_no: int,
    floor: int,
    slot_no: int,
    device: dict | None,
    *,
    layout_date: str,
    user: str | None = None,
    refresh=None,
    station_no=None,
) -> dict:
    """Give one station of the saved layout its IoT device (``device``:
    machine_no, machine_id, machine_actual_type, type_match, transfer) or take
    it away (``None``). Only that station changes — the change is made on the
    layout as it is stored now. ``refresh(result)`` may bring the machines up
    to date before the write. ``station_no``: the number the screen shows for
    that station; when the stored layout has another station there (it was
    rearranged meanwhile) nothing is saved. Returns what :func:`save_layout`
    returns."""
    ensure_tables()
    now = timezone.now()
    with transaction.atomic(using=_CONN), connections[_CONN].cursor() as cur:
        stored = _locked_master(cur, obm_id, line_no, floor)
        if not stored or not isinstance(stored[1], dict):
            raise NotSaved("No layout is saved for this style and line.")
        if station_no is not None:
            at = next((o for o in _slots(stored[1])[1] if _int(o.get("slot_no")) == _int(slot_no)), None)
            if at is not None and _int(at.get("station_no")) != _int(station_no):
                raise NoSuchStation("The saved layout has another station there.")
        result = with_station_device(stored[1], slot_no, device)
        if result is None:
            raise NoSuchStation("The saved layout has no such station.")
        if refresh is not None:
            try:
                result = refresh(result)
            except Exception:
                pass  # the machine list is unreachable: keep the device as it was sent
        saved = _write(cur, result, layout_date, user, now)
    return {**saved, "result": result}


def lines_of(obm_id: int) -> list[tuple[int, int]]:
    """``(line_no, floor)`` of every saved layout of this style (OB master)."""
    ensure_tables()
    rows = _rows(f"SELECT line_no, floor FROM {MASTER_TABLE} WHERE obm_id=%s ORDER BY id", [obm_id])
    return [(int(r["line_no"] or 0), int(r["floor"] or 0)) for r in rows]


def follow_bulletin(
    obm_id: int,
    line_no: int,
    floor: int,
    follow,
    *,
    layout_date: str,
    user: str | None = None,
    refresh=None,
) -> dict | None:
    """Rearrange the saved layout as its bulletin says now.

    ``follow(result)`` answers ``(new result, what changed)`` or ``None`` when
    the layout stands as the bulletin says (see ``bulletin_sync.follow``).
    Nothing is written, and ``None`` is returned, when there is no saved
    layout or nothing to change. Otherwise the master, the snapshot of
    ``layout_date`` and the device rows are written — like a save — and what
    :func:`save_layout` returns comes back with ``sync`` (what changed)."""
    ensure_tables()
    # the usual case — nothing to change — is found without locking the row
    seen = _rows(
        f"SELECT id, layout_json FROM {MASTER_TABLE} WHERE obm_id=%s AND line_no=%s AND floor=%s LIMIT 1",
        [obm_id, line_no, floor],
    )
    if not seen:
        return None
    try:
        current = json.loads(seen[0].get("layout_json") or "null")
    except (TypeError, ValueError):
        return None
    if not isinstance(current, dict) or not follow(current):
        return None
    now = timezone.now()
    with transaction.atomic(using=_CONN), connections[_CONN].cursor() as cur:
        stored = _locked_master(cur, obm_id, line_no, floor)
        if not stored or not isinstance(stored[1], dict):
            return None
        out = follow(stored[1])
        if not out:
            return None
        result, info = out
        if refresh is not None:
            try:
                result = refresh(result)
            except Exception:
                pass  # the machine list is unreachable: keep the devices as they were
        saved = _write(cur, result, layout_date, user, now)
    return {**saved, "result": result, "sync": info}


def _write(cur, result: dict, layout_date: str, user, now) -> dict:
    """Master, date-wise snapshot and device rows of one planner result."""
    cols = _summary_cols(result)
    payload = json.dumps(result, default=str)
    # --- master (one per obm_id+line+floor) -----------------------------
    cur.execute(
        f"""
        INSERT INTO {MASTER_TABLE}
          (obm_id, line_no, floor, style_no, buyer_name, line_name, manpower,
           target_per_hour, efficiency, working_hours, shape, total_smv,
           station_count, balance_pct, bottleneck_station, layout_json,
           created_by, created_at, updated_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          style_no=VALUES(style_no), buyer_name=VALUES(buyer_name),
          line_name=VALUES(line_name), manpower=VALUES(manpower),
          target_per_hour=VALUES(target_per_hour), efficiency=VALUES(efficiency),
          working_hours=VALUES(working_hours), shape=VALUES(shape),
          total_smv=VALUES(total_smv), station_count=VALUES(station_count),
          balance_pct=VALUES(balance_pct), bottleneck_station=VALUES(bottleneck_station),
          layout_json=VALUES(layout_json), updated_at=VALUES(updated_at)
        """,
        [
            cols["obm_id"], cols["line_no"], cols["floor"], cols["style_no"],
            cols["buyer_name"], cols["line_name"], cols["manpower"],
            cols["target_per_hour"], cols["efficiency"], cols["working_hours"],
            cols["shape"], cols["total_smv"], cols["station_count"],
            cols["balance_pct"], cols["bottleneck_station"], payload,
            user, now, now,
        ],
    )
    cur.execute(
        f"SELECT id FROM {MASTER_TABLE} WHERE obm_id=%s AND line_no=%s AND floor=%s",
        [cols["obm_id"], cols["line_no"], cols["floor"]],
    )
    master_id = cur.fetchone()[0]

    # --- child (one per master+date) ------------------------------------
    cur.execute(
        f"""
        INSERT INTO {CHILD_TABLE}
          (master_id, obm_id, line_no, floor, layout_date, manpower,
           target_per_hour, efficiency, working_hours, shape, total_smv,
           station_count, balance_pct, layout_json, created_by, created_at, updated_at)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE
          manpower=VALUES(manpower), target_per_hour=VALUES(target_per_hour),
          efficiency=VALUES(efficiency), working_hours=VALUES(working_hours),
          shape=VALUES(shape), total_smv=VALUES(total_smv),
          station_count=VALUES(station_count), balance_pct=VALUES(balance_pct),
          layout_json=VALUES(layout_json), updated_at=VALUES(updated_at)
        """,
        [
            master_id, cols["obm_id"], cols["line_no"], cols["floor"], layout_date,
            cols["manpower"], cols["target_per_hour"], cols["efficiency"],
            cols["working_hours"], cols["shape"], cols["total_smv"],
            cols["station_count"], cols["balance_pct"], payload, user, now, now,
        ],
    )

    # --- IoT device of each station (current layout) ---------------------
    devices = _save_devices(cur, master_id, cols, result, user, now)

    return {"master_id": master_id, "layout_date": layout_date, "saved_at": now.isoformat(), "devices": devices}



# ---------------------------------------------------------------- IoT devices

def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _slots(result: dict) -> tuple[str, list]:
    key = "operators" if result.get("operators") else "stations"
    return key, list(result.get(key) or [])


def device_rows(result: dict) -> list[dict]:
    """The stations of a planner result that have an IoT device, as the rows
    of ``line_layout_iot_device`` — one row per station. A device given to a
    second station stays on the first as well: what a station was given is
    kept until that station is given another device or loses its own."""
    _, slots = _slots(result or {})
    by_slot: dict[int, dict] = {}
    for o in slots:
        machine_no = str(o.get("machine_no") or "").strip()
        slot_no = _int(o.get("slot_no"))
        if not machine_no or slot_no is None:
            continue
        names = [str(op.get("operation_name") or "").strip() for op in (o.get("operations") or [])]
        operation = " + ".join(n for n in names if n) or str(o.get("operation_name") or "").strip()
        by_slot[slot_no] = {
            "slot_no": slot_no,
            "layout_id": _int(o.get("layout_id")),
            "station_no": _int(o.get("station_no")),
            "station_type": str(o.get("machine_type") or "").strip()[:60] or None,
            "operation": operation[:255] or None,
            "machine_no": machine_no[:40],
            "machine_id": _int(o.get("machine_id")),
            "machine_type": str(o.get("machine_actual_type") or "").strip()[:60] or None,
            "type_match": str(o.get("type_match") or "")[:20] or None,
            "from_line": _int((o.get("transfer") or {}).get("from_line")),
        }
    return sorted(by_slot.values(), key=lambda r: r["slot_no"])


def _save_devices(cur, master_id: int, cols: dict, result: dict, user, now) -> int:
    """Make the device rows of a layout match the planner result: a station's
    row is updated in place (who and when change only with the device), a new
    station gets a row, a station that lost its device loses its row."""
    rows = device_rows(result)
    cur.execute(f"SELECT slot_no, machine_no FROM {DEVICE_TABLE} WHERE master_id=%s", [master_id])
    have = {int(slot): str(machine) for slot, machine in cur.fetchall()}
    gone = sorted(set(have) - {r["slot_no"] for r in rows})
    if gone:
        marks = ", ".join(["%s"] * len(gone))
        cur.execute(f"DELETE FROM {DEVICE_TABLE} WHERE master_id=%s AND slot_no IN ({marks})", [master_id, *gone])
    for r in rows:
        facts = [
            cols["obm_id"], cols["line_no"], cols["floor"], r["layout_id"], r["station_no"],
            r["station_type"], r["operation"], r["machine_no"], r["machine_id"],
            r["machine_type"], r["type_match"], r["from_line"],
        ]
        if r["slot_no"] not in have:
            cur.execute(
                f"""
                INSERT INTO {DEVICE_TABLE}
                  (obm_id, line_no, floor, layout_id, station_no, station_type, operation,
                   machine_no, machine_id, machine_type, type_match, from_line,
                   master_id, slot_no, updated_by, created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                """,
                [*facts, master_id, r["slot_no"], user, now, now],
            )
            continue
        stamp, stamped = "", []
        if have[r["slot_no"]] != r["machine_no"]:
            stamp, stamped = ", updated_by=%s, updated_at=%s", [user, now]
        cur.execute(
            f"""
            UPDATE {DEVICE_TABLE} SET
              obm_id=%s, line_no=%s, floor=%s, layout_id=%s, station_no=%s, station_type=%s,
              operation=%s, machine_no=%s, machine_id=%s, machine_type=%s, type_match=%s,
              from_line=%s{stamp}
            WHERE master_id=%s AND slot_no=%s
            """,
            [*facts, *stamped, master_id, r["slot_no"]],
        )
    return len(rows)


def devices_of(master_ids) -> dict[int, list[dict]]:
    """The saved device rows of these layouts, per master id."""
    ids = sorted({int(i) for i in master_ids if i is not None})
    if not ids:
        return {}
    marks = ", ".join(["%s"] * len(ids))
    out: dict[int, list[dict]] = {}
    for r in _rows(f"SELECT * FROM {DEVICE_TABLE} WHERE master_id IN ({marks}) ORDER BY slot_no", ids):
        out.setdefault(int(r["master_id"]), []).append(r)
    return out


def apply_devices(result, rows) -> dict:
    """Lay the saved device rows over a planner result: every station shows
    the device its row names, a station without a row shows none. A layout
    with no rows at all is returned as it is (it was saved before the device
    table existed). Returns a new dict when anything differs."""
    if not rows or not isinstance(result, dict):
        return result
    by_slot = {int(r["slot_no"]): r for r in rows}
    key, slots = _slots(result)
    out, changed = [], False
    for o in slots:
        r = by_slot.get(_int(o.get("slot_no")))
        have = str(o.get("machine_no") or "")
        if r and (str(r["machine_no"]) != have or _int(o.get("machine_id")) != _int(r.get("machine_id"))):
            o = {
                **o,
                "machine_no": str(r["machine_no"]),
                "machine_id": _int(r.get("machine_id")),
                "machine_actual_type": r.get("machine_type") or None,
                "type_match": r.get("type_match") or None,
                "machine_missing": False,
                "transfer": (
                    {"machine_no": str(r["machine_no"]), "from_line": r["from_line"]}
                    if r.get("from_line") is not None else None
                ),
            }
            changed = True
        elif not r and have:
            o = {
                **o,
                "machine_no": None, "machine_id": None, "machine_actual_type": None,
                "type_match": None, "transfer": None,
                "machine_missing": machine_types.needs_machine(o.get("machine_type")),
            }
            changed = True
        out.append(o)
    if not changed:
        return result
    new = {**result, key: out}
    new["transfers"] = [
        {"station_no": o.get("station_no"), "slot_no": o.get("slot_no"), **o["transfer"]}
        for o in out if o.get("transfer")
    ]
    if "assign_summary" in result:
        new["assign_summary"] = _assign_summary(out)
    return new


_DEVICE_KEYS = ("machine_no", "machine_id", "machine_actual_type", "type_match", "transfer")


def _with_slots(result: dict, key: str, slots: list[dict]) -> dict:
    """The result with these positions and the figures that follow from them."""
    new = {**result, key: slots}
    new["transfers"] = [
        {"station_no": o.get("station_no"), "slot_no": o.get("slot_no"), **o["transfer"]}
        for o in slots if o.get("transfer")
    ]
    if "assign_summary" in result:
        new["assign_summary"] = _assign_summary(slots)
    return new


def _set_device(slot: dict, device: dict | None) -> dict:
    machine_no = str((device or {}).get("machine_no") or "").strip()
    if not machine_no:
        return {
            **slot,
            "machine_no": None, "machine_id": None, "machine_actual_type": None,
            "type_match": None, "transfer": None,
            "machine_missing": machine_types.needs_machine(slot.get("machine_type")),
        }
    transfer = device.get("transfer") if isinstance(device.get("transfer"), dict) else None
    return {
        **slot,
        "machine_no": machine_no,
        "machine_id": _int(device.get("machine_id")),
        "machine_actual_type": device.get("machine_actual_type") or None,
        "type_match": device.get("type_match") or None,
        "machine_missing": False,
        "transfer": (
            {"machine_no": machine_no, "from_line": _int(transfer.get("from_line"))}
            if transfer and transfer.get("from_line") is not None else None
        ),
    }


def with_station_device(result: dict, slot_no, device: dict | None) -> dict | None:
    """The planner result after one station got ``device`` (or lost its own
    with ``None``); every other station is untouched. ``None`` when the
    result has no such station."""
    key, slots = _slots(result or {})
    want = _int(slot_no)
    if want is None or not any(_int(o.get("slot_no")) == want for o in slots):
        return None
    return _with_slots(result, key, [_set_device(o, device) if _int(o.get("slot_no")) == want else o for o in slots])


def with_devices_of(result: dict, stored: dict) -> dict:
    """``result`` with every station carrying the device it has in ``stored``
    (the layout as it is saved now): what a screen holds about the devices
    is not taken over."""
    key, slots = _slots(result or {})
    have = {_int(o.get("slot_no")): o for o in _slots(stored or {})[1]}
    return _with_slots(
        result, key,
        [_set_device(o, {k: (have.get(_int(o.get("slot_no"))) or {}).get(k) for k in _DEVICE_KEYS}) for o in slots],
    )


def _assign_summary(slots: list[dict]) -> dict:
    counts = {"positions": len(slots), "assigned": 0, "borrowed": 0, "no_machine_needed": 0, "unassigned": 0}
    short: dict[str, int] = {}
    for o in slots:
        if not machine_types.needs_machine(o.get("machine_type")):
            counts["no_machine_needed"] += 1
        elif o.get("machine_no"):
            counts["assigned"] += 1
            if o.get("transfer"):
                counts["borrowed"] += 1
        else:
            counts["unassigned"] += 1
            name = (o.get("machine_type") or "").strip() or "?"
            short[name] = short.get(name, 0) + 1
    return {**counts, "short": [{"machine_type": t, "count": n} for t, n in sorted(short.items())]}


def backfill_devices() -> int:
    """Write the device rows of layouts saved before the device table
    existed, from their JSON. Layouts that already have rows are left alone.
    Returns the number of rows written."""
    ensure_tables()
    masters = _rows(
        f"SELECT m.id, m.obm_id, m.line_no, m.floor, m.layout_json, m.created_by, m.updated_at "
        f"FROM {MASTER_TABLE} m WHERE NOT EXISTS "
        f"(SELECT 1 FROM {DEVICE_TABLE} d WHERE d.master_id = m.id)"
    )
    written = 0
    for m in masters:
        try:
            result = json.loads(m.get("layout_json") or "null")
        except (TypeError, ValueError):
            continue
        if not isinstance(result, dict):
            continue
        with transaction.atomic(using=_CONN), connections[_CONN].cursor() as cur:
            written += _save_devices(cur, int(m["id"]), m, result, m.get("created_by"), m.get("updated_at"))
    return written


def stands_now(snapshot_date, snapshot_saved, newest_date, master_saved) -> bool:
    """Is a date-wise snapshot the layout as it stands now? It is when it
    was written by the last save, or when no later day has a snapshot.

    A save writes the master and the snapshot of ONE day. A screen that
    saves under an earlier day (it stayed open overnight) leaves the newest
    snapshot behind the master: that snapshot still is the current layout —
    read from the master, with the devices of the device table — and must
    not be shown as it was written, without the devices saved since."""
    if snapshot_saved == master_saved:
        return True
    if snapshot_date is None or newest_date is None:
        return newest_date is None
    return str(snapshot_date) >= str(newest_date)


def get_layout(obm_id: int, line_no: int, floor: int, layout_date: str | None = None) -> dict | None:
    """Return the saved layout as it stood on ``layout_date``, or as it
    stands now when no date is given, or today's (or a later day's).
    ``None`` when nothing is saved for this style+line.

    The layout as it stands now is the master with the devices of
    ``line_layout_iot_device`` — whatever day the last save was written
    under. Only the snapshot of an earlier day than the newest one is
    history: it keeps the stations and devices it was saved with."""
    ensure_tables()
    master = _rows(
        f"SELECT * FROM {MASTER_TABLE} WHERE obm_id=%s AND line_no=%s AND floor=%s LIMIT 1",
        [obm_id, line_no, floor],
    )
    if not master:
        return None
    master = master[0]
    child = None
    # today (or a day ahead) is never history: whatever days the snapshots
    # carry, the layout of today is the one that is saved now
    if layout_date and str(layout_date) < timezone.localdate().isoformat():
        child = _rows(
            f"SELECT * FROM {CHILD_TABLE} WHERE obm_id=%s AND line_no=%s AND floor=%s "
            f"AND layout_date=%s LIMIT 1",
            [obm_id, line_no, floor, layout_date],
        )
        child = child[0] if child else None
    if child:
        newest = _rows(
            f"SELECT MAX(layout_date) AS newest FROM {CHILD_TABLE} WHERE master_id=%s", [master["id"]]
        )[0]["newest"]
        if not stands_now(child.get("layout_date"), child.get("updated_at"), newest, master.get("updated_at")):
            return _unpack(child, source="child")
    found = _unpack(master, source="master")
    if child:
        found.update(source="child", layout_date=str(child["layout_date"]))
    found["result"] = apply_devices(found["result"], devices_of([master["id"]]).get(int(master["id"]), []))
    return found


def list_saved_dates(obm_id: int, line_no: int, floor: int) -> list[str]:
    ensure_tables()
    rows = _rows(
        f"SELECT layout_date FROM {CHILD_TABLE} WHERE obm_id=%s AND line_no=%s AND floor=%s "
        f"ORDER BY layout_date DESC",
        [obm_id, line_no, floor],
    )
    return [str(r["layout_date"]) for r in rows]


def layouts_for_lines(line_keys, on_date) -> list[dict]:
    """Every saved layout of these ``(floor, line_no)`` keys as it stood on
    ``on_date``: the layout as it stands now (the master with its devices)
    for today, and for an earlier day that no later day has a snapshot of;
    else the newest date-wise snapshot up to that day. Each row: obm_id, line_no, floor, style_no, updated_at, result.
    Read-only — returns ``[]`` when the tables do not exist yet."""
    keys = {(int(f), int(ln)) for f, ln in line_keys}
    if not keys:
        return []
    line_nos = sorted({ln for _, ln in keys})
    marks = ", ".join(["%s"] * len(line_nos))
    try:
        masters = _rows(
            f"SELECT id, obm_id, line_no, floor, style_no, layout_json, updated_at "
            f"FROM {MASTER_TABLE} WHERE line_no IN ({marks})",
            line_nos,
        )
        # per layout: the newest snapshot up to that day, and its newest at all
        children = _rows(
            f"SELECT c.master_id, c.layout_date, c.layout_json, c.updated_at, x.newest FROM {CHILD_TABLE} c "
            f"JOIN (SELECT master_id, MAX(layout_date) AS newest, "
            f"             MAX(CASE WHEN layout_date <= %s THEN layout_date END) AS d "
            f"      FROM {CHILD_TABLE} WHERE line_no IN ({marks}) GROUP BY master_id) x "
            f"  ON x.master_id = c.master_id AND x.d = c.layout_date",
            [str(on_date), *line_nos],
        )
    except Exception:
        return []
    snapshot = {int(c["master_id"]): c for c in children}
    masters = [m for m in masters if (int(m["floor"] or 0), int(m["line_no"] or 0)) in keys]
    try:
        devices = devices_of(m["id"] for m in masters)
    except Exception:
        devices = {}  # the device table does not exist yet
    # today (or a day ahead) is never history, whatever days the snapshots carry
    is_history = str(on_date) < timezone.localdate().isoformat()
    out = []
    for m in masters:
        src = (snapshot.get(int(m["id"])) if is_history else None) or m
        # the layout as it stands now is the master with the devices of the
        # device table; only an earlier day's snapshot is read as it was saved
        if src is not m and stands_now(src.get("layout_date"), src.get("updated_at"), src.get("newest"), m.get("updated_at")):
            src = m
        try:
            result = json.loads(src.get("layout_json") or "null")
        except (TypeError, ValueError):
            result = None
        if not isinstance(result, dict):
            continue
        if src is m:
            result = apply_devices(result, devices.get(int(m["id"]), []))
        out.append(
            {
                "obm_id": m["obm_id"],
                "line_no": m["line_no"],
                "floor": m["floor"],
                "style_no": m["style_no"],
                "updated_at": src["updated_at"].isoformat() if src.get("updated_at") else "",
                "result": result,
            }
        )
    return out


def _unpack(row: dict, *, source: str) -> dict:
    try:
        result = json.loads(row.get("layout_json") or "null")
    except (TypeError, ValueError):
        result = None
    return {
        "source": source,
        "layout_date": str(row.get("layout_date")) if row.get("layout_date") else None,
        "saved_at": row.get("updated_at").isoformat() if row.get("updated_at") else None,
        "result": result,
    }
