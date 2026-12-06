"""Text lines with positions (from the screen helper) become readable text: panes, indentation, line numbers."""
from secondchair.layout import lines_to_text


def line(t, x, y, w=None, h=0.02, c=0.9):
    return {"t": t, "x": x, "y": y, "w": w if w is not None else 0.01 * len(t), "h": h, "c": c}


def test_two_panes_are_read_left_to_right_each_top_to_bottom():
    lines = [
        line("Given an array of integers", 0.02, 0.10), line("return the two indices.", 0.02, 0.13),
        line("def two_sum(nums, target):", 0.52, 0.10), line("    seen = {}", 0.52, 0.13),
    ]
    # the code pane lines are drawn with their own indentation already in x
    lines[3] = line("seen = {}", 0.56, 0.13)
    text = lines_to_text(lines)
    left, right = text.split("\n\n")
    assert left == "Given an array of integers\nreturn the two indices."
    assert right == "def two_sum(nums, target):\n    seen = {}"


def test_indentation_is_kept_in_characters():
    lines = [line("for n in nums:", 0.50, 0.10), line("if n in seen:", 0.54, 0.13), line("return n", 0.58, 0.16)]
    assert lines_to_text(lines).splitlines() == ["for n in nums:", "    if n in seen:", "        return n"]


def test_a_line_split_by_the_recognizer_is_joined():
    lines = [line("x", 0.50, 0.10, w=0.01), line("= 5", 0.53, 0.101, w=0.03), line("y = 6", 0.50, 0.14, w=0.05)]
    assert lines_to_text(lines).splitlines()[0] == "x  = 5"


def test_line_number_gutter_is_dropped():
    lines = []
    for i, code in enumerate(["import os", "def f():", "    pass", "f()"]):
        y = 0.1 + 0.03 * i
        lines += [line(str(i + 1), 0.50, y, w=0.01), line(code.strip(), 0.54 + (0.04 if code.startswith(" ") else 0), y)]
    text = lines_to_text(lines)
    assert "1" not in text.split() and "import os" in text and "pass" in text


def test_low_confidence_and_empty_input():
    assert lines_to_text([]) == ""
    assert lines_to_text([line("noise", 0.1, 0.1, c=0.1)], min_confidence=0.3) == ""
