"""Every station gets a person of the line: the best-skilled first, then the rest by priority."""

import random

from line_planner.skill_pick import pick


def _row(key, operation_id, layout_id="", employee_id=None, name="", machine=""):
    return {"key": key, "operation_id": operation_id, "layout_id": layout_id, "employee_id": employee_id,
            "operation_name": name, "machine_name": machine}


def _skill(operation_id, efficiency, earn_point=0, name="", machine=""):
    return {"operation_id": operation_id, "efficiency": efficiency, "earn_point": earn_point,
            "operation_name": name, "machine_type": machine}


def _person(employee_id, *skills, average=0):
    return {"employee_id": employee_id, "average": average, "skills": list(skills)}


def _by_key(result):
    return {p["key"]: p["employee_id"] for p in result["picks"]}


def test_the_best_skilled_person_takes_the_operation():
    people = [_person("E1", _skill(10, 60)), _person("E2", _skill(10, 85)), _person("E3", _skill(10, 70))]
    out = pick([_row("a", 10, 1)], people)
    assert _by_key(out) == {"a": "E2"}
    assert out["picks"][0]["basis"] == "exact" and out["picks"][0]["efficiency"] == 85


def test_one_person_takes_one_station_only():
    people = [_person("E1", _skill(10, 90), _skill(20, 80)), _person("E2", _skill(10, 60)), _person("E3", _skill(20, 50))]
    out = pick([_row("a", 10, 1), _row("b", 20, 2)], people)
    # E1 is best at both; they go where they are strongest, the other station takes the next
    assert _by_key(out) == {"a": "E1", "b": "E3"}


def test_every_station_gets_a_person_while_the_line_has_people():
    # the bulletin's own operations are graded for one person only — as on a real line
    rows = [_row(f"r{i}", 100 + i, i, name=f"Operation {i}", machine="S/N") for i in range(1, 45)]
    people = [_person("E1", _skill(101, 80))] + [_person(f"P{i}") for i in range(60)]
    out = pick(rows, people)
    assert len(out["picks"]) == 44 and out["unfilled"] == 0
    assert _by_key(out)["r1"] == "E1"
    assert len({p["employee_id"] for p in out["picks"]}) == 44
    assert out["by_basis"] == {"exact": 1, "list": 43}


def test_the_order_of_priority_is_exact_then_similar_then_machine_then_the_list():
    rows = [
        _row("exact", 10, 1, name="Join back rise by overlock", machine="4TOL"),
        _row("similar", 20, 2, name="Serge front pocket round", machine="4TOL"),
        _row("machine", 30, 3, name="Bartack loop", machine="BTK"),
        _row("list", 40, 4, name="Thread trimming", machine="HELPER"),
    ]
    people = [
        _person("EX", _skill(10, 50)),
        _person("SI", _skill(77, 90, name="Front pocket serge", machine="S/N")),
        _person("MC", _skill(88, 90, name="Waist belt", machine="BTK")),
        _person("LI", _skill(99, 90, name="Collar", machine="KANSAI"), average=70),
        _person("UN"),
    ]
    out = pick(rows, people, random.Random(1))
    assert _by_key(out) == {"exact": "EX", "similar": "SI", "machine": "MC", "list": "LI"}
    assert {p["key"]: p["basis"] for p in out["picks"]} == {
        "exact": "exact", "similar": "similar", "machine": "machine", "list": "list"}


def test_a_graded_person_goes_before_one_the_matrix_does_not_grade():
    people = [_person("UN"), _person("LOW", _skill(99, 10), average=30), _person("HIGH", _skill(98, 10), average=75)]
    assert _by_key(pick([_row("a", 10, 1)], people)) == {"a": "HIGH"}
    assert _by_key(pick([_row("a", 10, 1), _row("b", 11, 2), _row("c", 12, 3)], people, random.Random(3))).keys() == {"a", "b", "c"}


def test_rows_of_one_layout_id_share_a_person():
    people = [_person("E1", _skill(10, 70)), _person("E2", _skill(20, 90))]
    assert _by_key(pick([_row("a", 10, 5), _row("b", 20, 5)], people)) == {"a": "E2", "b": "E2"}


