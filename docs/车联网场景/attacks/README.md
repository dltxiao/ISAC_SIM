# 跨层攻击实现解析（A1–A10）

> 状态：实现说明（v0.3 基线）
> 适用版本：v0.3.0（2026-11-03）
> 最后核对：行号/接口以当时代码为准
> 读者：后端 / 攻击剧本作者

> 代码基线：`feature/trace-watch`（v0.3.0 + A1–A10 TraceProfile），2026-11-03。
> 本目录按“代码走读”方式解释每个攻击剧本：入口、选目标、注入点、下游消费、真值、检测、时序、边界与复现。
> 共享机制（`AttackSpec`、调度器、HookBus、`ctx.emit`、真值落盘）以 [A1](A1-感知篡改诱导通信拥塞.md) §2–§4 为准，A2–A10 只写差异。
> 每篇另有一节“外部检测视角”（A1 为 §9，A2–A10 为 §8）：判定该攻击需要采什么数据、在 `/trace` 的哪个位置看、在 `out/` 的哪个文件里找。

## 文档索引

| 编号 | 剧本 | 文档 |
|---|---|---|
| A1 | 感知数据篡改诱导通信拥塞 | [A1](A1-感知篡改诱导通信拥塞.md) |
| A2 | 物理环境欺骗 + 控制指令误导 | [A2](A2-物理环境欺骗与控制误导.md) |
| A3 | 跨层隐蔽攻击（雷达回波渐偏） | [A3](A3-跨层隐蔽攻击.md) |
| A4 | 双因素仿冒攻击 | [A4](A4-双因素仿冒.md) |
| A5 | 5G-A 信令风暴 | [A5](A5-5G-A信令风暴.md) |
| A6 | 切片/QoS 抢占 | [A6](A6-切片QoS抢占.md) |
| A7 | UPF/N6 流量劫持 | [A7](A7-UPF-N6流量劫持.md) |
| A8 | NEF/订阅篡改 | [A8](A8-NEF订阅篡改.md) |
| A9 | 平台越权/云控注入 | [A9](A9-平台越权与云控注入.md) |
| A10 | 跨层隐蔽组合 | [A10](A10-跨层隐蔽组合.md) |

## 一眼看全

| 编号 | 核心注入点 | 直接后果 | TraceProfile |
|---|---|---|---|
| A1 | `sensing.objects` 追加幽灵；`v2x_extra_load`；伪造 DENM | ADAS 可能制动；CBR/PER 上升 | S1–S5 |
| A2 | `sensing.objects` 追加停止牌（受害车服务 RSU）；`control.inject_brake`；`link_jam` | ADAS 误判制动 + 伪指令；链路质量下降 | S0–S5 |
| A3 | `sensing.radar.echo` 距离+方位渐变（拉近前车）；`control.inject_brake`；压低 SNR | 目标列表位置偏移 → ADAS 误刹；伪指令；少量减速 | S0–S5 |
| A4 | 克隆 `auth.cert`/`auth.fingerprint`；伪标识 CAM | 位置跳变/指纹矛盾 | S0–S4 |
| A5 | 合成 UE 注册洪泛（走 AMF 队列）、受害车摘网重注册、平台延迟、云控 | 核心网过载；远控 | S0–S5 |
| A6 | SMF 5QI 79→9、GFBR 1000→360；按 UE 的 CPM 接收降级；平台延迟；制动 | QoS 降级；CPM 接收变差 | S0–S5 |
| A7 | UPF 路由改到 `dn:EVIL-01`（真实 ingest 的 provenance 一起改向）；1–5 Hz 伪造 CPM；制动 | 路由漂移；真实流量溯源不符 | S0–S4 |
| A8 | 平台订阅按幅度摘掉 denm/spat/cpm；NEF 腿（无下游）；制动 | 平台成片漏事件 | S0–S5 |
| A9 | 复用合法租户 token；2 Hz 批量云控制动（3–8 车） | 多车同时减速 | S0–S5 |
| A10 | 雷达渐偏（只偏服务传感器）+ 轻度信令（5–25/s）+ 审计抑制 + 小制动 | 隐蔽组合；审计缺口 | S0–S5 |

## 外部检测视角速查

如果由**仿真之外**的系统判定（安全运营平台、5G-A-NIDD 侧模型、离线复盘），每类攻击的核心可观测证据与落点如下。表中文件都在 `out/<run>/` 下；`alerts.jsonl` 只在 CLI `run` 与 `batch` 落盘，Web 会话的告警只在 `/trace`。

