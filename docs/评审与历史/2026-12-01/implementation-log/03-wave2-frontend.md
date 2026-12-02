# 实施记录：wave 2 前端拆分（面板/map/追踪）

> 状态：评审存档（实施日志分册）
> 适用版本：v0.5.x
> 最后核对：2026-12-02 @ 3dd8465
> 读者：追溯 / 后端 / 前端

返回 [实施记录索引](../implementation-log.md)。

---

## 17 wave 2 进行中：前端面板拆分（U9 第二步，2026-12-01）

### 17.1 已拆模块

| 文件 | 内容 | 行数 |
|---|---|---:|
| `core/dom.js` | `setText` / `patchRows`（keyed 差量渲染基础件） | ≈35 |
| `panels/stats.js` | 统计面板：计数器、活动列表、流表；自带 2 Hz 节流与活动列表签名 | ≈74 |
| `panels/infra.js` | 核心网/平台汇总、防御动作、链级输出；签名无变化不重建 | ≈93 |
| `panels/attacks.js` | 攻击编排卡片与进度条 | ≈25 |
| `panels/logs.js` | 事件日志去重、清屏（`clearedAt` + `logKeys` 归模块所有） | ≈37 |

- `app.js` 改为从 `panels/*` 导入并调用：`updateStats(state, webConfig)`、`updateInfra`、
  `updateAttacks`、`pushLogs`、`clearLogs`；切标签时调用 `resetStatsThrottle()`/`resetInfraSignatures()`
  立即刷新；攻击注入的日志 key 通过 `markLogKey()` 复用同一去重集合。
- 实测：统计（1061 条记录 / 24 条流表）、核心网（6 项汇总 / 防御 1 行）、攻击卡片、清屏均正常，
  无 console/page error；`ui_smoke.py` 与 `ui_layout_smoke.py`（清屏 1.8 s 后 0 条）通过。
- 新增 `tests/test_ui_assets.py` 断言：面板模块被引用、模块行数上限、`patchRows` 在 `core/dom.js`。

### 17.2 仍留 U9

- `map/`（renderer/lanes/lowalt/core-overlay/picking）与 `panels/entities.js`、`panels/lowalt.js`
  （与画布选中态耦合，需要先抽共享 `selection` store）；
- `trace.js` 的 stage/watch/cards/events 拆分。

---

## 18 wave 2 进行中：实体面板与 CI 骨架（2026-12-01）

### 18.1 实体面板拆分（U9 第三步）

- 新增 `panels/entities.js`：实体表（车联网 4 列 / 低空 7 列）、表头切换、汇总卡、
  行选中态与截断提示；选中动作以 `ctx.onPickVehicle/onPickUav` 注入，
  模块不直接持有页面全局 `selected/selectedUav`。
- `app.js` 只保留 `renderEntities(s)` 薄封装（写回选中态并触发 `draw()` /
  `updateLowaltPanel()`）；`patchRows`/`setText` 已全部由面板模块复用。
- 拆分中修正了一处误搬移：`api()` 被带到面板文件后页面报 `api is not defined`，
  已回归到 `app.js` 并复测（行点击选中、切回标签、运行态表格均正常）。

### 18.2 CI 骨架（U17）

- 新增 `.github/workflows/ci.yml`：Python 3.12 → `pip install -e ".[dev]"` →
  `scripts/dev_check.py` → 无 SUMO 的静态测试子集（config/records/store/structure/ui_assets/sse）。
- 说明：该 workflow 未在本机执行（本机无 Actions runner、无 ruff）；
  完整 224 项测试仍以本地 `pytest -q` 为准，CI 仅作为静态门禁骨架。

### 18.3 验证

- `pytest -q`：**224 项全绿**；
- `ui_smoke.py`、`ui_layout_smoke.py` 通过（清屏 1.8 s 后 0 条）；
- 实体面板实测：运行态 7 行、点击选中 1 行、切换标签后仍正常刷新。

### 18.4 仍留 wave 2

