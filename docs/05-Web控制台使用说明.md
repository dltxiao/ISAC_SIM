# Web 控制台使用说明

## 1 启动

```bash
# 日常重启（推荐；自动停旧进程并探活两个场景）
./sim_start.sh --host 127.0.0.1 --port 8080 --lowalt-port 8081
# 或直接启动
.venv/bin/python -m isacsim web --dual --host 127.0.0.1 --port 8080 --lowalt-port 8081
```

浏览器打开：车联网 `http://127.0.0.1:8080`，低空无人机 `http://127.0.0.1:8081`。
两个场景是独立进程/端口，可同时运行；顶栏系统名后的两个场景按钮可互相跳转，不会停止另一场景。


- 浏览器不在本机时：`ssh -L 8080:127.0.0.1:8080 <用户>@<主机>`，再访问本地 `http://127.0.0.1:8080`。
- 需要局域网直接访问时：`--host 0.0.0.0`（内网演示可接受；公网需自行加反向代理与鉴权）。
- 端口冲突：换 `--port`/`--lowalt-port`；启动失败会在终端打印原因。
- 单场景：`isacsim web --scene lowalt --port 8081`（另一场景端口用 `--peer-port` 指定）。

## 2 页面结构

```
┌ 顶栏：运行状态 / 仿真时间 / 倍速 / 在线车辆 / 开始 暂停 继续 停止 ├
├──────────────────────────────┬──────────────────────────────────────────┤
│ 地图画布                      │ 参与实体 │ 统计 │ 网络/平台 │ 攻击编排 │ 事件日志 │ 运行产物 │
│  · 车道、路口、信号灯          │                                          │
│  · 车辆（朝向、类型、被攻击标记）│                                          │
│  · RSU/gNB 与覆盖             │                                          │
│  · 悬停查看实体详情            │                                          │
└──────────────────────────────┴──────────────────────────────────────────┘
```

## 2.1 低空页面（独立端口）

低空控制台与车联网分开启动、分开观测，页面顶部提供三个视图：

- **空域**：默认；2.5D 航路/围栏/起降场/投放点/UAV/ISAC 覆盖；
- **核心网**：5G-A 核心网/平台拓扑；
- **叠加**：半透明核心网拓扑叠在空域图上。

图右侧的高度刻度为 **z 高度（m，对地）**，当前空域上限 300 m；UAV 的实时高度同时显示在
标签（如 `UAV-02 · 86m`）、右侧“低空”状态卡和高度/电量/速度曲线中。
图边缘的圆弧是 **ISAC/gNB 的覆盖半径圆**（`range_m`）被视口裁切后的部分，不是航路或围栏；
图例和右上角图层说明均已标注“圆弧 = 覆盖半径”。

## 3 三项需求的落点

### 3.1 参与实体

- 画布实时绘制 SUMO 车辆（按 `length×width` 与朝向），RSU/gNB 带覆盖圈；
- 颜色：普通车浅灰、大型车深灰、被攻击车辆琥珀色并带光环；
- "参与实体"页：车辆总数/普通车/大型车/被攻击数 + 车辆表（ID、类型、速度、标记）；
- 悬停显示详情；点击在画布上高亮；
- 一致性：任一时刻画布车辆集合等于 `traci.vehicle.getIDList()`。

### 3.1.1 左侧核心网叠加视图

画布左上角提供 `路网 | 叠加 | 核心网` 三段切换，默认“叠加”：

- 叠加：路网压暗，右下角显示核心网拓扑；gNB 保持地图真实位置，用 N2 连到 AMF；
- 核心网：隐藏路网，拓扑放大居中；
- 颜色：绿=健康、橙=繁忙、红=拥塞/异常、灰=未知；节点右上角同时有 ✓/!/× 符号；
- 悬停节点显示状态、原因、负载；点击节点跳到“网络/平台”tab；
- 右上角图例可对照颜色；
- 默认阈值：load ≥60% 橙、≥85% 红；error ≥1% 橙、≥5% 红；latency ≥0.7×预算橙、≥1.0×红；`route_override`、`audit_gap`、`control burst`、`unsubscribe` 等直接红/橙。

更细的口径见 [核心网状态可视化设计](12-核心网状态可视化设计.md)。

### 3.2 统计（口径写死）

