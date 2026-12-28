"""Unit tests for "who scanned this part" (no DB)."""

from datetime import date, datetime

from mbm_automation import part_scanners as ps

HR = {
    "0001": {"operator_name": "RINA", "operator_designation": "OPERATOR",
             "operator_photo_url": "/hr/rina.jpg", "hr_associate_id": "24A1N"},
    "0002": {"operator_name": "—", "hr_associate_id": "", "hr_temp_id": "T9"},
}
PROC = {310001: {"station_no": 3, "names": ["FRONT POCKET JOIN"], "smv": 0.95}}


def build(stations, scans):
    return ps.build(
        stations, scans,
        hr_for_uid=HR.get,
        process_for=lambda mid, floor, line, day: PROC.get(mid),
    )


def st(mid, day=date(2026, 12, 28)):
    return {"machin_id": mid, "floor": 67, "line": 327, "date": day}


def test_one_card_per_machine_and_operator_in_scan_order():
    out = build(
        [st(310002), st(310001)],
        [
            (310002, "0002", datetime(2026, 12, 28, 14, 5)),
            (310001, "0001", datetime(2026, 12, 28, 8, 33)),
            (310001, "0001", datetime(2026, 12, 28, 9, 0)),   # re-scan
        ],
    )
    assert [(p["machin_id"], p["operator_id"]) for p in out] == [(310001, "0001"), (310002, "0002")]
    rina = out[0]
    assert rina["name"] == "RINA" and rina["card_no"] == "24A1N" and rina["photo_url"] == "/hr/rina.jpg"
    assert rina["time"] == "8:33 AM" and rina["scans"] == 2 and rina["date"] == "2026-12-28"
    assert rina["process"] == ["FRONT POCKET JOIN"] and rina["station_no"] == 3 and rina["smv"] == 0.95
    # no HR name: the card number stands in; no layout: no process
    assert out[1]["name"] == "Card 0002" and out[1]["card_no"] == "T9"
    assert out[1]["process"] == [] and out[1]["time"] == "2:05 PM"


def test_two_operators_on_the_same_machine_are_two_cards():
    out = build([st(310001)], [
        (310001, "0001", datetime(2026, 12, 28, 8, 0)),
        (310001, "0002", datetime(2026, 12, 28, 13, 0)),
    ])
    assert [p["operator_id"] for p in out] == ["0001", "0002"]


def test_station_without_a_known_card_keeps_the_machine():
    out = build([st(310001), st(310009)], [(310001, "", datetime(2026, 12, 28, 8, 0))])
    assert [(p["machin_id"], p["operator_id"], p["name"]) for p in out] == [
        (310001, None, None), (310009, None, None),
    ]
    assert out[0]["process"] == ["FRONT POCKET JOIN"] and out[0]["date"] == "2026-12-28"
    assert out[0]["scans"] == 0 and out[0]["time"] is None


def test_unknown_card_and_bad_rows():
    out = build([st(310001), {"machin_id": 0}, {"machin_id": "x"}],
                [(310001, "9999", datetime(2026, 12, 28, 8, 0)), (None, "0001", None)])
    assert len(out) == 1
    assert out[0]["name"] == "Card 9999" and out[0]["card_no"] == "9999" and out[0]["photo_url"] is None