- `map/`（renderer/lanes/lowalt/core-overlay/picking）与 `panels/lowalt.js`（与画布选中态耦合）；
- `trace.js` 的 stage/watch/cards/events 拆分；
- projector 纯函数化（`records/state → frames`）；
- CI 从“静态骨架”升级为含 SUMO 的完整流水线。

---

## 19 wave 2 进行中：低空面板拆分（U9 第四步，2026-12-01）

- 新增 `panels/lowalt.js`：UAV 详情、UTM/4D 调配计划、时序图（`updateLowaltPanel` /
  `drawUavChart`）；选中态与 `history`/`replay` 通过 `ctx` 注入，模块不再直接读写页面全局变量。
- `app.js` 增加 `lowaltContext()` 薄封装（提供 `selectedUav/history/replay/onSelectUav`），
  低空行点击、画布点选、resize、切换标签均走同一上下文。
- 实测（1366×768，低空场景）：UAV 详情 158 字符、4 个计划、时序图 canvas 371 px；
  回放拖到 0.3 s 时徽标为“回放”；切回参与实体为 7 列、行点击选中 1 行；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过（清屏 1.8 s 后 0 条）。
- 新增 UI 资产断言：`panels/lowalt.js` 被引用、行数 <200、`app.js` <1800 行。

### 仍留 U9

- `map/`（renderer/lanes/lowalt/core-overlay/picking）：与 canvas/transform 强耦合，需要
  抽一个显式 `MapView` 上下文后纯搬移；
- `trace.js` 的 stage/watch/cards/events 拆分；
- projector 纯函数化与完整 CI。

---

## 20 wave 2 进行中：追踪页面板拆分（U9 第五步，2026-12-01）

- 新增 `trace/panels.js`：步骤横幅、事件列表（含事件缓存）、时间轴；`trace.js`
  从 1,002 行降到 884 行，`panels.js` 120 行。
- 事件委托监听器（`#traceEvents`/`#stageBar`/`#cards`）保留在 `trace.js`，避免模块引用
  页面闭包内的 `selectEvent/showDetail/renderStageBar/renderCards`；拆分时曾误搬一次，
  已复测修复。
- 实测：A1 注入后时间轴 23 个标记、事件列表 50 条、阶段条可折叠、核心网卡片正常、
  点击事件 Detail 453 字符；无 console/page error。
- 新增 UI 资产断言：`trace/panels.js` 被引用、`trace.js < 950` 行、`panels.js < 140` 行。

### 仍留 U9

- `map/`（renderer/lanes/lowalt overlay/picking）；
- `trace.js` 的 stage/watch/cards 渲染函数（与页面 state 强耦合）；
- projector 纯函数化与完整 CI。

---

## 21 wave 2 进行中：`map/` 第一步（U9 第六步，2026-12-01）

- 新增 `map/core-overlay.js`（206 行）：核心网/平台拓扑常量（`CORE_LABELS/EDGES/SLOTS`、
  `HEALTH_COLORS`）与绘制函数（`healthOf/healthStatus/statusColor/nodeMetric/drawCoreNode/
  drawCoreOverlay`）。
- 模块是**纯绘制**：画布、2D ctx、`state/net/transform/viewMode/toScreen/drawHint` 由调用方注入；
  返回 `coreBoxes` 供页面拾取使用；`canvas.dataset.*` 行为保持不变。
- `app.js` 只保留同名兼容包装（注入上下文并写回 `coreBoxes`），现有调用点零改动；
  文件从 1,527 行降到 **1,354 行**。
- 拆分中再次出现 `api()` 被顺带删除的问题（常量的行范围覆盖了工具函数），已恢复并复测：
  `ui_smoke.py`（A1 注入、核心网叠加 nodes=9）、`ui_layout_smoke.py`（六档布局、核心网视图）均通过。

### 仍留 U9

- `map/` 其余部分：`renderer`（背景/车道/车辆/幽灵/选中）、`lowalt overlay`、`picking`；
  需要把 `canvas/ctx/transform/viewMode/selected` 收敛为显式 `MapView` 上下文；
