"""A saved layout follows the Layout IDs of its bulletin, each IoT device
staying with the process its machine sews."""

import json

from line_planner import layout_store
from line_planner.balancer import layout_from_bulletin
from line_planner.bulletin_sync import follow


def _op(row_id, name, mc, smv, layout_id, oid=None):
    return {"id": row_id, "seq": row_id, "operation_id": oid or row_id, "operation_name": name,
            "part_name": "ASSEMBLY", "machine_type": mc, "smv": smv, "section": "ASSEMBLY",
            "attachment": "", "layout_id": layout_id}


def _bulletin():
    # the bulletin as the layout was saved: ids 28, 29, 30, 31 and 33
    return [
        _op(1028, "Mark Leg Pocket Position", "HELPER", 0.45, 28),
        _op(1029, "Attach Leg Pocket Lower Position", "S/N", 0.55, 29),
        _op(1030, "Hidden Top stitch at Leg pocket", "S/N", 0.45, 30),
        _op(1031, "Attach Leg pocket with diamond Stitch", "S/N", 0.85, 31),
        _op(1032, "Measure, mark, Steam & Cut", "HELPER", 0.35, 33),
    ]


def _saved(operations, devices=None):
    """The planner result as it is stored (through JSON), with these devices
    (``station_no -> machine_no``)."""
    result = layout_from_bulletin(operations, efficiency=0.8, working_hours=11)
    slots = [
        layout_store._set_device(s, {"machine_no": (devices or {}).get(s["station_no"]), "machine_id": 5,
                                     "machine_actual_type": "SNAL", "type_match": "exact"})
        for s in result["operators"]
    ]
    result = layout_store._with_slots({**result, "assign_summary": {}}, "operators", slots)
    result["inputs"] = {"obm_id": 27, "line_no": 327, "floor": 67, "efficiency": 0.8,
                        "working_hours": 11, "arrange": "bulletin", "target_per_hour": None}
    result["style"] = {"obm_id": 27, "stl_no": "62468F315 P162 396"}
    result["line"] = {"line_no": 327, "floor": 67}
    return json.loads(json.dumps(result))


def _stations(result):
    return {o["station_no"]: (o["operations"][0]["id"], o.get("machine_no")) for o in result["operators"]}


def test_a_layout_that_stands_as_the_bulletin_says_is_left_alone():
    ops = _bulletin()
    assert follow(_saved(ops, {30: "310011"}), ops) is None


def test_station_numbers_follow_the_layout_ids_and_devices_their_process():
    saved = _saved(_bulletin(), {29: "310009", 30: "310011", 31: "310002", 33: "310042"})
    # the bulletin is renumbered: every row one id lower, and the diamond
    # stitch gets a second operator at 31
    now = [
        _op(1028, "Mark Leg Pocket Position", "HELPER", 0.45, 27),
        _op(1029, "Attach Leg Pocket Lower Position", "S/N", 0.55, 28),
        _op(1030, "Hidden Top stitch at Leg pocket", "S/N", 0.45, 29),
        _op(1031, "Attach Leg pocket with diamond Stitch", "S/N", 0.85, 30, oid=1192),
        _op(1032, "Measure, mark, Steam & Cut", "HELPER", 0.35, 32),
        _op(1094, "Attach Leg pocket with diamond Stitch", "S/N", 0.85, 31, oid=1192),
    ]
    new, info = follow(saved, now)
    assert _stations(new) == {
        27: (1028, None),
        28: (1029, "310009"),
        29: (1030, "310011"),
        30: (1031, "310002"),   # the process the bulletin has at Layout ID 30
        31: (1094, None),       # the new row: a station without a device yet
        32: (1032, "310042"),
    }
    assert info["stations_before"] == 5 and info["stations"] == 6
    assert info["new_stations"] == [31]
    assert {(m["machine_no"], m["from"], m["to"]) for m in info["moved"]} == {
        ("310009", 29, 28), ("310011", 30, 29), ("310002", 31, 30), ("310042", 33, 32),
    }
    assert info["dropped"] == []
    # the two stations of one process know each other
    by_no = {o["station_no"]: o for o in new["operators"]}
    assert by_no[30]["operations"][0]["also_at"] == [31]
    assert by_no[30]["machine_id"] == 5 and by_no[30]["type_match"] == "exact"
    assert by_no[31]["machine_missing"] is True
    # what the layout was saved with is kept
    assert new["inputs"]["obm_id"] == 27 and new["style"]["stl_no"] == "62468F315 P162 396"
    assert new["station_count"] == 6 and new["arranged_by"] == "bulletin"
    # three sewing stations have a machine (a helper's station needs none)
    assert new["assign_summary"]["assigned"] == 3 and new["assign_summary"]["positions"] == 6
    assert new["layout_ids"] == {"total": 6, "with_id": 6, "complete": True}
    # once followed, it stands as the bulletin says
    assert follow(json.loads(json.dumps(new)), now) is None


def test_device_rows_follow_the_new_stations():
    saved = _saved(_bulletin(), {31: "310002"})
    now = [dict(o, layout_id=o["layout_id"] - 1) for o in _bulletin()]
    new, _ = follow(saved, now)
    rows = layout_store.device_rows(new)
    assert [(r["station_no"], r["layout_id"], r["machine_no"]) for r in rows] == [(30, 30, "310002")]


def test_a_device_whose_process_left_the_bulletin_is_told():
    saved = _saved(_bulletin(), {30: "310011", 31: "310002"})
    now = [o for o in _bulletin() if o["id"] != 1030]
    new, info = follow(saved, now)
    assert 30 not in _stations(new)
    assert info["dropped"] == [{"machine_no": "310011", "station_no": 30}]
    assert _stations(new)[31] == (1031, "310002") and info["moved"] == []


def test_two_stations_put_on_one_layout_id_keep_the_first_device():
    saved = _saved(_bulletin(), {29: "310009", 30: "310011"})
    now = [dict(o, layout_id=29) if o["id"] == 1030 else o for o in _bulletin()]
    new, info = follow(saved, now)
    by_no = {o["station_no"]: o for o in new["operators"]}
    assert [op["id"] for op in by_no[29]["operations"]] == [1029, 1030]
    assert by_no[29]["machine_no"] == "310009"
    assert info["dropped"] == [{"machine_no": "310011", "station_no": 30}]


def test_a_changed_process_at_the_same_layout_id_is_followed():
    saved = _saved(_bulletin(), {31: "310002"})
    now = [dict(o, smv=0.9, machine_type="4TOL") if o["id"] == 1031 else o for o in _bulletin()]
    new, info = follow(saved, now)
    by_no = {o["station_no"]: o for o in new["operators"]}
    assert by_no[31]["machine_type"] == "4TOL" and by_no[31]["smv_total"] == 0.9
    assert by_no[31]["machine_no"] == "310002" and info["moved"] == []


def test_a_balanced_layout_does_not_follow():
    saved = _saved(_bulletin())
    saved["arranged_by"] = "auto"
    now = [dict(o, layout_id=o["layout_id"] - 1) for o in _bulletin()]
    assert follow(saved, now) is None


def test_a_bulletin_with_a_row_without_layout_id_is_not_followed():
    saved = _saved(_bulletin(), {31: "310002"})
    now = _bulletin() + [_op(1099, "New row", "S/N", 0.3, None)]
    assert follow(saved, now) is None
