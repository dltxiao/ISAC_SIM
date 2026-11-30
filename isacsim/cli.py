"""命令行入口。"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import GENERATOR_VERSION
from .attacks.base import AttackSpec
from .config import default_scene, load_scene
from .core.engine import Simulation
from .core.preflight import check_scene, estimate_batch, hardware_info


def _print(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_info(args) -> int:
    from . import sumo_env

    hw = hardware_info()
    try:
        env = sumo_env.ensure()
        hw["sumo"] = {"version": env.version, "home": str(env.home)}
    except Exception as exc:  # noqa: BLE001
        hw["sumo"] = {"error": str(exc)}
    scene = default_scene()
    hw["default_estimate"] = check_scene(scene).as_dict()
    hw["generator_version"] = GENERATOR_VERSION
    _print(hw)
    return 0


def cmd_bench(args) -> int:
    """短跑一次，标定本机实时倍率并写入 .isacsim_bench.json。"""
    scene = default_scene(seed=7)
    scene.duration_s = args.seconds
    sim = Simulation(scene, run_id="bench", out_dir=None)
    t0 = time.perf_counter()
    sim.start()
    n = 0
    while sim.step_once():
        n += 1
    wall = time.perf_counter() - t0
    sim.stop()
    factor = scene.duration_s / wall if wall else 0.0
    payload = {"realtime_factor": round(factor, 1), "wall_s": round(wall, 2),
               "sim_s": scene.duration_s, "vehicles": sim.stats.vehicles,
               "steps": n, "records": sim.stats.records_total,
               "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    Path(".isacsim_bench.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    _print(payload)
    return 0


def cmd_preflight(args) -> int:
    scene = load_scene(args.config) if args.config else default_scene()
    res = check_scene(scene)
    _print(res.as_dict())
    return 0 if res.ok else 2


def cmd_run(args) -> int:
    scene = load_scene(args.config) if args.config else default_scene(seed=args.seed)
    if args.duration:
        scene.duration_s = args.duration
    scene.seed = args.seed
    out = Path(args.out) / f"{scene.name}-{args.seed}-{int(time.time())}"
    from .detect.reference import ReferenceDetector

    detector = ReferenceDetector(scene) if not args.no_detect else None
    sim = Simulation(scene, out_dir=out, detector=detector, realtime=args.realtime,
                     speed=args.speed)
    if args.attack:
        for t in args.attack.split(","):
            sim.scheduler.submit(AttackSpec(type=t.strip(), amplitude=args.amplitude,
                                            duration=args.attack_duration,
                                            start=args.attack_start))
    print(f"[isacsim] 运行目录：{out}")
    sim.run()
    if detector is not None:
        detector.dump(out / "alerts.jsonl")
        detector.dump_chains(out / "chains.json")
    if sim.chain_layer is not None:
        (out / "chains.json").write_text(
            json.dumps(sim.chain_layer.export_chains(), ensure_ascii=False, indent=2),
            encoding="utf-8")
    snap = sim.snapshot()
    _print({k: snap[k] for k in ("state", "sim_time", "records_total", "bytes_total",
                                 "attacks", "truth_events")})
    if snap.get("error"):
        print(f"[isacsim] 运行错误：{snap['error']}")
    print(f"检测时延：{snap.get('detector', {}).get('latency_ms')}")
    (out / "meta.json").write_text(json.dumps({
        "kind": "run", "type": args.attack, "profile": scene.profile,
        "seed": scene.seed, "duration": scene.duration_s,
        "records": snap.get("records_total", 0),
        "bytes": snap.get("bytes_total", 0),
        "truth_events": snap.get("truth_events", 0),
        "alerts": len(detector.alerts) if detector is not None else 0,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


def cmd_export_lowalt(args) -> int:
    from .io.adapters.lowalt_dataset import export_lowalt

    if args.format == "graph":
        from .io.adapters.lowalt_dataset import export_graph
        result = export_graph(args.input, args.out)
    elif args.format == "graph-seq":
        from .io.adapters.lowalt_dataset import export_graph_sequence
        result = export_graph_sequence(args.input, args.out)
    else:
        result = export_lowalt(args.input, args.out, window_s=args.window, fmt=args.format)
    _print(result)
    return 0


def cmd_batch(args) -> int:
    from .batch.runner import build_jobs, run_jobs

    types = [t.strip() for t in args.types.split(",") if t.strip()]
    jobs = build_jobs(args.out, attacks=args.attacks, normal=args.normal,
                      types=types, duration=args.duration, amplitude=args.amplitude,
                      split=args.split, streams=not args.no_streams,
                      seed0=args.seed, ops=not args.no_ops,
                      config=args.config)
    est = estimate_batch(len(jobs), default_scene(), args.workers)
    print(f"[isacsim] 计划 {len(jobs)} 个场景，{args.workers} 进程；预估 {est}")
    t0 = time.perf_counter()

    def progress(done: int, total: int) -> None:
        if done % 10 == 0 or done == total:
            print(f"  进度 {done}/{total}", flush=True)

    results = run_jobs(jobs, workers=args.workers, progress=progress)
    payload = {"jobs": len(jobs), "wall_s": round(time.perf_counter() - t0, 1),
               "results": results[:20], "out": str(Path(args.out))}
    (Path(args.out) / "batch.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    _print({k: payload[k] for k in ("jobs", "wall_s", "out")})
    return 0


def cmd_eval(args) -> int:
    from .eval.metrics import evaluate_runs, render_report

    root = Path(args.runs)
    dirs = sorted(p for p in root.iterdir() if p.is_dir() and (p / "meta.json").exists())
    if not dirs:
        print(f"没有找到运行目录：{root}")
        return 2
    result = evaluate_runs(dirs)
    report = render_report(result)
    out = Path(args.report) if args.report else root / "report.md"
    out.write_text(report, encoding="utf-8")
    (root / "eval.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    print(report)
    return 0


def cmd_export(args) -> int:
    from .io.adapters.nidd import export_nidd

    counts = export_nidd(args.input, args.out)
    _print({"counts": counts, "out": args.out})
    return 0


def cmd_clean(args) -> int:
    from .cleanup import apply_plan, build_plan, human_size

    try:
        plan = build_plan(
            args.out,
            keep=0 if args.all else args.keep,
            older_than_days=args.older_than,
            include_batches=args.include_batches,
            all_=args.all,
            protect=args.protect,
        )
    except (ValueError, OSError) as exc:
        print(f"[isacsim] 清理失败：{exc}", file=sys.stderr)
        return 2

    result = apply_plan(plan) if args.yes else None
    if args.json:
        payload = {
            "root": str(plan.root),
            "dry_run": not args.yes,
            "candidates": [
                {"path": str(a.path), "kind": a.kind, "size_bytes": a.size_bytes}
                for a in plan.candidates
            ],
            "kept": [
                {"path": str(a.path), "kind": a.kind, "reason": a.reason}
                for a in plan.kept
            ],
            "reclaim_bytes": plan.reclaim_bytes,
        }
        if result is not None:
            payload["removed"] = result.removed
            payload["freed_bytes"] = result.freed_bytes
            payload["errors"] = result.errors
        _print(payload)
        return 1 if result and result.errors else 0

    mode = "执行" if args.yes else "预览"
    print(f"[isacsim] 清理{mode}：{plan.root}")
    if plan.candidates:
        for kind, label in (("web", "Web 会话"), ("batch", "批量/实验目录")):
            group = [a for a in plan.candidates if a.kind == kind]
            if not group:
                continue
            print(f"  {label}：{len(group)} 个，{human_size(sum(a.size_bytes for a in group))}")
            for a in group[:8]:
                print(f"    - {a.path.name}  {human_size(a.size_bytes)}")
            if len(group) > 8:
                print(f"    ... 另有 {len(group) - 8} 个")
        print(f"  合计可释放：{human_size(plan.reclaim_bytes)}")
    else:
        print("  没有符合清理条件的产物。")

    if plan.protected:
        print("  已保护：")
        for a in plan.protected:
            print(f"    - {a.path.name}（{a.reason}）")
    if plan.kept and not plan.protected:
        print(f"  保留 {len(plan.kept)} 个最近产物。")

    if result is None:
        print("\n未删除任何文件；确认后加 --yes 执行。")
        return 0
    print(f"\n已删除 {result.removed} 个目录，释放 {human_size(result.freed_bytes)}。")
    if result.errors:
        for err in result.errors:
            print(f"  错误：{err}", file=sys.stderr)
        return 1
    return 0


def cmd_web(args) -> int:
    from .web.api import serve

    if not args.dual:
        serve(host=args.host, port=args.port, scene_name=args.scene,
              peer_port=args.peer_port, open_browser=args.open)
        return 0

    import subprocess
    import sys
    import time
    import webbrowser

    road_port, lowalt_port = int(args.port), int(args.lowalt_port)
    if road_port == lowalt_port:
        print("[isacsim] --port 与 --lowalt-port 不能相同", file=sys.stderr)
        return 2
    base = [sys.executable, "-m", "isacsim", "web", "--host", args.host]
    procs = [
        subprocess.Popen(base + ["--scene", "road", "--port", str(road_port),
                                 "--peer-port", str(lowalt_port)]),
        subprocess.Popen(base + ["--scene", "lowalt", "--port", str(lowalt_port),
                                 "--peer-port", str(road_port)]),
    ]
    road_url = f"http://{args.host}:{road_port}"
    lowalt_url = f"http://{args.host}:{lowalt_port}"
    print(f"[isacsim] 双场景控制台：车联网 {road_url} · 低空无人机 {lowalt_url}")
    if args.open:
        webbrowser.open(road_url)
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
    return 0 if all(p.returncode in (0, -15) for p in procs) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="isacsim", description="5GA通感一体跨层攻击模拟演示平台")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="硬件、SUMO 与容量包络")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("bench", help="本机实时倍率标定")
    p.add_argument("--seconds", type=float, default=10.0)
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("preflight", help="算力预检")
    p.add_argument("-c", "--config", default=None)
    p.set_defaults(func=cmd_preflight)

    p = sub.add_parser("run", help="运行单个场景")
    p.add_argument("-c", "--config", default=None)
    p.add_argument("--seed", type=int, default=11)
    p.add_argument("--duration", type=float, default=None)
    p.add_argument("--out", default="out")
    p.add_argument("-a", "--attack", default=None, help="A1–A10 或原语，逗号分隔")
    p.add_argument("--attack-duration", type=float, default=10.0)
    p.add_argument("--attack-start", type=float, default=3.0)
    p.add_argument("--amplitude", type=float, default=0.6)
    p.add_argument("--realtime", action="store_true")
    p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--no-detect", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("export-lowalt", help="导出低空跨层窗口数据集")
    p.add_argument("--input", required=True, help="运行目录")
    p.add_argument("--out", required=True, help="输出目录")
    p.add_argument("--window", type=float, default=5.0)
    p.add_argument("--format", choices=["jsonl", "parquet", "graph", "graph-seq"],
                   default="jsonl")
    p.set_defaults(func=cmd_export_lowalt)

    p = sub.add_parser("batch", help="批量生成数据集")
    p.add_argument("-c", "--config", default=None, help="场景 YAML；缺省为车联网干线")
    p.add_argument("--out", default="out/ds")
    p.add_argument("--attacks", type=int, default=16)
    p.add_argument("--normal", type=int, default=16)
    p.add_argument("--types", default="A1,A2,A3,A4,A5,A6,A7,A8,A9,A10")
    p.add_argument("--duration", type=float, default=20.0)
    p.add_argument("--amplitude", type=float, default=0.6)
    p.add_argument("--split", default="train")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--no-streams", action="store_true")
    p.add_argument("--no-ops", action="store_true",
                   help="正常集不注入合法运维动作（默认注入）")
    p.set_defaults(func=cmd_batch)

    p = sub.add_parser("eval", help="事件级评估")
    p.add_argument("--runs", default="out/ds")
    p.add_argument("--report", default=None)
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("export", help="导出为 5G-A-NIDD 兼容格式")
    p.add_argument("format", nargs="?", default="nidd", choices=["nidd"])
    p.add_argument("-i", "--input", required=True, help="运行目录")
    p.add_argument("-o", "--out", required=True, help="输出目录")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("clean", help="清理开发阶段运行产物（默认预览）")
    p.add_argument("--out", default="out", help="产物根目录")
    p.add_argument("--keep", type=int, default=3, help="每类保留最近 N 个（默认 3）")
    p.add_argument("--include-batches", action="store_true",
                   help="同时清理 out/ 下的批量/实验目录（默认只清 Web 会话）")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--older-than", type=float, default=None,
                   help="只删除超过 N 天的产物")
    g.add_argument("--all", action="store_true", help="删除选中范围内的全部产物")
    p.add_argument("--protect", action="append", default=[], metavar="PATH",
                   help="额外保护某个文件/目录（可重复）")
    p.add_argument("--yes", action="store_true", help="确认执行；不加只预览")
    p.add_argument("--json", action="store_true", help="以 JSON 输出")
    p.set_defaults(func=cmd_clean)

    p = sub.add_parser("web", help="启动 Web 控制台（车联网/低空无人机）")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080, help="本场景端口；--dual 时为车联网端口")
    p.add_argument("--scene", default="road", choices=["road", "lowalt", "arterial", "lowalt_logistics"],
                   help="单场景模式：road/arterial 或 lowalt")
    p.add_argument("--peer-port", type=int, default=None,
                   help="单场景模式：另一场景端口，用于顶栏场景按钮跳转")
    p.add_argument("--dual", action="store_true",
                   help="启动两个独立进程/端口（车联网 + 低空无人机）")
    p.add_argument("--lowalt-port", type=int, default=8081,
                   help="--dual 时低空无人机端口")
    p.add_argument("--open", action="store_true")
    p.set_defaults(func=cmd_web)

    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
