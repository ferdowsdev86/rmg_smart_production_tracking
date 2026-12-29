"""Who made a defect — the operator QC tapped on Quality Check."""

from mbm_automation import qc_defect_operator as qdo


def _scanner(mid, uid, **kw):
    return {"machin_id": mid, "operator_id": uid, "name": kw.get("name", "X"),
            "station_no": kw.get("station_no"), "process": kw.get("process", [])}


def test_wanted_keeps_one_person_per_part_and_skips_unusable_entries():
    defects = [
        {"sl": 2, "qty": 1, "barcode": "P1", "machin_id": 310013, "operator_id": "0005776882"},
        {"sl": 3, "qty": 2, "barcode": "P1", "machin_id": 310014, "operator_id": "0009"},  # same part
        {"sl": 2, "qty": 1, "barcode": "P2"},                                        # nobody tapped
        {"sl": 2, "qty": 1, "barcode": "P3", "machin_id": "x", "operator_id": "1"},  # bad machine
        {"sl": 2, "qty": 1, "barcode": "P4", "machin_id": 0, "operator_id": "1"},
        "junk",
    ]
    assert qdo.wanted(defects) == {"P1": (310013, "0005776882")}
    assert qdo.wanted(None) == {}


def test_match_takes_only_people_who_scanned_the_part():
    asked = {"P1": (310013, "A"), "P2": (310013, "A"), "P3": (310099, "Z")}
    scanners = {
        "P1": [_scanner(310011, "B"), _scanner(310013, "A", station_no=23,
                                               process=["THAI POCKET JOIN", " WITH DIAMOND "])],
        "P2": [_scanner(310013, "B")],          # same machine, another person
    }
    got = qdo.match(asked, scanners)
    assert set(got) == {"P1"}
    assert got["P1"]["operator_id"] == "A"
    assert got["P1"]["machin_id"] == 310013
    assert got["P1"]["station_no"] == 23
    assert got["P1"]["process_name"] == "THAI POCKET JOIN + WITH DIAMOND"


def test_match_leaves_the_process_empty_without_a_layout():
    got = qdo.match({"P1": (5, "A")}, {"P1": [_scanner(5, "A")]})
    assert got["P1"]["process_name"] is None and got["P1"]["station_no"] is None


def test_exprs_fall_back_to_the_save_row():
    old = qdo.exprs(False)
    assert old["operator_id"] == "d.operator_id" and old["marked"] == "0"
    new = qdo.exprs(True)
    assert "h.operator_id" in new["operator_id"] and "d.operator_id" in new["operator_id"]
    assert "h.machin_id" in new["machin_id"] and "d.machin_id" in new["machin_id"]


def test_exprs_give_both_text_sides_one_collation():
    # the save and its defect rows may be in different collations; an IF()
    # over the bare columns then breaks MAX() with "Illegal mix of collations"
    new = qdo.exprs(True)
    for col in ("operator_id", "machin_code"):
        assert f"CONVERT(d.{col} USING utf8mb4)" in new[col]
        assert f"CONVERT(h.{col} USING utf8mb4)" in new[col]


def test_by_operator_rolls_defects_up_per_person_marked_first():
    rows = [
        {"operator_rfid": "A", "operator_id": "20L1", "operator_name": "POLY", "machin_id": 13,
         "defect_name": "Broken stitch", "defect_code": "ST B", "total": 2, "marked": True,
         "process_name": "THAI POCKET JOIN", "station_no": 23},
        {"operator_rfid": "A", "operator_id": "20L1", "operator_name": "POLY", "machin_id": 13,
         "defect_name": "Skip stitch", "defect_code": "ST C", "total": 3, "marked": False},
        {"operator_rfid": "B", "operator_id": "25M1", "operator_name": "RUBEL", "machin_id": 6,
         "defect_name": "Skip stitch", "defect_code": "ST C", "total": 9, "marked": False},
        {"operator_rfid": "", "machin_id": 0, "defect_name": "Open seam", "total": 4},
    ]
    people = qdo.by_operator(rows)
    assert [p["operator_name"] for p in people] == ["POLY", "RUBEL"]
    poly = people[0]
    assert poly["total"] == 5 and poly["marked"] is True and poly["marked_qty"] == 2
    assert poly["process_name"] == "THAI POCKET JOIN" and poly["station_no"] == 23
    assert [(d["name"], d["qty"]) for d in poly["defects"]] == [("Skip stitch", 3), ("Broken stitch", 2)]
    assert people[1]["marked"] is False and people[1]["total"] == 9 and people[1]["marked_qty"] == 0


def test_day_owner_only_when_the_whole_save_is_one_person():
    a = {"machin_id": 13, "operator_id": "A"}
    b = {"machin_id": 6, "operator_id": "B"}
    assert qdo.day_owner(["P1", "P1"], {"P1": a}) is a
    assert qdo.day_owner(["P1", "P2"], {"P1": a, "P2": dict(a)}) is not None
    assert qdo.day_owner(["P1", "P2"], {"P1": a}) is None          # P2 untapped
    assert qdo.day_owner(["P1", "P2"], {"P1": a, "P2": b}) is None  # two people
    assert qdo.day_owner([], {"P1": a}) is None
