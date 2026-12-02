# 实施记录：wave 2 收尾（状态/控制/API/纯函数）

> 状态：评审存档（实施日志分册）
> 适用版本：v0.5.x
> 最后核对：2026-12-02 @ 3dd8465
> 读者：追溯 / 后端 / 前端

返回 [实施记录索引](../implementation-log.md)。

---

## 43 wave 2 进行中：主页面快照状态拆分（U9 第二十七步，2026-12-02）

- 新增 `app/state.js`（47 行）：`ingest`（run 切换重置回放/选中、记录历史、实时应用）与
  `applyState`（设置快照、懒加载路网、刷新顶栏/统计/基础设施/攻击/实体/低空/日志、重绘）。
- 通过 `createAppState({...})` 注入状态读写与刷新函数；`app.js` 从 287 行降到 **265 行**。
- 路网加载需要 `computeTransform`，已从 `map/view.js` 暴露。
- 拆分中 `currentRun` 未走注入，页面报 `currentRun is not defined`；已加 `getCurrentRun`
  并复测：运行中 7 辆车、1.9 s、停止正常；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（208 行）API/toast/初始化；
- `app.js`（265 行）API/控制器/初始化；
- projector 纯函数化。

---

## 44 wave 2 进行中：主页面控制拆分（U9 第二十八步，2026-12-02）

- 新增 `app/controls.js`（55 行）：开始/暂停/继续/停止、倍速、攻击类型/幅度、攻击注入表单。
- 通过 `initControls({ getState, api, ingest, markLogKey, pushLogs })` 注入；`app.js` 从 265 行
  降到 **217 行**。
- 实测：开始→运行中 1.3 s、暂停→已暂停、注入→自动暂停、继续→运行中、停止→已停止；
  无 console/page error；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（208 行）API/toast/初始化；
- `app.js`（217 行）API/场景配置/初始化；
- projector 纯函数化。

---

## 45 wave 2 进行中：运行产物/存储展示拆分（U9 第二十九步，2026-12-02）

- 新增 `app/runs.js`（35 行）：`loadStorage`（out 占用/磁盘可用）与 `loadRuns`
  （运行产物列表/事件数/大小/下载链接）；`api` 由调用方注入。
- `app.js` 从 217 行降到 **191 行**。
- 拆分时把 `btnClearLog` 处理器一并带走，布局冒烟报“清屏后回灌 26 条 / clearLogs is not defined”；
  已恢复处理器并复测：清屏 1.8 s 后 0 条。
- 实测：存储条 `out 占用 2.9 GiB（会话 248 · 数据集 26）`、运行产物 50 条、清理预览
  245 项 / 2.7 GiB；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（208 行）API/toast/初始化；
- `app.js`（约 190 行）API/场景配置/初始化；
- projector 纯函数化。

---

## 46 wave 2 进行中：追踪页 API/toast 拆分（U9 第三十步，2026-12-02）

- 新增 `trace/api.js`（26 行）：`api()`（JSON/错误 detail）与 `toast()`；`trace.js` 从 208 行
  降到 **179 行**。
- 拆分时 `cut` 边界把 `summaryOf/cardSelector` 与 `sceneView` 一并带入 `api.js`，页面先后报
  `createSceneView is not defined` / `summaryOf is not defined`；已把两个纯函数与 `sceneView`
  恢复到 `trace.js`，并删除 `api.js` 中的残留。
- 实测：运行中 21 事件、27 个 watch target、停止正常；无 console/page error；
  两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（179 行）初始化/连接装配；
- `app.js`（191 行）API/场景配置/初始化；
- projector 纯函数化。

---

## 47 wave 2 进行中：参与实体/低空上下文拆分（U9 第三十一步，2026-12-02）

- 新增 `app/entities.js`（29 行）：`lowaltContext`（选中 UAV/历史/回放/回调）与
  `renderEntities`（车辆/UAV 行、点选）。
