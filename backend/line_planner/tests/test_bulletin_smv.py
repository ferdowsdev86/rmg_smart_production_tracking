"""A typed SMV is stored with the bulletin row; a row that sends none keeps its own."""

import pytest

from line_planner.erp_bulletin import BulletinError, smv_change


def test_a_changed_smv_is_stored_with_its_hourly_target():
    assert smv_change({"smv": "0.45"}, 0.4) == (0.45, 133)
    assert smv_change({"smv": 0.38}, 0.4) == (0.38, 158)


def test_the_same_smv_leaves_the_row_alone():
    assert smv_change({"smv": "0.4"}, 0.4) is None
    assert smv_change({"smv": "0.40"}, "0.4000") is None


def test_a_row_sent_without_an_smv_keeps_its_own():
    # a screen opened before SMV could be typed sends none
    assert smv_change({"aml": "0.51"}, 0.4) is None


def test_a_blank_or_negative_smv_is_refused():
    with pytest.raises(BulletinError):
        smv_change({"smv": ""}, 0.4)
    with pytest.raises(BulletinError):
        smv_change({"smv": "abc"}, 0.4)
    with pytest.raises(BulletinError):
        smv_change({"smv": "-1"}, 0.4)


def test_a_zero_smv_has_no_hourly_target():
    assert smv_change({"smv": "0"}, 0.4) == (0.0, 0)