- `trace.js` 的 stage/watch/cards 渲染；
- projector 纯函数化与完整 CI。

---

## 22 wave 2 进行中：`map/scene.js`（U9 第七步，2026-12-01）

- 新增 `map/scene.js`（155 行）：车道/交叉口/信号灯（`drawLanes`）、传感器覆盖圈
  （`drawSensors`）、车辆（`drawVehicles` + `vehicleColor`）、幽灵目标（`drawGhosts`）、
  选中圈（`drawSelection`）。
- 模块为纯绘制：`ctx/net/state/transform/toScreen/selected` 全部显式注入；`app.js` 保留
  同名薄包装，`draw()` 调用点不变。
- `app.js` 从 1,354 行降到 **1,211 行**（评审基线 1,750）。
- 拆分中产生一次 `UAV_C2` 类问题之外的失误：`drawVehicles` 未随模块导出，页面报
  `does not provide an export named 'drawVehicles'`；补齐后 `ui_smoke.py`（车辆=9、A1 注入、
  核心网叠加）与 `ui_layout_smoke.py`（六档布局、核心网、清屏）均通过。

### 仍留 U9

- `map/lowalt.js`（2.5D 空域/航路/围栏/UAV，约 200 行）与 `map/picking.js`；
- `trace.js` 的 stage/watch/cards 渲染；
- projector 纯函数化与完整 CI。

---

## 23 wave 2 进行中：`map/lowalt.js` 与 `map/picking.js`（U9 第八步，2026-12-01）

- 新增 `map/lowalt.js`（198 行）：2.5D 空域/航路/围栏/起降场/ISAC 覆盖/UAV/非合作目标/
  高度轴与轨迹；返回 `lowaltPick`（屏幕坐标）供拾取。
- 新增 `map/picking.js`（53 行）：`pickCore/pickVehicle/pickUav/pickGhost` 纯函数，
  `canvas/viewMode/state/toScreen/coreBoxes/lowaltPick` 显式注入。
- 指针监听器（mousemove/mouseleave/click/resize）保留在 `app.js`，因为要写页面选中态与切标签；
  拆分时曾被一并带入 picking 模块（`canvas is not defined`），已复位。
- 同时修复上一轮遗留：核心网悬停 tooltip 仍调用已迁出的 `healthOf/statusColor`，现已从
  `map/core-overlay.js` 导出并在 `app.js` 引入；实测悬停 AMF 显示 `green / healthy / 负载 0%`。
- `app.js` 从 1,211 行降到 **981 行**（评审基线 1,750）；`map/` 共 612 行。
- 实测：低空 UAV 拾取数据 4 个、空域正常绘制；路网核心网节点悬停提示正常；无 console/page error；
  `ui_smoke.py` 与 `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（884 行）的 stage/watch/cards 渲染；
- `app.js` 剩余：replay/cleanup/SSE/init 编排（可继续拆 `core/` 或 `panels/cleanup.js`）；
- projector 纯函数化与完整 CI。

---

## 24 wave 2 进行中：清理弹窗拆分（U9 第九步，2026-12-01）

- 新增 `panels/cleanup.js`（221 行）：清理策略、预览、进度轮询、预设、删除确认与
  模态交互全部迁入；API 与“清理后刷新”通过 `initCleanup({ api, onChange })` 注入。
- `app.js` 只保留 `initCleanup({...onChange: () => { loadRuns(); loadStorage(); }})` 一行；
  文件从 981 行降到 **768 行**（评审基线 1,750）。
- 实测：运行产物页打开清理弹窗，预览 `将删除 150 项 · 释放 2.1 GiB`、4 张占用卡、3 个预设、
  关闭正常；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（884 行）的 stage/watch/cards 渲染；
- `app.js` 剩余 replay/SSE/init 编排（约 400 行）；
- projector 纯函数化与完整 CI。

---

## 25 wave 2 进行中：回放拆分（U9 第十步，2026-12-01）

- 新增 `core/history.js`（≈45 行）：低空回放历史、120 s 窗口、瘦快照、`resetHistory()`/`recordHistory()`；
- 新增 `panels/replay.js`（≈100 行）：回放条渲染、拖动、播放/暂停、回到实时；依赖通过
  `initReplay({ applyState, getState, getLiveState, getViewMode })` 注入；
- `app.js` 移除历史/回放状态与函数，只保留初始化调用，降到 **693 行**；
- 拆分中 `cut` 边界把 `post()` 与一组控制/注入处理器一起删除，导致“开始”无反应；
  已从基线恢复并复测：开始/暂停/继续/停止、倍速、图层开关、攻击注入、回放拖动/播放/实时均正常。

### 仍留 U9

- `trace.js`（884 行）的 stage/watch/cards 渲染；
- `app.js` 剩余 SSE/init/视图切换编排；
- projector 纯函数化与完整 CI。

---

## 26 wave 2 进行中：SSE 客户端拆分（U9 第十一步，2026-12-01）

- 新增 `core/sse.js`（≈50 行）：`connectStream({ onSnapshot, onStatus })` 封装 EventSource、
  命名 `error`/`recover`、3 s 过期看门狗与状态回调；主页面 `init()` 只保留一行调用。
- `app.js` 降到 **677 行**（评审基线 1,750；本轮开始 693）。
- 实测：连接建立、运行中数据刷新、停止、错误回调均正常；`ui_smoke.py` 与
  `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（884 行）的 stage/watch/cards 渲染；
