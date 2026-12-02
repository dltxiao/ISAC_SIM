# 实施记录：wave 2 后端结构（会话/层/Trace）

> 状态：评审存档（实施日志分册）
> 适用版本：v0.5.x
> 最后核对：2026-12-02 @ 3dd8465
> 读者：追溯 / 后端 / 前端

返回 [实施记录索引](../implementation-log.md)。

---

## 12 wave 2 进行中：Web 会话注入与配置反射（2026-12-01）

### 12.1 U8 SessionManager 实例化

- 删除模块级 `MANAGER` 单例；`SessionManager(scene, out_root)` 由 `create_app(..., out_root=...)` 创建，
  挂到 `app.state.sessions`，所有端点经由闭包捕获的实例访问（`app.state.sessions` 同时作为外部测试/插件入口）。
- 运行目录、`.active-*` marker、`/api/runs`、下载 zip、清理保护全部改用 `self.out_root`，
  不再写死 `ROOT/out/web`；`create_app(out_root=tmp)` 可在临时目录完整跑一轮。
- `create_app(storage_root=...)` 仍只影响清理服务；未显式给 `storage_root` 且给了 `out_root` 时，
  清理根目录默认取 `out_root.parent`，避免“会话写 tmp、清理扫仓库”。
- 新增 `tests/test_session_isolation.py`：同进程两个 app 的 session/场景/目录互不影响；
  `SessionManager.run_dir` 与 marker 跟随 `out_root`，stop 后 marker 清理。

### 12.2 U16 配置装载反射化

- `_dc` 现在按 dataclass 类型注解递归构造：嵌套 dataclass、`list[dataclass]`、`Optional`/`X | None`
  都走同一套校验；未知字段错误仍抛 `ConfigError`。
- 删除 `_airspace_from_dict`/`_uavs_from_dict`/`scene_from_dict` 里三份手写字段搬运与 `_sensor_from_dict`
  重复校验；`scene_from_dict` 收敛为 `_dc(SceneCfg)` + `validate()`。
- 新增字段只需改 dataclass 一处；`tests/test_config.py` 通过。

### 12.3 验证

- `pytest -q`：**214 项全绿**；
- `isacsim web` 启动、`/api/session/start|stop`、`scripts/ui_smoke.py` 均通过，run 目录仍落在 `out/web`、marker 正常清理。

### 12.4 仍留 wave 2

- U9 `app.js` 模块拆分（1–2 周）、U10 `TraceService` 拆分（3–5 天）、U11 `Layer` Protocol（3–4 天）、
  U17 lint/CI 门禁；这些是结构性改动，需单独分支/PR 逐步合入。

---

## 13 wave 2 进行中：Layer 流水线（U11，2026-12-01）

### 13.1 协议与槽位

- 新增 `isacsim/core/layer_protocol.py`：`Layer` Protocol（`tick`/`close`）+ `LayerSlot(name, layer, boundary)`；
- `Simulation._build_layer_slots()` 成为**层序与 trace 边界的唯一声明处**：
  `sensing → lowalt_sensing → v2x → uu → uav → core(边界 core) → auth → utm → logistics →
  platform(边界 platform) → control → uav_nav → state → chain → defense → task → edge`；
  不启用的层直接是 `None`，不再在 `step_once` 里写 17 个 `if layer is not None`；
- `step_once` 变为 `for slot in self._layer_slots: slot.layer.tick(ctx)`，边界由
  `slot.boundary` 驱动；`ctx.extras["layers"]` 由槽位一次性生成（含 edge）。

### 13.2 依赖注入收敛

- `SimContext.layer(name)` 替代裸 `ctx.extras["layers"]["x"]`；
- 迁移 53 处直接取值（attacks/campaigns、layers/v2x、layers/edge、trace/service），
  edge 里 `get("core") or get("layers", {}).get("core")` 的兼容补丁随之删除；
- 仍保留 `extras["layers"]` 作为同 tick 总线，供尚未迁移的少量批处理代码使用。

### 13.3 验证

- 新增 `tests/test_layer_pipeline.py`：车联网槽位顺序、`core/platform` 边界声明、
  `step_once` 每层恰好调用一次且顺序一致、`ctx.layer()` 命中/未命中、graph 关闭时 edge 不启用；
- `pytest -q`：**217 项全绿**；
- `ui_smoke.py` / `ui_layout_smoke.py`（含 A1 注入、核心网叠加、清屏）通过。

### 13.4 仍留 wave 2

- U9 `app.js` 模块拆分、U10 `TraceService` 拆分（store/projectors/stepper）、U17 lint/CI 门禁。

---

## 14 wave 2 进行中：Trace 存储原语与本地门禁（2026-12-01）

### 14.1 U10 第一步：`trace/store.py`

- 从 `TraceService` 拆出三个存储原语：
  - `TargetStore`：targets 字典 + `rev`（新增 target 时递增），`as_list()` 返回深拷贝列表；
  - `FrameStore`：frames 字典 + 每 target `rev`，`changed(sent)` 直接给出未发送的变化 id；
  - `EventRing`：有界事件环 + `newer_than(seq, limit)`。
