"""把低空运行目录导出为跨层窗口数据集（P0 JSONL，P1 Parquet）。

只读 ``run`` 目录：``state.snapshot`` + ``truth/events.jsonl``；不读检测器
内部状态，也不把真值写进特征。每个窗口一行，标签来自 truth 的时间区间。
"""
from __future__ import annotations

import gzip
import json
import math
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ... import GENERATOR_VERSION, T0_NS


def _open(path: Path):
    return gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else path.open(encoding="utf-8")


def _iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    if not path.exists():
        return
    with _open(path) as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _flatten(d: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in d.items():
        key = f"{prefix}{k}" if not prefix else f"{prefix}_{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key))
        elif isinstance(v, (int, float, bool)) or v is None:
            out[key] = v
        elif isinstance(v, str):
            out[f"{key}__str"] = v
    return out


def _slope(ts: list[float], ys: list[float]) -> float:
    n = len(ts)
    if n < 2:
        return 0.0
    mt = sum(ts) / n
    my = sum(ys) / n
    den = sum((t - mt) ** 2 for t in ts)
    if den <= 1e-12:
        return 0.0
    return sum((t - mt) * (y - my) for t, y in zip(ts, ys)) / den


@dataclass
class WindowRow:
    entity: str
    window_start: float
    window_end: float
    features: dict[str, float | None] = field(default_factory=dict)
    categories: dict[str, str] = field(default_factory=dict)
    label: int = 0
    campaigns: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.entity,
            "window_start": round(self.window_start, 3),
            "window_end": round(self.window_end, 3),
            "features": {k: (None if v is None else round(v, 5))
                         for k, v in self.features.items()},
            "categories": self.categories,
            "label": self.label,
            "campaigns": self.campaigns,
        }


def build_windows(run_dir: str | Path, window_s: float = 5.0) -> list[WindowRow]:
    run = Path(run_dir)
    rows = list(_iter_jsonl(run / "state.snapshot.jsonl"))
    truths = list(_iter_jsonl(run / "truth" / "events.jsonl"))
    if not rows:
        return []
    grouped: dict[str, list[tuple[float, dict[str, Any]]]] = defaultdict(list)
    for rec in rows:
        t = (int(rec["ts_ns"]) - T0_NS) / 1e9
        p = rec.get("payload", {})
        grouped[p.get("entity", rec.get("entity", "?"))].append((t, _flatten(p)))

    # truth 只用于标签：实体必须出现在 nodes 中（uav:*）。
    truth_rows = []
    for ev in truths:
        nodes = set(ev.get("nodes") or [])
        truth_rows.append((nodes, float(ev.get("t0", 0.0)),
                           float(ev.get("t1", 0.0)), str(ev.get("campaign", "?"))))

    out: list[WindowRow] = []
    for entity, items in sorted(grouped.items()):
        items.sort(key=lambda x: x[0])
        t_min, t_max = items[0][0], items[-1][0]
        start = math.floor(t_min / window_s) * window_s
        while start <= t_max + 1e-9:
            end = start + window_s
            bucket = [x for x in items if start <= x[0] < end]
            if bucket:
                feature_names = sorted({k for _, f in bucket for k in f
                                        if isinstance(f[k], (int, float, bool))})
                feats: dict[str, float | None] = {}
                for key in feature_names:
                    vals = [float(f[key]) for _, f in bucket if isinstance(f.get(key), (int, float, bool))]
                    miss = sum(1 for _, f in bucket if f.get(key) is None)
                    if not vals:
                        feats[key] = None
                        continue
                    ts = [t for t, f in bucket if isinstance(f.get(key), (int, float, bool))]
                    feats[f"{key}_mean"] = sum(vals) / len(vals)
                    feats[f"{key}_min"] = min(vals)
                    feats[f"{key}_max"] = max(vals)
                    feats[f"{key}_slope"] = _slope(ts, vals)
                    feats[f"{key}_missing_rate"] = miss / max(1, len(bucket))
                cats: dict[str, str] = {}
                for _, f in bucket:
                    for k, v in f.items():
                        if k.endswith("__str"):
                            cats[k[:-5]] = v
                label, camps = 0, []
                for nodes, t0, t1, camp in truth_rows:
                    if entity in nodes and not (t1 < start or t0 >= end):
                        label = 1
                        if camp not in camps:
                            camps.append(camp)
                out.append(WindowRow(entity=entity, window_start=start, window_end=end,
                                     features=feats, categories=cats,
                                     label=label, campaigns=camps))
            start += window_s
    return out


