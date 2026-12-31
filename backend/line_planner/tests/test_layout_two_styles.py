"""One IoT device in the layouts of two styles of a line.

A machine can be placed in the layout of every style its line sews. Saving
it in one style's layout must leave it saved — and shown — there, whatever is
saved in the other style's layout afterwards, and on whatever day a screen
believes it is.

``layout_store`` talks to MySQL with raw SQL, so these tests run it against a
small in-memory stand-in for its three tables (:class:`FakeDb`): the store's
own save and read functions are exercised, not copies of them.
"""

import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from line_planner import layout_store

LINE, FLOOR = 327, 67
STYLE_A, STYLE_B = 27, 31          # two OB masters (styles) of the same line
DEVICE = "310013"                  # the machine that is scanned in both
YESTERDAY, TODAY = "2026-12-30", "2026-12-31"   # TODAY is the server's day
EARLIER, AHEAD = "2026-12-29", "2027-01-05"


# ------------------------------------------------------------- stand-in DB

class FakeDb:
    """``mastar_line_layout``, ``child_line_layout`` and
    ``line_layout_iot_device`` as lists of rows, answering the statements
    ``layout_store`` sends."""

    def __init__(self):
        self.tables = {layout_store.MASTER_TABLE: [], layout_store.CHILD_TABLE: [], layout_store.DEVICE_TABLE: []}
        self.ids = {name: 0 for name in self.tables}

    def cursor(self):
        return FakeCursor(self)

    def rows(self, table, **where):
        return [r for r in self.tables[table] if all(r.get(k) == v for k, v in where.items())]

    def insert(self, table, row):
        self.ids[table] += 1
        self.tables[table].append({"id": self.ids[table], **row})


_UNIQUE = {
    layout_store.MASTER_TABLE: ("obm_id", "line_no", "floor"),
    layout_store.CHILD_TABLE: ("master_id", "layout_date"),
}


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.description = []
        self._out = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def fetchone(self):
        return self._out[0] if self._out else None

    def fetchall(self):
        return list(self._out)

    def _answer(self, columns, rows):
        self.description = [(c,) for c in columns]
        self._out = [tuple(r.get(c) for c in columns) for r in rows]

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        params = list(params or [])
        db, M, C, D = self.db, layout_store.MASTER_TABLE, layout_store.CHILD_TABLE, layout_store.DEVICE_TABLE
        self.description, self._out = [], []

        if sql.startswith("INSERT INTO"):
            table = sql.split()[2]
            columns = [c.strip() for c in re.search(r"\(([^)]*)\) VALUES", sql).group(1).split(",")]
            row = dict(zip(columns, params))
            assert len(columns) == len(params), sql
            unique = _UNIQUE.get(table)
            have = db.rows(table, **{k: row[k] for k in unique}) if unique else []
            if have:  # ON DUPLICATE KEY UPDATE: who created it and when stay
                assert "ON DUPLICATE KEY UPDATE" in sql
                have[0].update({k: v for k, v in row.items() if k not in ("created_by", "created_at", *unique)})
            else:
                db.insert(table, row)
        elif sql.startswith(f"UPDATE {D} SET"):
            columns = re.findall(r"(\w+)=%s", sql.split(" WHERE ")[0])
            master_id, slot_no = params[-2:]
            (row,) = db.rows(D, master_id=master_id, slot_no=slot_no)
            row.update(dict(zip(columns, params[:-2])))
        elif sql.startswith(f"DELETE FROM {D}"):
            master_id, gone = params[0], set(params[1:])
            db.tables[D] = [r for r in db.tables[D] if not (r["master_id"] == master_id and r["slot_no"] in gone)]
        elif sql.startswith(f"SELECT c.master_id, c.layout_date, c.layout_json, c.updated_at, x.newest FROM {C}"):
            on_date, line_nos = params[0], set(params[1:])
            out = []
            for master_id in sorted({r["master_id"] for r in db.tables[C] if r["line_no"] in line_nos}):
                days = sorted(str(r["layout_date"]) for r in db.rows(C, master_id=master_id))
                upto = [d for d in days if d <= on_date]
                if upto:
                    (row,) = [r for r in db.rows(C, master_id=master_id) if str(r["layout_date"]) == upto[-1]]
                    out.append({**row, "newest": days[-1]})
            self._answer(["master_id", "layout_date", "layout_json", "updated_at", "newest"], out)
        elif sql.startswith(f"SELECT MAX(layout_date) AS newest FROM {C} WHERE master_id=%s"):
            days = sorted(str(r["layout_date"]) for r in db.rows(C, master_id=params[0]))
            self._answer(["newest"], [{"newest": days[-1] if days else None}])
        elif sql.startswith("SELECT"):
            columns, table, where = re.match(r"SELECT (.+?) FROM (\w+) WHERE (.+)", sql).groups()
            if where.startswith("obm_id=%s AND line_no=%s AND floor=%s"):
                rows = db.rows(table, obm_id=params[0], line_no=params[1], floor=params[2])
                if "layout_date=%s" in where:
                    rows = [r for r in rows if str(r["layout_date"]) == params[3]]
            elif where.startswith("master_id=%s"):
                rows = db.rows(table, master_id=params[0])
            elif where.startswith("master_id IN"):
                rows = sorted((r for r in db.tables[table] if r["master_id"] in params), key=lambda r: r["slot_no"])
            elif where.startswith("line_no IN"):
                rows = [r for r in db.tables[table] if r["line_no"] in params]
            else:
                raise AssertionError(f"statement the stand-in does not know: {sql}")
            names = list(rows[0]) if columns == "*" and rows else [c.strip() for c in columns.split(",")]
            self._answer(names if columns != "*" or rows else ["id"], rows)
        else:
            raise AssertionError(f"statement the stand-in does not know: {sql}")