- `app.js` 从 191 行降到 **188 行**。
- 拆分时对象字面量简写被替换成 `getSelectedUav(),` 形式，页面报 `Unexpected token ','`；
  已改为 `selectedUav: getSelectedUav(), ...` 并复测：7 行实体、点选 1 行、停止正常。
- `ui_smoke.py` / `ui_layout_smoke.py` 通过。

### 仍留 U9

- `trace.js`（179 行）初始化/连接装配；
- `app.js`（186 行）API/场景配置/初始化；
- projector 纯函数化。

---

## 48 wave 2 进行中：主页面 API 客户端拆分（U9 第三十二步，2026-12-02）

- 新增 `app/api.js`（16 行）：`fetch` 封装、JSON 解析、非 2xx 提取 `detail`/`error`。
- `app.js` 从 188 行降到 **173 行**；`boot`/`state`/`controls`/`runs`/`tabs` 均复用同一 `api`。
- 实测：硬件信息、实时连接、开始/停止正常；无 console/page error；两个 UI 冒烟脚本通过。

### 仍留 U9

- `trace.js`（179 行）初始化/连接装配；
- `app.js`（173 行）场景配置/初始化装配；
- projector 纯函数化。

---

## 49 wave 2：投影纯函数（U10 部分，2026-12-02）

- 投影的 diff 层已是纯函数：`_diff_rows(prev, rows, key)` / `_diff_struct(prev, cur)`
  只读输入、返回 added/removed/changed；坐标类字段带 0.2 阈值。
- 新增 `tests/test_trace_purity.py`（2 项）：深拷贝输入后调用，断言输入未被修改；
  同时覆盖 0.1 位移不触发变化、`None` 旧值返回空 diff。
- 测试数 **225 → 227**。
- 完整 `(records, sim_state) → frames` 纯函数化仍留作后续：当前 projector 仍以 mixin
  方法读取 `TraceService` 的 targets/ring/sim 状态，重写需要整体改调用方，收益低于风险；
  本轮先把可独立验证的 diff 层锁定为纯函数契约。

### 仍留

- `trace.js`（179 行）初始化/连接装配；
- `app.js`（173 行）场景配置/初始化装配；
- projector 全量纯函数化。

---

## 50 实施收尾核对（2026-12-02）

### 已完成

| 波次 | 内容 | 证据 |
|---|---|---|
| wave 0 | 快照双缓冲/层锁、SSE 错误通道、gzip、空闲静默、真实倍率、脏渲染 | race 0/3；空闲 SSE ≈1.4 B/s；trace 13.2 KiB/s |
| wave 1 | 增量 trace 协议、契约 v3、ARIA/响应式/对比度、低空视图、行差量 | 227 项测试；契约 schema 校验 |
| wave 2 | SessionManager 注入、配置反射、Layer Protocol、TraceService 拆分、前端模块化 | TraceService 1625→489；app.js 1750→173；trace.js 1002→179；map/ 6 模块 |
| wave 3 | 运行产物元数据缓存、CI full job | runs 冷 26 ms→热 5.5 ms（60 目录）；YAML 校验 |
| U10 | diff 层纯函数契约 | `tests/test_trace_purity.py` |

### 明确暂缓

- **仿真独立进程**：按 §8 决策不进入 v0.6（同机单会话、锁与快照已足够）。
- **projector 全量 `(records, state) → frames` 纯函数化**：diff 层已纯函数并测试；
  整体重写需改所有调用方，风险大于收益，留作后续独立改动。
- `trace.js`/`app.js` 的少量初始化装配保留在主文件（均 <180 行）。

### 最终验证

- `pytest -q`：**227 项全绿**
- `scripts/backend_probe.py --case race --attempts 3 --duration 8`：**0/3 复现**
- `ui_smoke.py` / `ui_layout_smoke.py`：通过
- `scripts/dev_check.py`：PASS
- `git diff --check`：通过
