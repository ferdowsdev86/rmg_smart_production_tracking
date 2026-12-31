"""The best-skilled employee is set on each station; equal skill is settled by chance."""

import random

from line_planner.skill_pick import pick


def _row(key, operation_id, layout_id="", employee_id=None):
    return {"key": key, "operation_id": operation_id, "layout_id": layout_id, "employee_id": employee_id}


def _skill(employee_id, efficiency, earn_point=0):
    return {"employee_id": employee_id, "efficiency": efficiency, "earn_point": earn_point}


def _by_key(result):
    return {p["key"]: p["employee_id"] for p in result["picks"]}


def test_the_best_skilled_person_takes_the_operation():
    out = pick([_row("a", 10, 1)], {10: [_skill("E1", 60), _skill("E2", 85), _skill("E3", 70)]})
    assert _by_key(out) == {"a": "E2"}
    assert out["picks"][0]["efficiency"] == 85


def test_one_person_takes_one_station_only():
    skills = {10: [_skill("E1", 90), _skill("E2", 60)], 20: [_skill("E1", 80), _skill("E3", 50)]}
    out = pick([_row("a", 10, 1), _row("b", 20, 2)], skills)
    # E1 is best at both; they go where they are strongest, the other station takes the next
    assert _by_key(out) == {"a": "E1", "b": "E3"}


def test_rows_of_one_layout_id_share_a_person():
    skills = {10: [_skill("E1", 70)], 20: [_skill("E2", 90)]}
    out = pick([_row("a", 10, 5), _row("b", 20, 5)], skills)
    assert _by_key(out) == {"a": "E2", "b": "E2"}


def test_a_row_that_has_an_employee_keeps_them_and_they_are_not_used_again():
    skills = {10: [_skill("E1", 90), _skill("E2", 40)]}
    out = pick([_row("a", 10, 1, "E1"), _row("b", 10, 2)], skills)
    assert _by_key(out) == {"b": "E2"}
    assert out["kept"] == 1


def test_a_free_row_of_a_station_with_a_person_takes_that_person():
    out = pick([_row("a", 10, 3, "E9"), _row("b", 20, 3)], {20: [_skill("E1", 90)]})
    assert _by_key(out) == {"b": "E9"}


def test_nobody_graded_leaves_the_row_empty():
    out = pick([_row("a", 10, 1), _row("b", 99, 2)], {10: [_skill("E1", 70)]})
    assert _by_key(out) == {"a": "E1"}
    assert out["unskilled"] == 1


def test_equal_skill_is_settled_by_chance():
    skills = {10: [_skill("E1", 80), _skill("E2", 80), _skill("E3", 80)]}
    seen = {_by_key(pick([_row("a", 10, 1)], skills, random.Random(seed)))["a"] for seed in range(40)}
    assert seen == {"E1", "E2", "E3"}


def test_a_higher_earn_point_wins_at_equal_efficiency():
    skills = {10: [_skill("E1", 80, 3), _skill("E2", 80, 5)]}
    for seed in range(10):
        assert _by_key(pick([_row("a", 10, 1)], skills, random.Random(seed))) == {"a": "E2"}


# ------------------------------------------------- the grades read for a line

def test_grades_are_read_for_the_lines_people_by_their_newest_sheet(monkeypatch):
    from line_planner import erp_bulletin

    people = [
        {"associate_id": "E1", "temp_id": "T1", "as_name": "Rina"},
        {"associate_id": "E2", "temp_id": "", "as_name": "Mitu"},
    ]
    grades = [
        # E1 has an older sheet (master 5) and a newer one (master 9)
        {"master_id": 5, "employee_id": "E1", "temp_id": None, "operation_id": 10, "efficiency_level": "95", "earn_point": 1},
        {"master_id": 9, "employee_id": "E1", "temp_id": None, "operation_id": 10, "efficiency_level": "70", "earn_point": 2},
        # graded under the temporary id only
        {"master_id": 9, "employee_id": "", "temp_id": "T1", "operation_id": 20, "efficiency_level": "60", "earn_point": 0},
        {"master_id": 7, "employee_id": "E2", "temp_id": None, "operation_id": 10, "efficiency_level": "80", "earn_point": 0},
        # somebody who is not on the line
        {"master_id": 8, "employee_id": "E7", "temp_id": None, "operation_id": 10, "efficiency_level": "99", "earn_point": 0},
    ]
    asked = []

    def rows(sql, params):
        asked.append((sql, list(params)))
        return people if "hr_as_basic_info" in sql else grades

    monkeypatch.setattr(erp_bulletin, "_rows", rows)
    skills, names = erp_bulletin.line_skills(3, 12, [10, 20, 10, None])

    assert names == {"E1": "Rina", "E2": "Mitu"}
    assert sorted((s["employee_id"], s["efficiency"]) for s in skills[10]) == [("E1", 70.0), ("E2", 80.0)]
    assert [(s["employee_id"], s["efficiency"]) for s in skills[20]] == [("E1", 60.0)]
    # the query has one mark per value it is given
    sql, params = asked[1]
    assert sql.count("%s") == len(params)
    assert pick([_row("a", 10, 1)], skills) ["picks"][0]["employee_id"] == "E2"


def test_no_line_or_no_operation_reads_nothing(monkeypatch):
    from line_planner import erp_bulletin

    monkeypatch.setattr(erp_bulletin, "_rows", lambda *a: (_ for _ in ()).throw(AssertionError("no query")))
    assert erp_bulletin.line_skills(3, None, [10]) == ({}, {})
    assert erp_bulletin.line_skills(3, 12, []) == ({}, {})