- `app.js` 剩余 scene-config/init/视图切换（约 350 行）；
- projector 纯函数化与完整 CI。

---

## 27 wave 2 进行中：场景配置拆分（U9 第十二步，2026-12-01）

- 新增 `app/scene-config.js`（63 行）：`applySceneConfig(cfg, ctx)` 负责标题/场景按钮/
  低空 tab/攻击组/视图标签/提示文案与 `viewMode` 复位；`webConfig` 与 `viewMode` 通过
  `setWebConfig`/`setViewMode` 回调写回页面。
- `app.js` 降到 **627 行**（评审基线 1,750）。
- 实测：车联网 `body[data-scene=road]`、隐藏“低空”tab、攻击类型 A1、视图标签“路网/核心网/叠加”；
  低空 `data-scene=lowalt`、显示低空 tab、攻击类型 U1、视图标签“空域/核心网/叠加”；无 console error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（884 行）的 stage/watch/cards 渲染；
- `app.js` 剩余 init/header/draw 编排（约 300 行）；
- projector 纯函数化与完整 CI。

---

## 28 wave 2 进行中：追踪页卡片拆分（U9 第十三步，2026-12-01）

- 新增 `trace/cards.js`（329 行）：watch 卡片、表格/结构/事件渲染、子标签、传感器/核心网/
  平台合并卡、卡片标签栏（`renderTabs/renderCards`）；`getState / tabTargets / visibleTabs /
  targetMatches / applyFlash / summaryOf / cardSelector` 通过 factory 注入。
- `trace.js` 从 884 行降到 **619 行**；`trace/` 目录现为 `cards.js` + `panels.js`。
- 实测：总览 5 张卡、7 个卡片标签、27 个 watch target；感知/核心网/平台标签分别 1 张合并卡
  （子标签 4/4/3）；搜索 `amf` 过滤为 1 张卡；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余 stage bar（阶段条 ~80 行）与视图切换；
- `app.js`（627 行）的 init/header/draw 编排；
- projector 纯函数化与完整 CI。

---

## 29 wave 2 进行中：追踪页阶段条拆分（U9 第十四步，2026-12-02）

- 新增 `trace/stage.js`（110 行）：ATK 阶段条、阶段→watch target 定位、证据折叠/展开、
  收起/展开切换；`getState` 与 `resolveTargetId` 通过 factory 注入。
- `trace.js` 从 619 行降到 **524 行**；`trace/` 目录现为 `cards.js` + `panels.js` + `stage.js`。
- 拆分时 `renderStageBar` 漏了 `const state = getState()`，页面报 `state is not defined`；
  已修复并复测：A1 注入后 6 个阶段、3 条证据（展开 6 条）、可折叠，无 console error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余 watch 树/头部/连接编排；
