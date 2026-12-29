"""A sewn style finds its saved layout under another spelling or colour (no DB)."""

from mbm_automation import machine_efficiency as me
from mbm_automation import style_names as sn

LINE = (67, 327)


def _layout(obm_id, style_no, machine_no, updated_at="2026-12-29T08:00:00"):
    return {
        "obm_id": obm_id,
        "line_no": LINE[1],
        "floor": LINE[0],
        "style_no": style_no,
        "updated_at": updated_at,
        "result": {
            "target_per_hour": 60,
            "style": {"stl_no": style_no},
            "operators": [
                {
                    "station_no": 1, "layout_id": 1, "machine_no": machine_no, "machine_type": "S/N",
                    "operator_count": 1, "smv_total": 0.5, "smv_load": 0.5,
                    "operations": [{"operation_name": "Back rise join", "smv": 0.5}],
                }
            ],
        },
    }


def test_core_drops_what_the_erp_wraps_around_a_style():
    assert sn.style_core("2643-623800001 P161 950-Summer-2026") == "623800001 P161 950"
    assert sn.style_core("12355-12113-4664-621050001 P057 907-Summer-2026-Summer-Summer") == "621050001 P057 907"
    assert sn.style_core("5818-623800001 P161 395-Winter-2026") == "623800001 P161 395"
    # numbers in front are only dropped together with the season at the end
    assert sn.style_core("400636-12") == "400636-12"
    assert sn.style_core("JST71-(WSCE-2711)") == "JST71-(WSCE-2711)"
    assert sn.style_core(" b75108 ") == "B75108"


def test_how_two_names_match():
    assert sn.style_match("621050001 P057 907", "621050001  p057 907") == sn.EXACT
    assert sn.style_match("621050001 P057 907", "4664-621050001 P057 907-Summer-2026") == sn.NAME
    assert sn.style_match("623800001 P161 395", "623800001P161395") == sn.NAME
    assert sn.style_match("623800001 P161 395", "2643-623800001 P161 950-Summer-2026") == sn.COLOUR
    # another design or article is another style
    assert sn.style_match("623800001 P161 395", "623800001 P057 395") is None
    assert sn.style_match("623800001 P161 395", "621050001 P057 907") is None
    # a style written as one number has no colour to set aside
    assert sn.style_match("1928500000002", "1928500000005") is None
    assert sn.style_match("B75108", "B75109") is None
    assert sn.style_match("", "B75108") is None


def test_resolve_takes_the_closest_layout_then_the_newest():
    index = me.build_index(
        [
            _layout(26, "2643-623800001 P161 950-Summer-2026", 310001, "2026-12-29T09:00:00"),
            _layout(24, "621050001 P057 907", 310001),
        ]
    )
    assert me.resolve(index, LINE, "623800001 P161 395") == ("2643-623800001 P161 950-SUMMER-2026", sn.COLOUR)
    assert me.resolve(index, LINE, "621050001 P057 907") == ("621050001 P057 907", sn.EXACT)
    assert me.resolve(index, LINE, "B75108") == ("B75108", None)
    assert me.resolve(index, (67, 999), "621050001 P057 907") == ("621050001 P057 907", None)
    assert me.resolve(index, LINE, "") == ("", None)

    # its own colour beats another colour, however new that one is
    index = me.build_index(
        [
            _layout(26, "2643-623800001 P161 950-Summer-2026", 310001, "2026-12-29T09:00:00"),
            _layout(30, "5818-623800001 P161 395-Winter-2026", 310001, "2026-12-01T09:00:00"),
        ]
    )
    assert me.resolve(index, LINE, "623800001 P161 395") == ("5818-623800001 P161 395-WINTER-2026", sn.NAME)


def test_pieces_of_another_colour_are_valued_with_the_saved_layout():
    index = me.build_index([_layout(26, "2643-623800001 P161 950-Summer-2026", 310001)])
    out = me.compute(
        machines={310001: LINE, 310026: LINE},
        pieces={310001: {"623800001 P161 395": {8: 60, 9: 60}}, 310026: {"623800001 P161 395": {8: 40}}},
        index=index,
        worked={310001: (120, "punch"), 310026: (60, "punch")},
        last_style={310001: "623800001 P161 395", 310026: "623800001 P161 395"},
        line_last_style={LINE: "623800001 P161 395"},
    )
    row = out["310001"]["styles"][0]
    assert row["mapped"] is True and row["reason"] is None and row["current"] is True
    assert row["style"] == "2643-623800001 P161 950-Summer-2026"  # the layout's own name is the key
    assert row["label"] == "623800001 P161 395" and row["sewn_as"] == ["623800001 P161 395"]
    assert row["match"] == sn.COLOUR and row["obm_id"] == 26
    assert out["310001"]["eff_pct"] == 50.0  # 120 pcs × 0.5 ÷ 120 min
    # a machine that is not placed in that layout: the layout exists, the machine is outside it
    assert out["310026"]["styles"][0]["reason"] == me.NOT_IN_LAYOUT

    summary = me.summarise(out)
    (style,) = summary["styles"]
    assert style["has_layout"] is True and style["obm_id"] == 26
    assert style["label"] == "623800001 P161 395" and style["match"] == sn.COLOUR
    assert style["pcs"] == 160 and style["machines"] == 2 and style["mapped_machines"] == 1

    (plan,) = me.station_plans(index=index, machines={310001: LINE, 310026: LINE}, per_machine=out, line_last_style={LINE: "623800001 P161 395"})
    assert plan["default"] is True and plan["pcs"] == 160
    assert plan["style"] == "2643-623800001 P161 950-Summer-2026" and plan["label"] == "623800001 P161 395"


def test_two_spellings_of_one_style_are_one_row():
    index = me.build_index([_layout(24, "621050001 P057 907", 310001)])
    out = me.compute(
        machines={310001: LINE},
        pieces={310001: {"621050001 P057 907": {8: 30}, "4664-621050001 P057 907-Summer-2026": {9: 10}}},
        index=index,
        worked={310001: (60, "punch")},
    )
    (row,) = out["310001"]["styles"]
    assert row["pcs"] == 40 and row["label"] == "621050001 P057 907"
    assert row["sewn_as"] == ["4664-621050001 P057 907-Summer-2026"] and row["match"] == sn.NAME