@pytest.fixture
def db(monkeypatch):
    fake = FakeDb()
    clock = iter(datetime(2026, 12, 31, 8, 0) + timedelta(minutes=n) for n in range(10_000))
    monkeypatch.setattr(layout_store, "connections", {layout_store._CONN: fake})
    monkeypatch.setattr(layout_store, "transaction", SimpleNamespace(atomic=lambda using=None: nullcontext()))
    monkeypatch.setattr(layout_store, "timezone", SimpleNamespace(
        now=lambda: next(clock), localdate=lambda: date.fromisoformat(TODAY)))
    monkeypatch.setattr(layout_store, "_tables_ready", True)
    return fake


# ------------------------------------------------------------------ helpers

def _layout(obm_id, style_no, devices=None):
    """A three-station layout of one style on the line, with these devices
    (``slot_no -> machine_no``)."""
    devices = devices or {}
    slots = [
        {
            "slot_no": n, "station_no": n, "layout_id": n, "machine_type": "S/N",
            "operations": [{"id": obm_id * 100 + n, "operation_name": f"{style_no} OP {n}", "smv": 0.5}],
            "machine_no": devices.get(n), "machine_id": None, "machine_actual_type": None,
            "type_match": None, "transfer": None, "machine_missing": n not in devices,
        }
        for n in (1, 2, 3)
    ]
    return {
        "operators": slots, "transfers": [], "assign_summary": {},
        "style": {"obm_id": obm_id, "stl_no": style_no},
        "line": {"line_no": LINE, "floor": FLOOR},
        "inputs": {"obm_id": obm_id, "line_no": LINE, "floor": FLOOR},
        "target_per_hour": 100,
    }


def _scan(obm_id, slot_no, machine_no, day=TODAY):
    """What the Line Layout page does when a station's device is scanned."""
    device = {"machine_no": machine_no} if machine_no else None
    return layout_store.save_station_device(obm_id, LINE, FLOOR, slot_no, device, layout_date=day)


def _shown(obm_id, day=None):
    """``slot_no -> machine_no`` of a style's layout as the Line Layout page
    is given it."""
    found = layout_store.get_layout(obm_id, LINE, FLOOR, day)
    return {o["slot_no"]: o["machine_no"] for o in found["result"]["operators"]}


