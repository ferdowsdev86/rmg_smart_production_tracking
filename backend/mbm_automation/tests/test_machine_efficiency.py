"""Unit tests for machine-wise efficiency from the line layout (no DB)."""

import datetime as dt

from mbm_automation import machine_efficiency as me

LINE = (67, 327)


def _layout(obm_id, style_no, target, slots, updated_at="2026-12-28T08:00:00"):
    return {
        "obm_id": obm_id,
        "line_no": LINE[1],
        "floor": LINE[0],
        "style_no": style_no,
        "updated_at": updated_at,
        "result": {
            "target_per_hour": target,
            "style": {"stl_no": style_no},
            "operators": slots,
        },
    }


def _slot(machine_no, name, smv, *, count=1, station=1):
    return {
        "station_no": station,
        "layout_id": station,
        "machine_no": machine_no,
        "machine_type": "S/N",
        "operator_count": count,
        "smv_total": smv,
        "smv_load": smv / count,
        "operations": [{"operation_name": name, "smv": smv}],
    }


def _index():
    return me.build_index(
        [
            _layout(24, "621050001 P057 907", 96.0, [
                _slot("310001", "Front pocket join", 0.96, count=2, station=3),
                _slot("310005", "Side seam", 0.60, station=7),
                _slot(None, "Back rise join", 0.45, station=1),
            ]),
            _layout(20, "192820394 0035 301", 120.0, [
                _slot("310001", "Sleeve join", 0.70, count=2, station=5),
            ]),
        ]
    )


def test_machine_slots_share_the_line_target():
    slots = _index()[(67, 327, "621050001 P057 907")]["machines"]
    assert set(slots) == {310001, 310005}          # the slot without a machine is skipped
    assert slots[310001]["target_per_hour"] == 48.0  # process shared by two stations
    assert slots[310005]["target_per_hour"] == 96.0
    assert slots[310005]["operations"] == [{"name": "Side seam", "smv": 0.6}]


def test_one_style_efficiency():
    out = me.compute(
        machines={310005: LINE},
        pieces={310005: {"621050001 P057 907": {8: 80, 9: 100}}},
        index=_index(),
        worked={310005: (120, "punch")},
        last_style={310005: "621050001 P057 907"},
    )["310005"]
    # 180 pcs × 0.60 = 108 earned minutes over 120 worked
    assert out["earned_min"] == 108.0
    assert out["eff_pct"] == 90.0
    assert out["smv"] == 0.6
    assert out["target_per_hour"] == 96.0
    assert out["hour_targets"] == {"8": 96.0, "9": 96.0}
    assert out["styles"][0]["current"] is True
    assert out["unmapped_pcs"] == 0


def test_two_styles_are_valued_by_what_each_produced():
    out = me.compute(
        machines={310001: LINE},
        pieces={310001: {
            "621050001 P057 907": {8: 48, 9: 24},
            "192820394 0035 301": {9: 30, 10: 60},
        }},
        index=_index(),
        worked={310001: (180, "punch")},
        last_style={310001: "192820394 0035 301"},
    )["310001"]
    # 72 × 0.96 + 90 × 0.70 = 132.12 earned minutes
    assert out["earned_min"] == 132.1
    assert out["eff_pct"] == round(132.12 / 180 * 100, 1)
    # the style sewn now comes first and gives the SMV shown on the row
    assert [s["style"] for s in out["styles"]] == ["192820394 0035 301", "621050001 P057 907"]
    assert out["smv"] == 0.7
    # targets: 48/hr on the first style, 60/hr on the second
    assert out["hour_targets"]["8"] == 48.0
    assert out["hour_targets"]["10"] == 60.0
    # mixed hour: 24 pcs at 48/hr + 30 pcs at 60/hr = exactly one hour of work
    assert out["hour_targets"]["9"] == 54.0
    # day: 72/48 + 90/60 = 3.0 hours for 162 pcs
    assert out["target_per_hour"] == 54.0


def test_style_without_a_layout_is_not_valued():
    out = me.compute(
        machines={310005: LINE, 310099: LINE},
        pieces={
            310005: {"621050001 P057 907": {8: 50}, "NO LAYOUT STYLE": {9: 40}},
            310099: {"621050001 P057 907": {8: 30}},
        },
        index=_index(),
        worked={310005: (120, "punch"), 310099: (60, "clock")},
        last_style={310005: "NO LAYOUT STYLE", 310099: "621050001 P057 907"},
    )
    a = out["310005"]
    assert a["mapped_pcs"] == 50 and a["unmapped_pcs"] == 40
    assert a["earned_min"] == 30.0
    # 120 worked minutes shared by pieces: 50 of 90 pcs → 66.7 min valued
    assert a["valued_min"] == 67 and a["eff_partial"] is True
    assert a["eff_pct"] == 45.0
    reasons = {s["style"]: s["reason"] for s in a["styles"]}
    assert reasons == {"NO LAYOUT STYLE": me.NO_LAYOUT, "621050001 P057 907": None}
    # the machine is not placed in the style's layout: no SMV, no efficiency
    b = out["310099"]
    assert b["styles"][0]["reason"] == me.NOT_IN_LAYOUT
    assert b["eff_pct"] is None and b["target_per_hour"] is None

    summary = me.summarise(out)
    assert summary["machines"] == 1 and summary["machines_with_unvalued_pcs"] == 2
    assert summary["eff_pct"] == round(30.0 / 67 * 100, 1)
    by_style = {s["style"]: s for s in summary["styles"]}
    assert by_style["NO LAYOUT STYLE"]["has_layout"] is False
    assert by_style["621050001 P057 907"]["has_layout"] is True
    assert by_style["621050001 P057 907"]["pcs"] == 80


