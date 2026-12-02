"""投影纯函数：diff 不修改输入，且行为稳定（docs/17 U10）。"""
import copy

from isacsim.trace.common import _diff_rows, _diff_struct


def test_diff_rows_is_pure_and_thresholded():
    prev = [{"id": "v1", "x": 10.0, "flags": []},
            {"id": "v2", "x": 20.0, "flags": ["a"]}]
    rows = [{"id": "v1", "x": 10.1, "flags": []},
            {"id": "v3", "x": 30.0, "flags": []}]
    prev_before, rows_before = copy.deepcopy(prev), copy.deepcopy(rows)

    out = _diff_rows(prev, rows, "id")

    assert prev == prev_before and rows == rows_before
    assert out["added"] == ["v3"]
    assert out["removed"] == ["v2"]
    assert out["changed"] == []  # 0.1 < 0.2 阈值，不算变化


def test_diff_struct_is_pure_and_reports_fields():
    prev = {"state": "ok", "load": 0.2}
    cur = {"state": "warn", "load": 0.2, "extra": 1}
    prev_before, cur_before = copy.deepcopy(prev), copy.deepcopy(cur)

    out = _diff_struct(prev, cur)

    assert prev == prev_before and cur == cur_before
    assert out["added"] == ["extra"]
    assert out["removed"] == []
    assert out["changed"] == [{"key": "state", "before": "ok", "after": "warn"}]
    assert _diff_struct(None, cur)["added"] == []