def test_a_row_that_has_an_employee_keeps_them_and_they_are_not_used_again():
    people = [_person("E1", _skill(10, 90)), _person("E2", _skill(10, 40))]
    out = pick([_row("a", 10, 1, "E1"), _row("b", 10, 2)], people)
    assert _by_key(out) == {"b": "E2"}
    assert out["kept"] == 1


def test_a_free_row_of_a_station_with_a_person_takes_that_person():
    out = pick([_row("a", 10, 3, "E9"), _row("b", 20, 3)], [_person("E1", _skill(20, 90))])
    assert _by_key(out) == {"b": "E9"}


def test_a_line_out_of_people_leaves_the_rest_empty():
    out = pick([_row("a", 10, 1), _row("b", 99, 2)], [_person("E1", _skill(10, 70))])
    assert _by_key(out) == {"a": "E1"}
    assert out["unfilled"] == 1


def test_equal_skill_is_settled_by_chance():
    people = [_person("E1", _skill(10, 80)), _person("E2", _skill(10, 80)), _person("E3", _skill(10, 80))]
    seen = {_by_key(pick([_row("a", 10, 1)], people, random.Random(seed)))["a"] for seed in range(40)}
    assert seen == {"E1", "E2", "E3"}


def test_a_higher_earn_point_wins_at_equal_efficiency():
    people = [_person("E1", _skill(10, 80, 3)), _person("E2", _skill(10, 80, 5))]
    for seed in range(10):
        assert _by_key(pick([_row("a", 10, 1)], people, random.Random(seed))) == {"a": "E2"}


# ------------------------------------------------- the people read for a line

def test_the_lines_people_are_read_with_their_newest_sheet(monkeypatch):
    from line_planner import erp_bulletin

    hr = [
        {"associate_id": "E1", "temp_id": "T1", "as_name": "Rina"},
        {"associate_id": "E2", "temp_id": "", "as_name": "Mitu"},
        {"associate_id": "E3", "temp_id": None, "as_name": "Shila"},
    ]
    masters = [
        {"id": 5, "employee_id": "E1", "temp_id": None, "average_efficiency": "95"},
        {"id": 9, "employee_id": "", "temp_id": "T1", "average_efficiency": "70"},   # E1's newer sheet
        {"id": 7, "employee_id": "E2", "temp_id": None, "average_efficiency": "80"},
    ]
    details = [
        {"master_id": 9, "operation_id": 10, "operation_name": "Back rise", "machine_type": "4tol",
         "efficiency_level": "70", "earn_point": 2},
        {"master_id": 7, "operation_id": 10, "operation_name": "Back rise", "machine_type": "4TOL",
         "efficiency_level": "80", "earn_point": 0},
    ]
    asked = []

    def rows(sql, params):
        asked.append((sql, list(params)))
        if "hr_as_basic_info" in sql:
            return hr
        return masters if "skill_matrix_details" not in sql else details

    monkeypatch.setattr(erp_bulletin, "_rows", rows)
    people = {p["employee_id"]: p for p in erp_bulletin.line_people(3, 12)}

    assert set(people) == {"E1", "E2", "E3"}
    assert people["E1"]["employee_name"] == "Rina" and people["E1"]["average"] == 70.0
    assert [(s["operation_id"], s["efficiency"], s["machine_type"]) for s in people["E1"]["skills"]] == [(10, 70.0, "4TOL")]
    assert people["E3"]["skills"] == []
    for sql, params in asked:                       # one mark per value given
        assert sql.count("%s") == len(params)
    assert sorted(asked[2][1]) == [7, 9]            # only the newest sheets are read
    assert pick([_row("a", 10, 1)], list(people.values()))["picks"][0]["employee_id"] == "E2"


def test_no_line_reads_nothing(monkeypatch):
    from line_planner import erp_bulletin

    monkeypatch.setattr(erp_bulletin, "_rows", lambda *a: (_ for _ in ()).throw(AssertionError("no query")))
    assert erp_bulletin.line_people(3, None) == []
