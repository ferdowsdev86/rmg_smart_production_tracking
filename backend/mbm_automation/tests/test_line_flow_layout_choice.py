"""Line Flow: which saved layout a line is read by, when it runs two styles.

Saving a station's IoT device in one style's layout makes that layout the
one saved last. That must not decide which layout the line is shown with —
the other style's stations would lose their machines and processes."""

from mbm_automation.layout_choice import running_layout as _running_layout

STYLE_A, STYLE_B = 27, 31


def _candidates(*newest_first):
    """Saved layouts of the line as ``_layout_candidates`` lists them:
    the one saved last first."""
    names = {STYLE_A: "STYLE-A 100", STYLE_B: "STYLE-B 200"}
    return [{"obm_id": obm_id, "style_no": names[obm_id]} for obm_id in newest_first]


def test_a_save_in_either_style_does_not_change_the_lines_layout():
    running = ["STYLE-A 100", "STYLE-B 200"]        # oldest first: B came on the line last
    # a device was just saved in style A's layout ... or in style B's
    assert _running_layout(_candidates(STYLE_A, STYLE_B), running) == STYLE_B
    assert _running_layout(_candidates(STYLE_B, STYLE_A), running) == STYLE_B

    running = ["STYLE-B 200", "STYLE-A 100"]
    assert _running_layout(_candidates(STYLE_A, STYLE_B), running) == STYLE_A
    assert _running_layout(_candidates(STYLE_B, STYLE_A), running) == STYLE_A


def test_the_newest_running_style_without_a_layout_falls_back_to_the_one_before():
    assert _running_layout(_candidates(STYLE_A), ["STYLE-A 100", "STYLE-B 200"]) == STYLE_A


def test_only_a_running_style_gives_the_line_its_layout():
    assert _running_layout(_candidates(STYLE_A, STYLE_B), ["STYLE-C 300"]) is None
    assert _running_layout(_candidates(STYLE_A, STYLE_B), []) is None
    assert _running_layout(_candidates(STYLE_A, STYLE_B), [""]) is None
    assert _running_layout([], ["STYLE-A 100"]) is None


def test_one_running_style_takes_its_newest_saved_layout():
    two = [{"obm_id": 40, "style_no": "STYLE-A 100"}, {"obm_id": STYLE_A, "style_no": "STYLE-A 100"}]
    assert _running_layout(two, ["STYLE-A 100"]) == 40