| 指标 | 定义 |
|---|---|
| **数据总量** | 本次运行已发出的记录数与落盘字节数（按流分列），单位 条 / MB |
| **单体攻击** | 单实体/单层原语的实例数；下方小字为这些原语实际改写的记录数 |
| **跨层攻击** | A1–A10 剧本实例数，按类型分列；显示进行中/已完成 |
| **告警** | 参考检测器告警总数与异常实体去重数；分规则见"事件日志" |
| **检测时延** | `ingest→decide` 的 P50/P95/P99（毫秒），n 为样本数 |
| **真值事件** | 本次运行落盘的真值事件数，用于与 UI 计数对账 |

停止后可用 `wc -l out/web/<run_id>/v2x.cam.jsonl` 与页面记录数对账。

### 3.2.1 网络/平台

- 核心网：附着/注册、PDU 会话、UPF 流、AMF 接收/拒绝、NEF token/订阅、Bus 待处理；
- 平台：Ingest QPS/总数、token、活跃订阅、云控下发、审计序列/抑制数；
- 防御：`defense.action` 最近动作、目标、结果、时延；
- 攻击链：`chains.json`/检测器快照中的链、根因、置信度、节点。

### 3.3 过程控制

| 控件 | 行为 | 约束 |
|---|---|---|
| 开始 | 启动 SUMO 与会话，进入 running | 已有会话时返回 409 |
| 暂停 | 仿真线程停在当前步，SUMO 保活 | 仅 running 可用 |
| 继续 | 从暂停点继续 | 仅 paused 可用 |
| 停止 | 关闭 TraCI、结束 SUMO、刷盘、归档 | 幂等 |
| 时长 | 场景仿真时长（5–600 s） | 开始前设置 |
| 倍速 | 0.5×–8×，实时节拍 | 高倍速下仍按步发射，不会丢记录；**单机实际上限约 2.5–3×**（单步计算/落盘/trace 已饱和），8× 是标称值而非保证值 |
| 注入攻击 | 类型/数量/强度/时长/延迟 | 仿真未运行返回 409 |

### 3.4 运行追踪页

`/trace` 顶栏可直接 **开始 / 冻结 / 继续 / 停止**，不需要先回主控制台。开始使用默认 seed 11、1× 和当前会话时长。

追踪页的“攻击注入”条提供 A1–A10 下拉选择、强度滑杆和时长，点“注入”即可：

- 若仿真正在运行，注入前会自动冻结，保证能停在 S0；
- 注入后点“下一步”从 S0 开始按 profile 单步；
- 冻结/继续/停止与主控制台共享同一会话，两个页面状态一致。

主控制台不再提供“复位”按钮；需要重新运行时，依次点“停止 → 开始”即可。

## 4 攻击编排

- **跨层剧本**：A1–A4 官方剧本；A5 信令风暴、A6 切片/QoS、A7 UPF/N6、A8 NEF/订阅、A9 平台云控、A10 跨层隐蔽组合。
- **单体原语**：伪造感知目标、雷达距离偏置、回波删除、DENM 洪泛、链路干扰、标识克隆、制动注入、GNSS 欺骗。
- 数量 1–20，多实例按 2 s 间隔错峰启动；同一运行可多次注入。
- 强度影响幅度（幽灵数量/附加负载/偏置/伪造速率/干扰强度），包络判定写入真值。

## 5 运行产物与空间清理

入口：「运行产物」标签页 → 右上角 **清理历史数据…**。

弹窗里先看四项占用（`out/` 总量、磁盘可用、控制台会话、数据集），再定策略：

| 决策 | 含义 |
|---|---|
| 清理范围 | 「控制台会话」= `out/web/<run>`；「数据集/实验」= `out/` 下含运行子目录的实验根（整目录删除） |
| 每类保留最近 N 项 | 按修改时间排序，两个范围各自保留 N 项；默认 3 |
| 只清理早于 N 天 | 可选；与"保留 N 项"是**同时满足**才删除，偏保守 |
| 清空所选范围 | 跳过前两条，删除该范围全部条目（受保护项除外） |

弹窗顶部还有三个快捷预设：**保留最近 3 次**、**保留近 7 天**、**全部清空**，点选后仍会先出预览。

预览会列出将删除的条目、大小、修改时间，并显示合计可释放空间。确认框勾选后才会启用
「删除并释放空间」；删除在后台线程执行，弹窗显示进度，完成后自动刷新列表与占用。

保护规则：

- 正在运行/暂停的 Web 会话目录始终跳过；
- `out/web.pid` 指向的存活服务，其最新会话会被保护（CLI 与 Web 共用）；
- Web 会话的下载缓存 `<run>.zip` 与目录一并统计、一并删除；
- 只动 `out/` 下识别出的运行目录；日志、截图、`nidd_*` 导出目录不在范围内；
- 删除不可恢复，确认框是唯一的"撤销点"。