def _on_dashboards(day=TODAY):
    """``obm_id -> {slot_no: machine_no}`` as the dashboards read the line."""
    return {
        row["obm_id"]: {o["slot_no"]: o["machine_no"] for o in row["result"]["operators"]}
        for row in layout_store.layouts_for_lines([(FLOOR, LINE)], day)
    }


def _stored(db, machine_no):
    """``(obm_id, slot_no)`` of every row of the device table with this machine."""
    return sorted((r["obm_id"], r["slot_no"]) for r in db.rows(layout_store.DEVICE_TABLE, machine_no=machine_no))


# -------------------------------------------------------------------- tests

def test_a_device_saved_in_two_styles_is_saved_and_shown_in_both(db):
    layout_store.save_layout(_layout(STYLE_A, "STYLE-A"), layout_date=TODAY)
    layout_store.save_layout(_layout(STYLE_B, "STYLE-B"), layout_date=TODAY)

    saved = _scan(STYLE_A, 1, DEVICE)
    assert saved["result"]["operators"][0]["machine_no"] == DEVICE
    assert _shown(STYLE_A) == {1: DEVICE, 2: None, 3: None}
    assert _shown(STYLE_B) == {1: None, 2: None, 3: None}

    # the same device is scanned and saved in the other style
    _scan(STYLE_B, 2, DEVICE)
    assert _shown(STYLE_B) == {1: None, 2: DEVICE, 3: None}
    # ... and the first style is as it was: saved, and shown
    assert _shown(STYLE_A) == {1: DEVICE, 2: None, 3: None}
    assert _stored(db, DEVICE) == [(STYLE_A, 1), (STYLE_B, 2)]
    assert _on_dashboards() == {
        STYLE_A: {1: DEVICE, 2: None, 3: None},
        STYLE_B: {1: None, 2: DEVICE, 3: None},
    }


def test_changing_the_device_in_one_style_leaves_the_other_style_alone(db):
    layout_store.save_layout(_layout(STYLE_A, "STYLE-A", {1: DEVICE}), layout_date=TODAY)
    layout_store.save_layout(_layout(STYLE_B, "STYLE-B", {2: DEVICE}), layout_date=TODAY)

    _scan(STYLE_B, 3, "310048")          # another station of style B gets a device
    _scan(STYLE_B, 2, None)              # style B gives the shared device up
    assert _shown(STYLE_B) == {1: None, 2: None, 3: "310048"}
    assert _shown(STYLE_A) == {1: DEVICE, 2: None, 3: None}
    assert _stored(db, DEVICE) == [(STYLE_A, 1)]

    # a full "Save layout" of style B does not reach style A either
    layout_store.save_layout(_layout(STYLE_B, "STYLE-B", {1: DEVICE}), layout_date=TODAY)
    assert _shown(STYLE_B) == {1: DEVICE, 2: None, 3: None}
    assert _shown(STYLE_A) == {1: DEVICE, 2: None, 3: None}


def test_a_device_saved_from_a_screen_with_yesterdays_date_is_shown_in_both_styles(db):
    """The regression: a save writes the snapshot of the day the screen
    sends. A screen that still had yesterday in it left today's snapshot
    behind the master, and every screen reading today was given that
    snapshot — without the device that had just been saved."""
    for obm_id, style_no in ((STYLE_A, "STYLE-A"), (STYLE_B, "STYLE-B")):
        layout_store.save_layout(_layout(obm_id, style_no), layout_date=YESTERDAY)
        _scan(obm_id, 3, "310048", day=TODAY)       # a screen with today's date

    _scan(STYLE_A, 1, DEVICE, day=YESTERDAY)        # the screen left open overnight
    assert _shown(STYLE_A, TODAY) == {1: DEVICE, 2: None, 3: "310048"}
    assert _shown(STYLE_A) == {1: DEVICE, 2: None, 3: "310048"}

    _scan(STYLE_B, 2, DEVICE, day=YESTERDAY)        # the same device, the other style
    expected = {
        STYLE_A: {1: DEVICE, 2: None, 3: "310048"},
        STYLE_B: {1: None, 2: DEVICE, 3: "310048"},
    }
    for day in (TODAY, None):                       # the Line Layout page
        assert {obm_id: _shown(obm_id, day) for obm_id in expected} == expected
    assert _on_dashboards(TODAY) == expected        # Floor Dashboard, Line Flow
    assert _stored(db, DEVICE) == [(STYLE_A, 1), (STYLE_B, 2)]


