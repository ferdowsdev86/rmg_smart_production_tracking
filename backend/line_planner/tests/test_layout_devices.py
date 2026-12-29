"""The IoT device of each station: the rows written to
``line_layout_iot_device`` and how they are laid over a saved layout."""

from line_planner import layout_store, machine_types


def _slot(slot_no, machine_type, machine_no=None, **extra):
    return {
        "slot_no": slot_no,
        "station_no": slot_no,
        "layout_id": slot_no,
        "machine_type": machine_type,
        "operations": [{"operation_name": f"OP {slot_no}"}],
        "machine_no": machine_no,
        "machine_id": extra.pop("machine_id", None),
        "machine_actual_type": extra.pop("actual", None),
        "type_match": extra.pop("match", None),
        "transfer": extra.pop("transfer", None),
        "machine_missing": machine_no is None,
        **extra,
    }


def _result(*slots):
    return {"operators": list(slots), "transfers": [], "assign_summary": {"assigned": 0}}


def _row(slot_no, machine_no, **extra):
    return {"slot_no": slot_no, "machine_no": machine_no, "machine_id": None,
            "machine_type": None, "type_match": None, "from_line": None, **extra}


def test_only_stations_with_a_device_become_rows():
    rows = layout_store.device_rows(_result(
        _slot(1, "S/N", "310013", machine_id=7, actual="SNAL", match="compatible"),
        _slot(2, "HELPER"),
        _slot(3, "B/T", "310048", transfer={"machine_no": "310048", "from_line": 4}),
    ))
    assert [(r["slot_no"], r["machine_no"]) for r in rows] == [(1, "310013"), (3, "310048")]
    assert rows[0]["machine_id"] == 7
    assert rows[0]["machine_type"] == "SNAL"
    assert rows[0]["station_type"] == "S/N"
    assert rows[0]["operation"] == "OP 1"
    assert rows[1]["from_line"] == 4


def test_a_device_given_to_a_second_station_stays_on_the_first():
    rows = layout_store.device_rows(_result(_slot(1, "S/N", "310013"), _slot(5, "S/N", "310013")))
    assert [(r["slot_no"], r["machine_no"]) for r in rows] == [(1, "310013"), (5, "310013")]
    # and both stations show it again when the layout is opened
    result = _result(_slot(1, "S/N"), _slot(5, "S/N"), _slot(6, "S/N", "310020"))
    out = layout_store.apply_devices(result, [_row(1, "310013"), _row(5, "310013")])
    assert [o["machine_no"] for o in out["operators"]] == ["310013", "310013", None]


def test_several_operations_of_a_station_are_joined():
    slot = _slot(1, "S/N", "310013")
    slot["operations"] = [{"operation_name": "A"}, {"operation_name": "B"}]
    assert layout_store.device_rows(_result(slot))[0]["operation"] == "A + B"


def test_layout_without_rows_is_left_as_it_was_saved():
    result = _result(_slot(1, "S/N", "310013"))
    assert layout_store.apply_devices(result, []) is result


def test_rows_that_agree_with_the_layout_change_nothing():
    result = _result(_slot(1, "S/N", "310013", machine_id=7), _slot(2, "HELPER"))
    assert layout_store.apply_devices(result, [_row(1, "310013", machine_id=7)]) is result


def test_the_row_is_what_the_station_shows():
    result = _result(_slot(1, "S/N", "310013", machine_id=7), _slot(2, "B/T"))
    out = layout_store.apply_devices(result, [
        _row(1, "310099", machine_id=12, machine_type="SNAL", type_match="compatible"),
        _row(2, "310048", machine_id=3, machine_type="B/T", type_match="exact", from_line=4),
    ])
    one, two = out["operators"]
    assert (one["machine_no"], one["machine_id"], one["machine_actual_type"]) == ("310099", 12, "SNAL")
    assert two["machine_no"] == "310048" and two["machine_missing"] is False
    assert two["transfer"] == {"machine_no": "310048", "from_line": 4}
    assert out["transfers"] == [{"station_no": 2, "slot_no": 2, "machine_no": "310048", "from_line": 4}]
    assert out["assign_summary"]["assigned"] == 2 and out["assign_summary"]["borrowed"] == 1
    # the saved result itself is not touched
    assert result["operators"][0]["machine_no"] == "310013"


def test_a_station_without_a_row_shows_no_device():
    result = _result(_slot(1, "S/N", "310013"), _slot(2, "S/N", "310014"), _slot(3, "HELPER", "310015"))
    out = layout_store.apply_devices(result, [_row(1, "310013")])
    assert [o["machine_no"] for o in out["operators"]] == ["310013", None, None]
    assert out["operators"][1]["machine_missing"] is True
    assert out["operators"][2]["machine_missing"] is False  # a helper needs no machine
    assert out["assign_summary"]["unassigned"] == 1
    assert out["assign_summary"]["short"] == [{"machine_type": "S/N", "count": 1}]


