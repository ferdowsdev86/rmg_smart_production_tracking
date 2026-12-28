"""Unit tests for the pure line balancer (no DB needed)."""

import pytest

from line_planner.balancer import balance_line


def _ops():
    # 6 operations, two pairs of tiny same-type ops that should combine
    return [
        {"seq": 1, "operation_name": "A small", "machine_type": "SNLS", "smv": 0.20},
        {"seq": 2, "operation_name": "A small 2", "machine_type": "SNLS", "smv": 0.20},
        {"seq": 3, "operation_name": "Overlock big", "machine_type": "OL-4T", "smv": 0.90},
        {"seq": 4, "operation_name": "Flatlock", "machine_type": "FL", "smv": 0.50},
        {"seq": 5, "operation_name": "Button hole", "machine_type": "BH", "smv": 0.15},
        {"seq": 6, "operation_name": "Button sew", "machine_type": "BS", "smv": 0.15},
    ]


def test_total_smv_and_takt():
    r = balance_line(_ops(), manpower=6, efficiency=0.6, working_hours=8)
    assert r["total_smv"] == pytest.approx(2.10, abs=1e-6)
    # target/hr = 6*60*0.6/2.10 ; takt = 60/target
    assert r["target_per_hour"] == pytest.approx(102.86, abs=0.1)
    assert r["takt_time"] == pytest.approx(60 / r["target_per_hour"], abs=1e-3)


def test_manpower_is_respected():
    r = balance_line(_ops(), manpower=6)
    assert r["manpower_used"] == 6
    assert sum(s["operator_count"] for s in r["stations"]) == 6


def test_adjacent_same_type_small_ops_combine():
    # the two SNLS 0.20 ops are adjacent and tiny -> one station
    r = balance_line(_ops(), manpower=8)
    snls = [s for s in r["stations"] if s["machine_type"] == "SNLS"]
    assert len(snls) == 1
    assert len(snls[0]["operations"]) == 2


def test_different_type_ops_do_not_combine():
    r = balance_line(_ops(), manpower=8)
    # BH and BS are different types even though both tiny and adjacent
    types = [s["machine_type"] for s in r["stations"]]
    assert "BH" in types and "BS" in types


def test_sequence_order_preserved():
    r = balance_line(_ops(), manpower=8)
    nos = [s["station_no"] for s in r["stations"]]
    assert nos == sorted(nos)
    first_ops = r["stations"][0]["operations"]
    assert first_ops[0]["seq"] == 1


def test_balance_pct_and_bottleneck():
    r = balance_line(_ops(), manpower=6)
    assert 0 < r["balance_pct"] <= 100
    assert r["bottleneck_station"] is not None
    bottleneck = [s for s in r["stations"] if s["is_bottleneck"]]
    assert len(bottleneck) == 1
    # bottleneck has the max per-operator load
    assert bottleneck[0]["smv_load"] == max(s["smv_load"] for s in r["stations"])


def test_target_per_hour_input_path():
    r = balance_line(_ops(), target_per_hour=120, working_hours=10)
    assert r["target_per_hour"] == 120
    assert r["takt_time"] == pytest.approx(0.5, abs=1e-6)
    assert r["day_target"] == 1200


def test_machine_requirement_sums_operators():
    r = balance_line(_ops(), manpower=6)
    assert sum(r["machine_requirement"].values()) == 6


def test_requires_manpower_or_target():
    with pytest.raises(ValueError):
        balance_line(_ops())


def test_zero_smv_raises():
    with pytest.raises(ValueError):
        balance_line([{"seq": 1, "operation_name": "x", "machine_type": "SNLS", "smv": 0}], manpower=4)


# ---------------------------------------------------------------- bulletin layout

from line_planner.balancer import layout_from_bulletin, layout_id_status


def _bulletin():
    # one row per operator: "Pocket join" needs two operators (rows 2 and 5)
    def op(seq, name, oid, mc, smv, lay):
        return {"seq": seq, "id": seq, "operation_id": oid, "operation_name": name, "part_name": "FRONT",
                "machine_type": mc, "smv": smv, "layout_id": lay}
    return [
        op(1, "Rise join", 10, "5TOL", 0.45, 1),
        op(2, "Pocket join", 11, "S/N", 0.90, 2),
        op(3, "Bag close", 12, "4TOL", 0.55, 4),
        op(4, "Mark", 13, "HELPER", 0.50, 5),
        op(5, "Pocket join", 11, "S/N", 0.90, 3),
    ]


def test_layout_id_status():
    ops = _bulletin()
    assert layout_id_status(ops) == {"total": 5, "with_id": 5, "complete": True}
    ops[0]["layout_id"] = None
    assert layout_id_status(ops) == {"total": 5, "with_id": 4, "complete": False}
    assert layout_id_status([])["complete"] is False
    with pytest.raises(ValueError):
        layout_from_bulletin(ops)


def test_bulletin_layout_puts_each_row_at_its_layout_id():
    r = layout_from_bulletin(_bulletin(), efficiency=0.8, working_hours=10)
    slots = r["operators"]
    assert [s["layout_id"] for s in slots] == [1, 2, 3, 4, 5]
    assert [s["slot_no"] for s in slots] == [1, 2, 3, 4, 5]
    assert [s["operations"][0]["operation_name"] for s in slots] == [
        "Rise join", "Pocket join", "Pocket join", "Bag close", "Mark"]
    assert r["arranged_by"] == "bulletin" and r["manpower_used"] == 5
    assert r["machine_requirement"] == {"5TOL": 1, "S/N": 2, "4TOL": 1, "HELPER": 1}


def test_bulletin_layout_counts_a_shared_operation_once():
    r = layout_from_bulletin(_bulletin(), efficiency=0.8, working_hours=10)
    # 0.45 + 0.90 + 0.55 + 0.50 — the second "Pocket join" row is a second operator
    assert r["total_smv"] == pytest.approx(2.40)
    assert r["target_per_hour"] == pytest.approx(5 * 60 * 0.8 / 2.40)
    two, three = r["operators"][1], r["operators"][2]
    assert two["station_no"] == three["station_no"]
    assert (two["sub_index"], three["sub_index"]) == (1, 2)
    assert two["operator_count"] == three["operator_count"] == 2
    assert two["smv_total"] == pytest.approx(0.90) and two["smv_load"] == pytest.approx(0.45)
    # the heaviest single position is "Bag close" at layout id 4
    assert r["bottleneck_position"] == 4
    assert [s["is_bottleneck"] for s in r["operators"]] == [False, False, False, True, False]
    assert r["station_count"] == 4
    assert next(s for s in r["stations"] if s["operator_count"] == 2)["layout_ids"] == [2, 3]


def test_bulletin_layout_rows_and_gaps():
    ops = _bulletin()
    ops[3]["layout_id"] = 9            # ids need not be continuous
    ops[2]["layout_id"] = 9            # two rows on one id = one position, two operations
    r = layout_from_bulletin(ops, target_per_hour=100)
    slots = r["operators"]
    assert [s["layout_id"] for s in slots] == [1, 2, 3, 9]
    assert [o["operation_name"] for o in slots[3]["operations"]] == ["Bag close", "Mark"]
    assert slots[3]["smv_load"] == pytest.approx(1.05) and r["bottleneck_position"] == 9
    assert [s["row"] for s in slots] == ["A", "A", "B", "B"]
    assert slots[0]["side"] == "input" and slots[-1]["side"] == "output"
    assert r["target_per_hour"] == 100 and r["manpower_used"] == 4
