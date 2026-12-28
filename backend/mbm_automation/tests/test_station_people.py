"""Unit tests for assigned / working people per layout station (no DB)."""

from mbm_automation import station_people as sp

PLAN = {
    "floor": 67, "line": 327, "obm_id": 24, "style": "STYLE A",
    "stations": [
        {"slot_no": 1, "station_no": 1, "machine_no": None, "machine_type": "5TOL",
         "operations": [{"id": 101, "operation_id": 11, "name": "Back rise join", "smv": 0.45}]},
        {"slot_no": 3, "station_no": 3, "machine_no": 310001, "machine_type": "S/N",
         "operations": [{"id": 103, "operation_id": 13, "name": "Front pocket join", "smv": 0.95}]},
        {"slot_no": 7, "station_no": 7, "machine_no": 310005, "machine_type": "S/N",
         "operations": [{"id": 107, "operation_id": 17, "name": "Side seam", "smv": 0.6}]},
    ],
}
ROWS = {24: {101: "E-BACK", 103: "E-POCKET", 107: "E-SIDE"}}

HR = {  # uid (card punched on the machine) → HR profile
    "rfid-1": {"hr_associate_id": "E-POCKET", "operator_name": "Rakib", "operator_photo_url": "/assets/p1.jpg"},
    "rfid-2": {"hr_associate_id": "E-OTHER", "operator_name": "Mina"},
    "rfid-3": {"hr_associate_id": "E-BACK", "operator_name": "Safura"},
}
BY_ASSOC = {v["hr_associate_id"]: v for v in HR.values()}
BY_ASSOC["E-SIDE"] = {"hr_associate_id": "E-SIDE", "operator_name": "Shopna", "operator_designation": "OPERATOR"}

# skill matrix: operation ids each employee is graded on
SKILLS = {"E-POCKET": {13}, "E-OTHER": {99}, "E-BACK": {11}}


def _profile(assoc, _temp=None):
    return {"ops": SKILLS[assoc], "avg_efficiency": 70} if assoc in SKILLS else None


def _match(profile, ops, _mc=None):
    if not profile:
        return {"level": None, "reason": "ungraded", "assigned_skill": None, "top_skill": None}
    if any(o["operation_id"] in profile["ops"] for o in ops):
        return {"level": "yellow", "reason": "has", "top_skill": None,
                "assigned_skill": {"operation_name": ops[0]["operation_name"], "efficiency": 85}}
    return {"level": "red", "reason": "none", "assigned_skill": None, "top_skill": None}


def _row(uid, name):
    return {"operator_id": uid, "name": name, "designation": "OPERATOR", "in_time": "7:58 AM",
            "out_time": "—", "still_in": True, "working_display": "8h 02m", "actual_display": "7h 02m"}


def _build(staff):
    return sp.build(
        plans=[PLAN], row_employees=ROWS, staff=staff,
        hr_for_uid=HR.get, hr_for_associate=BY_ASSOC.get,
        skill_profile=_profile, match=_match,
    )


def test_assigned_person_works_on_their_station():
    out = _build({"310001": [_row("rfid-1", "Rakib")]})
    st = out["stations"]["67-327-3"]
    assert st["assigned"]["card_no"] == "E-POCKET" and st["assigned"]["name"] == "Rakib"
    assert st["assigned"]["skill"]["label"] == "Skilled" and st["assigned"]["skill"]["has_skill"] is True
    assert st["assigned"]["present"] is True and st["assigned"]["at_machines"] == []
    [w] = st["working"]
    assert w["is_assigned"] is True          # same person: shown once by the UI
    assert w["card_no"] == "E-POCKET" and w["photo_url"] == "/assets/p1.jpg"
    assert w["in_time"] == "7:58 AM" and w["skill"]["efficiency"] == 85


def test_someone_else_works_on_the_station():
    out = _build({"310001": [_row("rfid-2", "Mina")]})
    st = out["stations"]["67-327-3"]
    assert st["assigned"]["present"] is False            # the assigned person did not punch
    [w] = st["working"]
    assert w["is_assigned"] is False and w["name"] == "Mina"
    assert w["skill"]["label"] == "No skill" and w["skill"]["has_skill"] is False


def test_assigned_person_not_graded_and_station_without_punch():
    st = _build({})["stations"]["67-327-7"]
    assert st["working"] == []
    assert st["assigned"]["name"] == "Shopna"
    assert st["assigned"]["skill"]["label"] == "Not graded" and st["assigned"]["skill"]["level"] is None


def test_assigned_person_found_on_a_machine_outside_the_layout():
    out = _build({"310026": [_row("rfid-3", "Safura")], "310030": [_row("rfid-2", "Mina")]})
    # station 1 has no machine, but its assigned person punched on M310026
    st = out["stations"]["67-327-1"]
    assert st["assigned"]["present"] is True and st["assigned"]["at_machines"] == [310026]
    [w] = out["machines"]["310026"]
    assert w["assigned_station"] == 1 and w["assigned_process"] == "Back rise join"
    assert w["skill"]["label"] == "Skilled"
    # a person the bulletin assigns nowhere: no station to judge the skill against
    [x] = out["machines"]["310030"]
    assert x["assigned_station"] is None and x["skill"] is None
    # machines placed in the layout are not repeated in the per-machine list
    assert "310001" not in out["machines"]


# ---- an operator's own output on a machine (from their scans) --------------

def test_operator_pieces_by_hour():
    from datetime import datetime

    qty = {"B1": 20, "B2": 31, "B3": 40}
    scans = [
        (datetime(2026, 12, 28, 8, 5), ""),        # login punch, no bundle
        (datetime(2026, 12, 28, 8, 20), "B1"),
        (datetime(2026, 12, 28, 8, 50), "B2"),
        (datetime(2026, 12, 28, 10, 10), "B3"),
        (datetime(2026, 12, 28, 12, 9), "0"),      # logout punch
    ]
    total, by_hour = sp.operator_pieces(scans, lambda b: qty.get(b, 0))
    assert total == 91
    assert by_hour == {"8": 51, "10": 40}
    assert sp.operator_pieces([], qty.get) == (0, {})