def test_a_snapshot_dated_ahead_does_not_hide_what_is_saved_now(db):
    """A save once written under a day ahead (a punch date set forward) made
    today's snapshot look like history: the device was saved, and missing
    from every read of today."""
    for obm_id, style_no in ((STYLE_A, "STYLE-A"), (STYLE_B, "STYLE-B")):
        layout_store.save_layout(_layout(obm_id, style_no), layout_date=TODAY)
    _scan(STYLE_A, 1, DEVICE, day=AHEAD)
    _scan(STYLE_B, 2, DEVICE, day=AHEAD)

    expected = {
        STYLE_A: {1: DEVICE, 2: None, 3: None},
        STYLE_B: {1: None, 2: DEVICE, 3: None},
    }
    for day in (TODAY, None, AHEAD):
        assert {obm_id: _shown(obm_id, day) for obm_id in expected} == expected
    assert _on_dashboards(TODAY) == expected
    assert _stored(db, DEVICE) == [(STYLE_A, 1), (STYLE_B, 2)]


def test_today_is_the_saved_layout_even_with_older_and_newer_snapshots(db):
    layout_store.save_layout(_layout(STYLE_A, "STYLE-A", {3: "310048"}), layout_date=EARLIER)
    _scan(STYLE_A, 2, "310099", day=YESTERDAY)
    _scan(STYLE_A, 1, DEVICE, day=AHEAD)

    assert _shown(STYLE_A, TODAY) == {1: DEVICE, 2: "310099", 3: "310048"}
    assert _on_dashboards(TODAY)[STYLE_A] == {1: DEVICE, 2: "310099", 3: "310048"}
    # the days before today are history, each as it was saved
    assert _shown(STYLE_A, YESTERDAY) == {1: None, 2: "310099", 3: "310048"}
    assert _shown(STYLE_A, EARLIER) == {1: None, 2: None, 3: "310048"}
    assert _on_dashboards(EARLIER)[STYLE_A] == {1: None, 2: None, 3: "310048"}


def test_an_earlier_day_is_still_read_as_it_was_saved(db):
    layout_store.save_layout(_layout(STYLE_A, "STYLE-A", {1: DEVICE}), layout_date=YESTERDAY)
    layout_store.save_layout(_layout(STYLE_B, "STYLE-B", {2: DEVICE}), layout_date=YESTERDAY)
    _scan(STYLE_A, 1, "310099", day=TODAY)          # today style A changes the device

    assert _shown(STYLE_A, TODAY) == {1: "310099", 2: None, 3: None}
    assert _shown(STYLE_A, YESTERDAY) == {1: DEVICE, 2: None, 3: None}     # history
    assert _on_dashboards(YESTERDAY)[STYLE_A] == {1: DEVICE, 2: None, 3: None}
    # style B was not saved today: yesterday's is its current layout
    assert _shown(STYLE_B, TODAY) == _shown(STYLE_B, YESTERDAY) == {1: None, 2: DEVICE, 3: None}
    assert _on_dashboards(TODAY)[STYLE_B] == {1: None, 2: DEVICE, 3: None}


def test_which_snapshot_is_the_layout_as_it_stands_now():
    t1, t2 = datetime(2026, 12, 30, 9), datetime(2026, 12, 31, 9)
    # written by the last save
    assert layout_store.stands_now(TODAY, t2, TODAY, t2)
    # the newest snapshot, though a later save went to an earlier day
    assert layout_store.stands_now(TODAY, t1, TODAY, t2)
    # an earlier day than the newest snapshot is history
    assert not layout_store.stands_now(YESTERDAY, t1, TODAY, t2)
    # a later day than any snapshot: nothing was saved since
    assert layout_store.stands_now("2027-01-02", t1, TODAY, t2)