- `app.js`（627 行）的 init/header/draw 编排；
- projector 纯函数化与完整 CI。

---

## 30 wave 2 进行中：顶栏拆分（U9 第十五步，2026-12-02）

- 新增 `app/header.js`（97 行）：状态徽标、仿真时间/在线数/幽灵数、实际倍率采样、地图图例、
  运行按钮可用性、地图提示层显隐。
- 页面状态通过 `headerContext()`（`getLiveState/getState/getViewMode`）注入；`app.js`
  只保留两个同名薄包装，调用点不变。
- `app.js` 从 627 行降到 **545 行**（评审基线 1,750）。
- 实测：未启动提示层可见、运行中隐藏；车辆/幽灵计数、图例、停止按钮、倍速标签
  （`4.0× / 1.0×`）、核心网视图提示与节点均正常；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余 watch 树/头部/连接编排；
- `app.js` 剩余 init/draw 编排；
- projector 纯函数化与完整 CI。

---

## 31 wave 2 进行中：追踪页顶栏与 watch 树拆分（U9 第十六步，2026-12-02）

- 新增 `trace/watch.js`（70 行）：追踪页顶栏（状态/时间/tick/cursor/按钮/连接文案）与
  watch 树（分组、变更点、选中、搜索过滤、点击定位）。
- 通过 `createWatchView({ getState, targetMatches, summaryOf, focusTarget, getStepBusy })`
  注入依赖；`trace.js` 从 524 行降到 **476 行**。
- 实测：27 个 watch target、点击选中 1 项、搜索 `veh` 过滤为 1 项、A1 阶段条 6 步、
  顶栏状态“运行中”；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余连接/控制/详情编排（约 470 行）；
- `app.js`（545 行）init/draw 编排；
- projector 纯函数化与完整 CI。

---

## 32 wave 2 进行中：启动编排拆分（U9 第十七步，2026-12-02）

- 新增 `app/boot.js`（42 行）：尺寸/视图初始化、场景配置拉取、硬件信息、SSE 连接、参数弹层、
  首帧快照；通过 `bootApp({ api, ingest, applySceneConfig, resize, syncViewSwitch })` 注入。
- `app.js` 从 545 行降到 **512 行**（评审基线 1,750）。
- 实测：硬件信息、场景、实时连接、参数弹层（1024 px 下）开合、开始运行均正常；无 console error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（476 行）连接/控制/详情编排；
- `app.js` 剩余 draw/replay 上下文/清理初始化（约 500 行）；
- projector 纯函数化与完整 CI。

---

## 33 wave 3 先行：运行产物元数据缓存（U16-K，2026-12-02）

- `SessionManager.runs()` 不再每次全目录 `rglob` + 逐行数事件：优先读 `run_meta.json`
  （`events` / `size_bytes`），缺失时扫描一次并回填；`stop()` 在仿真线程退出后写入最终元数据。
- 元数据只含两个整数，损坏/缺失自动回退扫描，不影响正确性；下载 zip 会包含该文件。
- 新增 `tests/test_runs_meta.py`：缓存目录用元数据（99 事件 / 3 MiB），无缓存目录自动统计并
  回填 `run_meta.json`。
- 测试数 **224 → 225**。

### 仍留

- `trace.js` 连接/控制/详情编排；
- `app.js` draw/pointer 编排；
- projector 纯函数化与完整 CI。

---

## 34 wave 2 进行中：追踪页控制拆分（U9 第十八步，2026-12-02）

- 新增 `trace/controls.js`（100 行）：开始/停止/暂停/继续、注入（运行中先暂停）、检查点单步、
  tick、攻击提示与倍速提示；按钮与键盘事件在模块内绑定。
- 通过 `initControls({ getState, api, toast, schedule, renderHeader, getStepBusy, setStepBusy })`
  注入；模块返回 `{ updateAttackHint, refresh }` 供场景切换与首帧使用。
