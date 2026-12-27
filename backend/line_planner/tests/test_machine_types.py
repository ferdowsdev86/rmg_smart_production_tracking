"""Machine type matching for "Assign machines" (pure, no DB needed)."""

from line_planner import machine_types as mt


def _m(no, mtype, line=1):
    return {"id": int(no), "machine_no": str(no), "machine_type": mtype, "line_no": line}


def _slot(n, mtype):
    return {"slot_no": n, "station_no": n, "machine_type": mtype}


def test_same_machine_under_different_names():
    for a, b in [
        ("S/N", "SNAL"), ("S/N", "SNLS"), ("S/N", "Single Needle Lock Stitch"),
        ("4TOL", "OL4T"), ("4TOL", "Over Lock 4 Thread"), ("B/T", "Bartack"),
        ("B/HOLE", "Button Hole"), ("D/N FB", "DNLS-F"), ("K/S", "Kansai Special"),
        ("FOA", "Feed of the Arm"), ("SNAP", "Snap Button"), ("f/lock", " Flat  Lock "),
    ]:
        assert mt.match_level(a, b) == mt.EXACT, (a, b)


def test_different_machines_do_not_match():
    for a, b in [("4TOL", "SNAL"), ("4TOL", "5TOL"), ("D/N FB", "D/N SB"), ("B/T", "B/HOLE"),
                 ("SNAP", "S/N"), ("S/N", ""), ("", "")]:
        assert mt.match_level(a, b) == mt.NONE, (a, b)


def test_family_without_variant_is_compatible():
    # the Machine List often says only "Over Lock" or "Double Needle Lock Stitch"
    assert mt.match_level("4TOL", "Over Lock") == mt.COMPATIBLE
    assert mt.match_level("D/N SB", "Double Needle Lock Stitch") == mt.COMPATIBLE


def test_unknown_names_match_only_themselves():
    assert mt.match_level("Pocket Welt X", "pocket-welt x") == mt.EXACT
    assert mt.match_level("Pocket Welt X", "S/N") == mt.NONE


def test_registered_alias():
    mt.register_aliases([("Pocket Setter Machine", "PSM"), ("Single Needle Lockstitch", "XX")])
    assert mt.match_level("PSM", "Pocket Setter Machine") == mt.EXACT
    # a name the table already knows keeps its meaning
    assert mt.match_level("S/N", "Single Needle Lockstitch") == mt.EXACT


def test_assign_matches_by_type_and_reports_shortage():
    slots = [_slot(1, "4TOL"), _slot(2, "S/N"), _slot(3, "S/N"), _slot(4, "HELPER"), _slot(5, "B/T")]
    mine = [_m(101, "SNAL"), _m(102, "SNAL"), _m(103, "SNAL")]
    out = mt.assign(slots, mine)
    got = {s["slot_no"]: s for s in out["stations"]}
    assert got[1]["machine_no"] is None and got[1]["machine_missing"]
    assert got[2]["machine_no"] == "101" and got[3]["machine_no"] == "102"
    assert got[2]["type_match"] == "exact" and got[2]["machine_actual_type"] == "SNAL"
    assert got[4]["machine_no"] is None and not got[4]["machine_missing"]      # helper: no machine
    assert out["summary"] == {
        "positions": 5, "assigned": 2, "borrowed": 0, "no_machine_needed": 1, "unassigned": 2,
        "short": [{"machine_type": "4TOL", "count": 1}, {"machine_type": "B/T", "count": 1}],
    }


def test_exact_match_is_not_spent_on_a_rough_fit():
    # the only 4-thread overlock must go to the 4TOL position, not the 5TOL one
    slots = [_slot(1, "5TOL"), _slot(2, "4TOL")]
    mine = [_m(1, "Over Lock 4 Thread"), _m(2, "Over Lock")]
    got = {s["slot_no"]: s for s in mt.assign(slots, mine)["stations"]}
    assert got[2]["machine_no"] == "1" and got[2]["type_match"] == "exact"
    assert got[1]["machine_no"] == "2" and got[1]["type_match"] == "compatible"


def test_borrows_from_another_line_and_never_reuses_a_machine():
    slots = [_slot(1, "S/N"), _slot(2, "S/N"), _slot(3, "S/N")]
    out = mt.assign(slots, [_m(1, "SNAL"), _m(1, "SNAL")], [_m(9, "SNLS", line=7)])
    nos = [s["machine_no"] for s in out["stations"]]
    assert nos == ["1", "9", None]            # duplicate row for machine 1 is used once
    assert out["transfers"] == [{"station_no": 2, "slot_no": 2, "machine_no": "9", "from_line": 7}]
    assert out["summary"]["borrowed"] == 1 and out["summary"]["unassigned"] == 1


def test_availability():
    machines = [_m(1, "SNAL"), _m(2, "Over Lock"), _m(3, "OL4T")]
    assert mt.availability(["S/N", "4TOL", "5TOL", "IRON", "B/T"], machines) == {
        "S/N": 1, "4TOL": 2, "5TOL": 1, "IRON": None, "B/T": 0,
    }