def test_idle_machine_shows_the_planned_process():
    out = me.compute(
        machines={310005: LINE},
        pieces={},
        index=_index(),
        worked={310005: (60, "clock")},
        line_last_style={LINE: "621050001 p057  907"},  # spacing / case differ
    )["310005"]
    assert out["eff_pct"] is None
    assert out["smv"] == 0.6 and out["target_per_hour"] == 96.0
    assert out["styles"][0]["pcs"] == 0 and out["styles"][0]["mapped"] is True


def test_pieces_without_a_style_follow_the_current_style():
    out = me.compute(
        machines={310005: LINE},
        pieces={310005: {"": {8: 10}, "621050001 P057 907": {8: 40}}},
        index=_index(),
        worked={310005: (60, "punch")},
        last_style={310005: "621050001 P057 907"},
    )["310005"]
    assert len(out["styles"]) == 1 and out["styles"][0]["pcs"] == 50
    assert out["eff_pct"] == 50.0


def test_newest_layout_wins_for_the_same_style():
    index = me.build_index(
        [
            _layout(1, "STYLE A", 50, [_slot("5", "Old", 1.0)], updated_at="2026-11-01T00:00:00"),
            _layout(2, "style a", 60, [_slot("5", "New", 0.5)], updated_at="2026-12-01T00:00:00"),
        ]
    )
    assert index[(67, 327, "STYLE A")]["obm_id"] == 2


def test_station_plan_lists_every_station_in_line_order():
    index = _index()
    machines = {310001: LINE, 310005: LINE}
    per_machine = me.compute(
        machines=machines,
        pieces={310005: {"621050001 P057 907": {8: 50}}, 310001: {"192820394 0035 301": {8: 5}}},
        index=index,
        worked={310001: (60, "punch"), 310005: (60, "punch")},
    )
    # the style sewn now decides the layout
    plan = me.station_plans(
        index=index, machines=machines, per_machine=per_machine,
        line_last_style={LINE: "192820394 0035 301"},
    )[0]
    assert plan["style"] == "192820394 0035 301" and plan["obm_id"] == 20
    # no scan style known: the layout of the style with the most pieces
    plan = me.station_plans(index=index, machines=machines, per_machine=per_machine)[0]
    assert (plan["floor"], plan["line"], plan["style"]) == (67, 327, "621050001 P057 907")
    stations = plan["stations"]
    assert [s["station_no"] for s in stations] == [1, 3, 7]        # line order
    assert [s["machine_no"] for s in stations] == [None, 310001, 310005]
    assert stations[0]["operations"] == [{"name": "Back rise join", "smv": 0.45}]
    assert stations[1]["target_per_hour"] == 48.0
    # every style sewn today that has a layout gets a plan, the default first
    both = me.station_plans(
        index=index, machines=machines, per_machine=per_machine,
        line_last_style={LINE: "192820394 0035 301"},
    )
    assert [(p["style"], p["default"], p["pcs"]) for p in both] == [
        ("192820394 0035 301", True, 5),
        ("621050001 P057 907", False, 50),
    ]
    # a layout of a style that is neither sewn today nor the default is left out
    only = me.station_plans(
        index=index, machines={310005: LINE},
        per_machine={"310005": per_machine["310005"]},
    )
    assert [(p["style"], p["default"]) for p in only] == [("621050001 P057 907", True)]
    # a line without any saved layout has no plan
    assert me.station_plans(index={}, machines=machines, per_machine=per_machine) == []


def test_clock_minutes():
    day = dt.date(2026, 12, 28)
    kw = dict(start_hour=8, day_minutes=600, break_minutes=60, break_from_hour=14)
    assert me.clock_minutes(dt.datetime(2026, 12, 28, 10, 30), day, **kw) == 150
    assert me.clock_minutes(dt.datetime(2026, 12, 28, 15, 0), day, **kw) == 360   # lunch taken off
    assert me.clock_minutes(dt.datetime(2026, 12, 28, 7, 0), day, **kw) == 0
    assert me.clock_minutes(dt.datetime(2026, 12, 29, 9, 0), day, **kw) == 540    # past day: whole shift