- `trace.js` 从 476 行降到 **395 行**。
- 拆分中修复三处闭包泄漏：`state.snap`、`stepBusy`、`watchView.renderHeader` 与 `refresh`
  未走注入，分别导致开始无响应、单步报错；已全部改为注入调用。
- 实测：开始→运行、暂停→已暂停、注入 A1→阶段条 6 步、单步 1.05→1.10 s、继续→运行、停止→已停止；
  无 console/page error；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js` 连接/详情/场景配置编排（约 390 行）；
- `app.js`（512 行）draw/pointer 编排；
- projector 纯函数化与完整 CI。

---

## 35 wave 2 进行中：追踪页事件详情拆分（U9 第十九步，2026-12-02）

- 新增 `trace/detail.js`（45 行）：事件选中、`#eventDetail` 渲染、事件列表指针/键盘委托；
  返回 `showDetail` 供卡片原始行复用。
- 通过 `initDetail({ getState, toast })` 注入；`trace.js` 从 395 行降到 **361 行**。
- 实测：50 条事件、点击后详情 481 字符、选中态 1 项、卡片 5 张；无 console/page error；
  两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js` 连接/场景配置/初始化（约 360 行）；
- `app.js`（512 行）draw/pointer 编排；
- projector 纯函数化与完整 CI。

---

## 36 wave 2 进行中：追踪页 SSE 拆分（U9 第二十步，2026-12-02）

- 新增 `trace/connect.js`（62 行）：`/api/trace/stream` 增量协议、本地物化、命名
  `error/recover`、3 s 看门狗、无 EventSource 时的轮询回退。
- `trace.js` 从 361 行降到 **304 行**；底部只保留 `connectTrace({ schedule, refresh })`。
- 拆分时模块内层函数定义后未调用，页面一直“追踪未启用/已停止”；已修复并复测：
  开始→运行中 1.9 s、38 条事件、停止→已停止；无 console/page error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余 apply/focus/scene-config/初始化（约 300 行）；
- `app.js`（512 行）draw/pointer 编排；
- projector 纯函数化与完整 CI。

---

## 37 wave 2 进行中：画布视图编排拆分（U9 第二十一步，2026-12-02）

- 新增 `map/view.js`（130 行）：画布尺寸/DPR、路网变换、背景网格、绘制编排、提示层、
  核心网/低空叠加分支；`coreBoxes` / `lowaltPick` 由视图持有并暴露 getter。
- `app.js` 移除 `resize/draw/toScreen/drawBackground/drawHint` 与全部 map 包装，只保留
  `mapView` 上下文（state/net/viewMode/selected/selectedUav/history/replay/lowaltFlags）。
- `app.js` 从 512 行降到 **401 行**（评审基线 1,750）；`map/` 共 5 个模块。
- 实测：车联网 7 辆车、核心网 9 节点、核心网/叠加切换；低空 4 架 UAV、`lowaltPick=4`；
  核心网悬停 AMF tooltip 正常；无 console/page error；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（304 行）apply/focus/scene-config/初始化；
- `app.js` 剩余 ingest/pointer/API 编排（约 400 行）；
- projector 纯函数化与完整 CI。

---

## 38 wave 2 进行中：追踪页目标定位拆分（U9 第二十二步，2026-12-02）

- 新增 `trace/focus.js`（71 行）：`focusTarget`（切 tab/子标签、滚动定位）、`applyFlash`
  （卡片闪烁）、`targetExists`、`resolveTargetId`（事件 target 名归一）。
- 视图工厂改为有序装配：`cardsView → watchView → focusView → stageView`，避免循环依赖。
- `trace.js` 从 304 行降到 **250 行**。
- 拆分中 `cut` 边界再次吞掉后续监听器/控制初始化；已把整段恢复回 `trace.js` 并复测：
  开始→运行中 21 事件、注入 6 阶段、watch 选中/搜索过滤、单步、停止均正常，无 console error。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余 apply/场景配置/初始化（约 250 行）；
- `app.js`（401 行）ingest/pointer/API 编排；
- projector 纯函数化与完整 CI。

---

## 39 wave 2 进行中：画布指针交互拆分（U9 第二十三步，2026-12-02）

- 新增 `map/pointer.js`（约 100 行）：mousemove 悬停（核心网/UAV/幽灵/车辆）、mouseleave、
  click 拾取（核心网跳基础设施、低空选 UAV 并切低空页、车辆选中）。
- 页面通过 `initPointer({ canvas, getState, setSelected, setSelectedUav, pick*, draw,
  healthOf, statusColor, updateLowaltPanel })` 注入；`hover/coreHover` 收进模块局部。
- `app.js` 移除指针监听与 `hover/coreHover` 状态，降到 **321 行**。
- 拆分后 `syncViewSwitch` 仍写 `coreHover`，冒烟报 `coreHover is not defined`；已删除该行并复测：
  核心网悬停 AMF tooltip 正常、画布点击无异常、核心网视图切换正常。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（250 行）apply/场景配置/初始化；
- `app.js` ingest/API/视图切换编排；
- projector 纯函数化与完整 CI。

---

## 40 wave 2 进行中：追踪页合帧调度拆分（U9 第二十四步，2026-12-02）

- 新增 `trace/render.js`（36 行）：`requestAnimationFrame` 合帧、变化键
  （`cursor/step_id/state/pause_reason`）去重、轻量区域每次刷新。
- `trace.js` 从 250 行降到 **226 行**；`connectTrace` 与 `initControls` 均使用
  `render.schedule`。
- 拆分时 `initControls` 调用处仍传裸 `schedule`，页面报 `schedule is not defined`；已改为
  `schedule: render.schedule` 并复测：运行中 22 事件、注入 6 阶段、单步正常。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js` 剩余场景配置/初始化/API（约 220 行）；