def export_lowalt(run_dir: str | Path, out_dir: str | Path, *,
                  window_s: float = 5.0, fmt: str = "jsonl") -> dict[str, Any]:
    rows = build_windows(run_dir, window_s)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if fmt == "jsonl":
        path = out / "windows.jsonl"
        with path.open("w", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row.to_dict(), ensure_ascii=False) + "\n")
    elif fmt == "parquet":
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("fmt=parquet 需要 pyarrow") from exc
        table = pa.Table.from_pylist([row.to_dict() for row in rows])
        path = out / "windows.parquet"
        pq.write_table(table, path)
    else:
        raise ValueError("fmt 必须是 jsonl/parquet")

    feature_names = sorted({k for r in rows for k in r.features})
    manifest = {
        "schema": "isacsim.lowalt.dataset/1",
        "source_run": str(run_dir),
        "window_s": window_s,
        "rows": len(rows),
        "label_ratio": round(sum(r.label for r in rows) / max(1, len(rows)), 4),
        "feature_names": feature_names,
        "label_source": "truth/events.jsonl",
        "generator_version": GENERATOR_VERSION,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    return {"out": str(out), "rows": len(rows), "features": len(feature_names),
            "label_ratio": manifest["label_ratio"]}


def export_graph(run_dir: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """导出最近一帧 graph.snapshot 的节点特征/边索引（NPZ）。"""
    run = Path(run_dir)
    last = None
    for rec in _iter_jsonl(run / "graph.snapshot.jsonl"):
        last = rec
    if last is None:
        raise RuntimeError("运行目录没有 graph.snapshot.jsonl")
    payload = last.get("payload", {})
    nodes = payload.get("nodes") or []
    edges = payload.get("edges") or []
    node_ids = [str(n.get("id", "")) for n in nodes]
    index = {nid: i for i, nid in enumerate(node_ids)}
    kinds = sorted({str(n.get("kind", "?")) for n in nodes})
    layers = sorted({str(n.get("layer", "?")) for n in nodes})
    edge_types = sorted({str(e.get("kind", "?")) for e in edges})
    node_x = []
    for n in nodes:
        node_x.append([
            float(n.get("x", 0.0)), float(n.get("y", 0.0)), float(n.get("z", 0.0)),
            float(kinds.index(str(n.get("kind", "?")))),
            float(layers.index(str(n.get("layer", "?")))),
        ])
    edge_index = [[], []]
    edge_type = []
    edge_w = []
    for e in edges:
        src, dst = index.get(str(e.get("src", ""))), index.get(str(e.get("dst", "")))
        if src is None or dst is None:
            continue
        edge_index[0].append(src)
        edge_index[1].append(dst)
        edge_type.append(edge_types.index(str(e.get("kind", "?"))))
        edge_w.append(float(e.get("w", 1.0)))
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("图导出需要 numpy") from exc
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "graph.npz",
        node_ids=np.array(node_ids, dtype=object),
        node_x=np.asarray(node_x, dtype=np.float32).reshape(len(node_ids), 5),
        edge_index=np.asarray(edge_index, dtype=np.int64).reshape(2, len(edge_type)),
        edge_type=np.asarray(edge_type, dtype=np.int64),
        edge_weight=np.asarray(edge_w, dtype=np.float32),
    )
    manifest = {
        "schema": "isacsim.lowalt.graph/1",
        "source_run": str(run_dir),
        "t": payload.get("t"),
        "nodes": len(node_ids), "edges": len(edge_type),
        "node_kinds": kinds, "node_layers": layers, "edge_kinds": edge_types,
        "node_feature": ["x", "y", "z", "kind_id", "layer_id"],
        "generator_version": GENERATOR_VERSION,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    return {"out": str(out), "nodes": len(node_ids), "edges": len(edge_type)}


def export_graph_sequence(run_dir: str | Path, out_dir: str | Path,
                          max_frames: int | None = None) -> dict[str, Any]:
    """导出时序图张量：node_x[T,N,5]、edge_index[T,2,E]、mask。"""
    import numpy as np

    frames = []
    for rec in _iter_jsonl(Path(run_dir) / "graph.snapshot.jsonl"):
        p = rec.get("payload", {})
        if p.get("nodes"):
            frames.append(p)
    if max_frames:
        frames = frames[-int(max_frames):]
    if not frames:
        raise RuntimeError("运行目录没有可用的 graph.snapshot 帧")
    node_ids = sorted({str(n.get("id", "")) for f in frames for n in f.get("nodes", [])})
    index = {nid: i for i, nid in enumerate(node_ids)}
    kinds = sorted({str(n.get("kind", "?")) for f in frames for n in f.get("nodes", [])})
    layers = sorted({str(n.get("layer", "?")) for f in frames for n in f.get("nodes", [])})
    edge_types = sorted({str(e.get("kind", "?")) for f in frames for e in f.get("edges", [])})
    max_edges = max((len(f.get("edges", [])) for f in frames), default=0)
    n_t, n_n, n_e = len(frames), len(node_ids), max_edges
    node_x = np.zeros((n_t, n_n, 5), dtype=np.float32)
    node_mask = np.zeros((n_t, n_n), dtype=np.int8)
    edge_index = np.full((n_t, 2, n_e), -1, dtype=np.int64)
    edge_type = np.full((n_t, n_e), -1, dtype=np.int64)
    edge_weight = np.zeros((n_t, n_e), dtype=np.float32)
    times = np.zeros(n_t, dtype=np.float32)
    for ti, f in enumerate(frames):
        times[ti] = float(f.get("t", 0.0))
        for n in f.get("nodes", []):
            ni = index.get(str(n.get("id", "")))
            if ni is None:
                continue
            node_x[ti, ni] = [
                float(n.get("x", 0.0)), float(n.get("y", 0.0)), float(n.get("z", 0.0)),
                float(kinds.index(str(n.get("kind", "?")))),
                float(layers.index(str(n.get("layer", "?")))),
            ]
            node_mask[ti, ni] = 1
        for ei, e in enumerate(f.get("edges", [])[:n_e]):
            src, dst = index.get(str(e.get("src", ""))), index.get(str(e.get("dst", "")))
            if src is None or dst is None:
                continue
            edge_index[ti, 0, ei], edge_index[ti, 1, ei] = src, dst
            edge_type[ti, ei] = edge_types.index(str(e.get("kind", "?")))
            edge_weight[ti, ei] = float(e.get("w", 1.0))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "graph_seq.npz",
        node_ids=np.array(node_ids, dtype=object),
        times=times, node_x=node_x, node_mask=node_mask,
        edge_index=edge_index, edge_type=edge_type, edge_weight=edge_weight,
    )
    manifest = {
        "schema": "isacsim.lowalt.graphseq/1",
        "source_run": str(run_dir),
        "frames": int(n_t), "nodes": int(n_n), "max_edges": int(n_e),
        "node_kinds": kinds, "node_layers": layers, "edge_kinds": edge_types,
        "node_feature": ["x", "y", "z", "kind_id", "layer_id"],
        "generator_version": GENERATOR_VERSION,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    return {"out": str(out), "frames": int(n_t), "nodes": int(n_n), "max_edges": int(n_e)}