| 编号 | 核心证据（外部可观测） | `/trace` 主入口 | `out/` 主文件 | 详节 |
|---|---|---|---|---|
| A1 | 单 RSU 新增静止幽灵；`offered`↑而`jam=0`；ADAS `ttc` 制动 | 感知→目标列表；总览→PC5；右栏 `control.command` | `sensing.objects` / `v2x.denm` / `link.metrics` / `control.command` | §9 |
| A2 | `jam>0` + `ttc=99` 的无依据制动（停止牌与地图不符是佐证） | 感知→目标列表；总览→PC5；右栏 `control.command` | `sensing.objects` / `link.metrics` / `control.command` | §8 |
| A3 | 回波 `range` 与位置测量的残差单调上升 | 右栏 `radar.echo`/`radar.track`；车辆 state | `sensing.radar.echo` / `sensing.radar.track` + `scenario.json` | §8 |
| A4 | 同一伪名位置跳变 / CAM–GNSS 不符 + 指纹与 victim 一致 | 右栏 `record.clone`/`v2x.cam.clone`；Detector alerts | `auth.cert` / `auth.fingerprint` / `v2x.cam` / `sensing.gnss` | §8 |
| A5 | 注册速率≈1400/s（AMF 容量 800/s）+ `app.ingest` 168 ms + 单车辆云控 | 核心网 AMF 节点；平台概览；右栏 `core.nas`/`app.ingest` | `core.nas` / `core.session` / `app.ingest` / `control.command` | §8 |
| A6 | 5QI 79→9、GFBR 1000→360、受害车 CPM 丢包≈0.62 + `app.ingest` 168 ms | 右栏 `core.qos`/`v2x.cpm.degraded`；核心网会话表；平台概览 | `core.qos` / `v2x.cpm.rx` / `app.ingest` | §8 |
| A7 | `route=dn:EVIL-01` + 全部 ingest 的 `provenance` 变 EVIL（约 30 条/s） | 核心网 UPF/DN 节点、流表；右栏 `app.ingest` | `core.upf` / `app.ingest` / `v2x.cpm` | §8 |
| A8 | 平台订阅被摘事件类型 + `app.ingest` 成片 dropped（`ingest_drop_spike`） | 平台订阅；右栏 `app.ingest`；`core.nef` 只作背景 | `core.nef` / `app.subscription` / `app.ingest` | §8 |
| A9 | 合法 token 批量云控（2 s 内 ≥2 批、每批 ≥3 车）+ `ttc=99` | 平台 Token；右栏 `app.control`/`app.audit`/`control.command` | `app.auth` / `app.control` / `app.audit` / `control.command` | §8 |
| A10 | 雷达弱偏（默认 5.4 m）+ 5–25/s 轻度信令 + `audit_seq` 缺口 + 小制动 | 核心网 AMF；平台概览；右栏 `app.audit`/`control.command` | `sensing.radar.*` / `core.nas` / `app.audit` / `control.command` | §8 |

> 注意：`/trace` 是内存投影（含 `ghost.added`、`vehicle.speed_drop`、`record.clone` 等派生事件），`out/` 是原始记录；两边字段粒度不对等，逐项对照见各篇对应小节。
> `/trace` 新增 **V2X** 标签，内含 `CPM · broadcast summary` 卡：一行一个 sender（RSU/攻击者）的**最新一条** CPM，显示 `object_count/carried/ghost_in_cpm/truncated/attack/flags/delay_ms`；`objects[]` 只保留前 12 条，逐条报文仍在 `out/v2x.cpm.jsonl`。

## 共同代码路径

```text
POST /api/attacks
  → SessionManager.submit_attack()
  → Simulation.submit_attack()
  → AttackScheduler.submit()
  → CampaignA<n>(...)
      ├─ start(ctx): 选目标、注册 hook、写初始事件
      ├─ tick(ctx): 每个 tick 注入/推进
      └─ stop(ctx): 摘 hook、清理全局状态
  → AttackScheduler.tick(): truth.add(inst.truth())
```

每个 tick 的层序（[engine.py](../../../isacsim/core/engine.py#L123)）：

```text
scheduler → sensing → v2x → uu → core → auth → platform → control → task → edge
```

因此：

- `scheduler.tick()` 里写入的 `ctx.extras` 能被同一 tick 的 sensing/v2x/core/platform 读到；
- `control.tick()` 在 v2x 之后，ADAS 自己产生的 `brake_events` 不会回到同一 tick 的 v2x；
- A2/A3/A6/A7/A8/A10 直接调用 `control.inject_brake()`，所以不依赖 ADAS。

## 读文档前需要知道的四件事

1. **真值 `stages` 是计划，不是运行时开关**。代码里没有“到 S3 才执行”的分支；阶段只用于讲解和 TraceProfile。
2. **`domains` 是声明**。某个 seed 下如果目标不满足条件，声明的域仍可能出现“没有对应事件”的情况。
3. **本目录的实测数字来自 seed=14、`amplitude=0.8`、`start=2.0`、`duration=3.0` 的一次本机运行**；换 SUMO 版本、路网或车流后绝对值会变，但代码路径和字段不变。
4. **`/trace` 与 `out/` 不是同一份数据**。`/trace` 是进程内的内存投影（`ghost.added`、`pc5.rise`、`vehicle.speed_drop`、`record.clone` 等派生事件只在页面里），`out/` 是原始观测记录；类别、字段和缺失规则都不同，逐项对照见各篇的“外部检测视角”一节。

## 复现入口

```bash
.venv/bin/python -m isacsim run \
  --seed 14 -a A2 --duration 8 --attack-duration 3 \
  --attack-start 2 --amplitude 0.8 --out out/doc_a2
```

Web 端在 `/trace` 的“攻击注入”条选择 A2–A10，运行中注入会自动冻结，便于从 S0 单步。

## 文档之外

- 追踪页如何按 profile 暂停：见 [Trace 设计](../../总体设计/trace/README.md)；
- 数据字段级说明：见 [实现原理与数据生成](../../专题/实现说明.md)；
- 检测规则与指标口径：见 [指标测量与评估口径](../../总体设计/07-评估指标与预算.md)。