- `app.js`（321 行）ingest/API/视图切换编排；
- projector 纯函数化与完整 CI。

### 附：CI 完整流水线（U17，2026-12-02）

- `.github/workflows/ci.yml` 新增 `full` job：Ubuntu + `sumo`/`sumo-tools`、
  `SUMO_HOME=/usr/share/sumo`、`pip install -e ".[dev]"`、完整 `pytest -q`、`scripts/dev_check.py`；
  `static` job 保留无 SUMO 的快速子集。
- YAML 已用 PyYAML 解析校验（jobs: static/full）；GitHub 端尚未实际运行，本地等价门禁为
  `pytest -q`（225 项）+ `dev_check.py`。

---

## 41 wave 2 进行中：追踪页场景绑定拆分（U9 第二十五步，2026-12-02）

- 新增 `trace/scene.js`（33 行）：`applySceneConfig` 负责追踪页标题、场景按钮、攻击组显隐、
  默认攻击类型（A1/U1）、`webConfig` 写回与攻击提示刷新。
- `trace.js` 从 226 行降到 **208 行**；`webConfig` 仍由页面持有，通过 `setWebConfig` 注入。
- 实测：车联网 `traceGroupA` 显示 / `traceGroupU` 隐藏 / 默认 A1；低空相反、默认 U1；
  标题“运行追踪”；无 console error；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js` 剩余 API/toast/初始化（约 200 行）；
- `app.js`（321 行）ingest/API/视图切换编排；
- projector 纯函数化与完整 CI。

---

## 42 wave 2 进行中：视图切换与标签页拆分（U9 第二十六步，2026-12-02）

- 新增 `app/tabs.js`（61 行）：视图切换（路网/叠加/核心网）、右侧标签页（统计/基础设施/
  参与实体/攻击/日志/运行产物）、ARIA 属性、切到隐藏面板时立即刷新。
- 页面通过 `createTabsView({...})` 注入状态与刷新函数；`app.js` 从 321 行降到 **287 行**。
- 实测：运行中 7 辆车、6 个标签切换、核心网 9 节点、低空页 4 架 UAV；无 console/page error；
  两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（208 行）API/toast/初始化；
- `app.js`（287 行）ingest/applyState/API；
- projector 纯函数化。

---
