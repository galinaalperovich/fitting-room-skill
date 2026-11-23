from fittingroom.adapters.base import Call, Trace
from fittingroom.score import score


def tr(calls, term="completed"):
    return Trace(calls=[Call(*c) for c in calls], termination=term)


REQ = {"kind": "skill", "accept": ["skill:a", "skill:a2"]}


def test_accepted_alternative_counts():
    assert score(tr([("skill", "a2", 0, 3)]), REQ, ["skill:a", "skill:a2"])["selected"]


def test_miss_class_order():
    assert score(tr([("skill", "b", 0, 2), ("tool", "s.t", 1, 3)]), REQ, [])["miss_class"] == "other_skill"
    assert score(tr([("tool", "s.t", 0, 2)]), REQ, [])["miss_class"] == "other_tool"
    assert score(tr([("builtin", "Glob", 0, 2)], "turn_limit"), REQ, [])["miss_class"] == "turn_limit_no_component"
    assert score(tr([("discovery", "ToolSearch", 0, 2)]), REQ, [])["miss_class"] == "builtin_only"
    assert score(tr([]), REQ, [])["miss_class"] == "no_tool_call"


def test_first_batch_is_first_component_step():
    sc = score(tr([("builtin", "Read", 0, 2), ("skill", "b", 1, 4), ("skill", "a", 2, 6)]), REQ, ["skill:a", "skill:b"])
    assert sc["selected"] and not sc["first_batch_target"] and sc["first_batch"] == ["skill:b"] and sc["evidence_lines"] == [6]


def test_negative_control():
    neg = {"kind": "negative", "accept": []}
    assert score(tr([("builtin", "Read", 0, 2)]), neg, ["skill:a"])["correct_negative"]
    sc = score(tr([("skill", "a", 0, 2)]), neg, ["skill:a"])
    assert sc["correct_negative"] is False and sc["selected"] is False