def test_a_new_machine_id_alone_is_picked_up():
    result = _result(_slot(1, "S/N", "310013", machine_id=7))
    out = layout_store.apply_devices(result, [_row(1, "310013", machine_id=31)])
    assert out["operators"][0]["machine_id"] == 31


def test_save_takes_the_id_and_type_the_machine_has_now():
    listed = [
        {"id": 31, "machine_no": "310013", "machine_type": "SNAL", "line_no": 1, "floor": 1},
        {"id": 40, "machine_no": "310048", "machine_type": "SNAL", "line_no": 1, "floor": 1},
    ]
    out = machine_types.with_listed_machines([
        _slot(1, "S/N", "310013", machine_id=7, actual="S/N", match="exact"),
        _slot(2, "B/T", "310048", machine_id=9, actual="B/T", match="exact"),
        _slot(3, "S/N", "399999", machine_id=5, actual="S/N", match="exact"),
        _slot(4, "HELPER"),
    ], listed)
    assert (out[0]["machine_id"], out[0]["machine_actual_type"]) == (31, "SNAL")
    assert out[0]["type_match"] in ("exact", "compatible")
    assert (out[1]["machine_id"], out[1]["type_match"]) == (40, "mismatch")
    # a machine that is no longer listed keeps what was sent
    assert (out[2]["machine_id"], out[2]["type_match"]) == (5, "exact")
    assert out[3]["machine_no"] is None


def test_one_station_gets_its_device_and_the_others_are_untouched():
    result = _result(_slot(1, "S/N", "310013", machine_id=7), _slot(2, "S/N"), _slot(3, "HELPER"))
    out = layout_store.with_station_device(
        result, 2, {"machine_no": "310048", "machine_id": 9, "machine_actual_type": "SNAL",
                    "type_match": "compatible", "transfer": {"machine_no": "310048", "from_line": 4}},
    )
    one, two, three = out["operators"]
    assert one is result["operators"][0] and three is result["operators"][2]
    assert (two["machine_no"], two["machine_id"], two["machine_missing"]) == ("310048", 9, False)
    assert out["transfers"] == [{"station_no": 2, "slot_no": 2, "machine_no": "310048", "from_line": 4}]
    assert out["assign_summary"]["assigned"] == 2
    # the result that was passed in is not changed
    assert result["operators"][1]["machine_no"] is None


def test_one_station_loses_its_device():
    result = _result(_slot(1, "S/N", "310013"), _slot(2, "HELPER", "310014"))
    out = layout_store.with_station_device(result, 1, None)
    assert out["operators"][0]["machine_no"] is None and out["operators"][0]["machine_missing"] is True
    assert out["operators"][1]["machine_no"] == "310014"
    # a helper position asks for no machine, so none is missing there
    assert layout_store.with_station_device(result, 2, None)["operators"][1]["machine_missing"] is False


def test_a_station_the_layout_does_not_have_is_refused():
    result = _result(_slot(1, "S/N", "310013"))
    assert layout_store.with_station_device(result, 9, {"machine_no": "310048"}) is None
    assert layout_store.with_station_device(result, None, None) is None


def test_two_screens_scanning_different_stations_keep_both_devices():
    """Each change is made on the layout as it is stored, not on the copy a
    screen holds: the second screen's stale copy does not undo the first."""
    stored = _result(_slot(1, "S/N"), _slot(2, "S/N"), _slot(3, "S/N", "310020"))
    stored = layout_store.with_station_device(stored, 1, {"machine_no": "310013"})  # screen A
    stored = layout_store.with_station_device(stored, 2, {"machine_no": "310014"})  # screen B, opened before A's scan
    assert [o["machine_no"] for o in stored["operators"]] == ["310013", "310014", "310020"]


def test_a_full_save_of_a_saved_layout_keeps_the_stored_devices():
    stored = _result(_slot(1, "S/N", "310013", machine_id=7), _slot(2, "S/N", "310014"), _slot(3, "S/N"))
    stale = _result(_slot(1, "S/N"), _slot(2, "S/N", "310099"), _slot(3, "S/N", "310020"))
    out = layout_store.with_devices_of(stale, stored)
    assert [o["machine_no"] for o in out["operators"]] == ["310013", "310014", None]
    assert out["operators"][0]["machine_id"] == 7 and out["operators"][2]["machine_missing"] is True
    assert out["assign_summary"]["assigned"] == 2
