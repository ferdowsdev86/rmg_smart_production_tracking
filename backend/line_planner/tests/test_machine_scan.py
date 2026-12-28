"""Unit tests for reading a scanned machine / IoT device code (no DB)."""

from line_planner import machine_scan as ms


def test_machine_list_qr_gives_the_list_row():
    assert ms.parse_code("SNLS JUKI DDL-8700, id:42") == ("library_id", 42)
    assert ms.parse_code("  Flat lock  , ID: 7 ") == ("library_id", 7)
    # a model number full of digits does not confuse it
    assert ms.parse_code("5TOL PEGASUS M900 310021, id:15") == ("library_id", 15)


def test_plain_machine_number():
    assert ms.parse_code("310021") == ("machine_no", 310021)
    assert ms.parse_code(" M310021 ") == ("machine_no", 310021)
    assert ms.parse_code("m-310021") == ("machine_no", 310021)
    assert ms.parse_code("MC 12") == ("machine_no", 12)


def test_other_text_is_not_a_machine_code():
    for code in ("", None, "hello", "https://example.com/x", "B1234-56-78", "3"):
        assert ms.parse_code(code) is None


def test_describe_says_line_and_type():
    level = lambda wanted, have: 1 if wanted == have else 0
    m = {"machine_no": "310021", "machine_type": "S/N", "line_no": 327}
    assert ms.describe(m, line_no="327", wanted_type="S/N", match_level=level) == {
        **m, "same_line": True, "type_match": True,
    }
    other = ms.describe(m, line_no=10, wanted_type="5TOL", match_level=level)
    assert other["same_line"] is False and other["type_match"] is False
    assert ms.describe(m, line_no=327, wanted_type="", match_level=level)["type_match"] is False