等价 CLI（默认只预览）：

```bash
.venv/bin/python -m isacsim clean --keep 3                 # 预览
.venv/bin/python -m isacsim clean --keep 3 --yes           # 执行
.venv/bin/python -m isacsim clean --keep 0 --include-batches --yes
```

## 6 API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/hardware` | 核数、内存、磁盘、SUMO 版本、容量估算 |
| GET | `/api/state` | 当前快照（实体/统计/攻击/告警） |
| GET | `/api/stream` | SSE，约 6.7 Hz 推送快照 |
| POST | `/api/session/start` | `{seed,duration,speed,scene}` |
| POST | `/api/session/pause|resume|stop` | 生命周期 |
| POST | `/api/session/speed` | `{speed}` |
| POST | `/api/attacks` | `{type,count,amplitude,duration,start}` |
| DELETE | `/api/attacks/{id}` | 中止 |
| GET | `/api/net` | 路网几何（车道/路口/信号灯/边界） |
| GET | `/api/core` | 语义核心网状态 |
| GET | `/api/platform` | 语义平台状态 |
| GET | `/api/chain` | 最近链与链数量 |
| GET | `/api/defense` | 最近防御动作 |
| GET | `/api/runs` | 历史运行与大小 |
| GET | `/api/runs/{id}/download` | 下载 zip |
| GET | `/api/storage` | `out/` 占用、磁盘余量、会话/数据集数量 |
| POST | `/api/storage/plan` | 按策略预览：`{scope,keep,older_than_days,all}` |
| POST | `/api/storage/cleanup` | 执行清理（需 `confirm:true`），后台任务 |
| GET | `/api/storage/cleanup` | 清理进度：`state/total/done/removed/freed_bytes/errors` |

> 历史 Web 会话写入 `out/web/`，不会自动轮转；页面内清理见 §5，CLI 口径见
> [环境与依赖 §4.1](00-环境与依赖.md#41-清理开发产物)。

示例：

```bash
curl -X POST localhost:8080/api/session/start -H 'Content-Type: application/json' \
     -d '{"seed":11,"duration":60,"speed":2}'
curl -X POST localhost:8080/api/attacks -H 'Content-Type: application/json' \
     -d '{"type":"A3","count":2,"amplitude":0.7,"duration":10}'
curl localhost:8080/api/state | jq '.attacks, .alert_total, .latency_ms'
# 清理：先预览，再确认执行
curl -X POST localhost:8080/api/storage/plan -H 'Content-Type: application/json' \
     -d '{"scope":["web"],"keep":3}'
curl -X POST localhost:8080/api/storage/cleanup -H 'Content-Type: application/json' \
     -d '{"scope":["web"],"keep":3,"confirm":true}'
curl localhost:8080/api/storage/cleanup | jq '{state,done,total,freed_bytes}'
```

## 7 故障处理

| 现象 | 原因 | 处理 |
|---|---|---|
| 点开始无反应/状态 error | SUMO 启动失败 | 看页面日志与 `out/web/<run>/log/sumo.log` |
| 端口占用 | 已有实例 | 换端口或结束旧进程 |
| SSE 断开 | 网络/休眠 | 自动重连；开始按钮仍可用 REST |
| 停止后仍有 SUMO | 进程异常退出路径 | `pkill -f "sumo/bin/sum[o]"` |
| 车辆数为 0 | 运行前 1 s 内车辆尚未发车 | 等待 1–2 s |

## 8 自动化检查

```bash
# 需先启动控制台
.venv/bin/python scripts/ui_smoke.py
.venv/bin/python scripts/ui_cleanup_smoke.py     # 清理弹窗：预览/交互，不删除
```

无头浏览器会依次验证：页面加载、开始、画布出现车辆、注入攻击后计数上升、网络/平台视图出现、暂停、停止，并在 `out/ui_smoke.png` 留下截图；任何前端 console 错误都会使其失败。

`ui_cleanup_smoke.py` 只打开清理弹窗、检查预览与禁用逻辑，然后按 Esc 关闭，不执行删除。

## 9 设计边界

- Web 显示的是**运维视图**，包含真值计数；检测器只读观测流，不读真值。
- 单会话单用户；多浏览器共享同一状态。
- 前端无构建步骤、无 CDN 依赖，离线可用。
