"""trace 存储原语：版本号/增量选择/事件环（docs/17 §U10 第一步）。"""
from __future__ import annotations

from isacsim.trace.store import EventRing, FrameStore, TargetStore


def test_target_store_versions_and_order():
    store = TargetStore()
    assert store.add("b", {"id": "b", "order": 2})
    assert store.add("a", {"id": "a", "order": 1})
    assert not store.add("a", {"id": "a", "order": 1})
    assert store.rev == 2
    assert [t["id"] for t in store.as_list()] == ["a", "b"]
    # 返回值是深拷贝，调用方修改不污染 store
    store.as_list()[0]["id"] = "x"
    assert store["a"]["id"] == "a"


def test_frame_store_changed_only_returns_unseen_revisions():
    store = FrameStore()
    store.put("a", {"target_id": "a"})
    store.put("b", {"target_id": "b"})
    assert sorted(store.changed({})) == ["a", "b"]
    sent = dict(store.rev)
    assert store.changed(sent) == []
    store.put("a", {"target_id": "a", "seq": 2})
    assert store.changed(sent) == ["a"]
    assert store.changed_revs(["a"])["a"] == store.rev["a"]


def test_event_ring_is_bounded_and_seq_filtered():
    ring = EventRing(maxlen=3)
    for i in range(1, 6):
        ring.append({"seq": i, "kind": "x"})
    assert [e["seq"] for e in ring] == [3, 4, 5]
    assert [e["seq"] for e in ring.newer_than(3)] == [4, 5]
    assert [e["seq"] for e in ring.newer_than(0, limit=2)] == [4, 5]