- `TraceService` 不再手工维护 `_targets_rev`/`_frame_rev`/`_frame_rev_seq`，`incremental_state`
  改用 `frames.changed()`/`changed_revs()`；外部协议与行为不变（增量测试全过）。
- 新增 `tests/test_trace_store.py`：版本递增、只取未见 revision、事件环边界与 seq 过滤、深拷贝隔离。
- 下一步（U10 剩余）：`projectors/`（iov/lowalt）与 `stepper/` 拆分；本次先把“存储 + 版本”从 God class 里拿出去。

### 14.2 U17 本地门禁

- `pyproject.toml` 增加 `[tool.ruff]` 配置（py312、line-length 110、`E/F/I/UP/B`）；
- 新增 `scripts/dev_check.py`（纯 stdlib）：
  Python `compileall` → `node --check` 全部静态 JS → `schemas/*.json` 解析 → 有 ruff 时执行
  `ruff check`；`--tests` 可追加 pytest。当前环境无 ruff 会打印 SKIP。
- 运行结果：`python scripts/dev_check.py` → PASS。
- 仍未做：GitHub Actions/CI runner（仓库无 `.github`，且本机未安装 ruff）；待环境允许后接 CI。

### 14.3 验证

- `pytest -q`：**220 项全绿**（217 + 新增 3）；
- `scripts/dev_check.py` PASS；
- 追踪页增量协议测试（`test_trace_incremental.py`）与全部 trace 用例通过。

---

## 15 wave 2 进行中：前端共享模块（U9 第一步，2026-12-01）

### 15.1 共享 `core/`

- 新增 `isacsim/web/static/core/format.js`：`fmtInt`/`fmtMB`（统一 MiB）/`fmtBytes`/`fmtClock`/
  `fmtTime`/`fmtNumber`/`escapeHtml`；
- 新增 `core/status.js`：运行状态徽标文案单一来源（`stateLabel`）；
- 新增 `core/campaigns.js`：A1–A10 / U1–U6 文案单一来源，删除主页面与追踪页各自维护的两份
  `CAMPAIGN_NAMES`；
- `app.js` / `trace.js` 改为 ES Module 入口（`<script type="module">`），删除本地重复工具函数与
  死代码 `CAMPAIGN_COLORS`；`escapeHtml` 统一到 `core/format.js`（清理弹窗等调用不变）。
- 实测：两页模块加载无 console/page error；清理弹窗、运行产物、统计页、追踪页 watch/事件均正常；
  `ui_smoke.py` 与 `ui_layout_smoke.py` 通过。
- 副作用：字节显示由 `MB` 改为 `MiB`（与清理弹窗口径一致，前端评审 F12）。

### 15.2 门禁

- `scripts/dev_check.py` 的 JS 检查改为 `rglob("*.js")`，覆盖新增 `core/` 模块。

### 15.3 仍留 U9

- `map/`（renderer/lanes/lowalt/core-overlay/picking）、`panels/`（header/stats/infra/entities/
  lowalt/attacks/logs/cleanup）、`main.js` 的进一步拆分；以及 `trace.js` 的 stage/watch/cards/events 拆分。
- 本步先把“共享工具 + 文案单一来源”落地，为后续纯搬移打基础。

---

## 16 wave 2 进行中：TraceService 拆分（U10，2026-12-01）

### 16.1 结构

`TraceService` 从 **1,625 行**降到 **<500 行**，按职责拆为：

| 文件 | 内容 | 行数 |
|---|---|---:|
| `trace/common.py` | 字段定义、`LOWALT_STREAMS`/`DOMAIN_EVENT_*`、`_safe`/`_diff_*`/`_now` | ≈190 |
| `trace/store.py` | `TargetStore`/`FrameStore`/`EventRing`（上一轮） | ≈60 |
| `trace/projectors/iov.py` | 感知/车辆/V2X/PC5/检测器/场景投影（`IovProjector`） | ≈430 |
| `trace/projectors/lowalt.py` | UAV/UTM/物流/链路/状态投影（`LowAltProjector`） | ≈410 |
| `trace/stepper.py` | 单步检查点状态机、阶段条、证据收集（`StepperMixin`） | ≈425 |
| `trace/service.py` | 目标注册、事件/帧原语、增量快照、对外 API | ≈490 |

- `TraceService` 通过 mixin 组合复用原方法（`self` 状态不变），对外 `isacsim.trace/1` 契约与
  `/api/trace/*` 行为不变；这是“纯搬移、不改逻辑”的拆分，便于后续给 projector 定义显式输入/输出。
- 拆分过程中补齐了 `deque`/`profile_for`/`_now` 等跨模块依赖（由 trace 用例全部覆盖）。

### 16.2 验证

- 新增 `tests/test_trace_structure.py`：mixin 组合、关键方法存在、`service.py < 800` 行；
- trace / lowalt_trace / 攻击剧本 / 增量协议 / 契约测试全部通过；
- `pytest -q`：**223 项全绿**。

### 16.3 仍留 wave 2

- U9 深层拆分（`map/`/`panels/`/`main.js`、`trace.js` 的 stage/watch/events）；
- U10 进一步把 projector 的输入从 `self` 收敛为 `(records, sim_state) -> frames`（纯函数化）；
- U17 CI runner。

---
