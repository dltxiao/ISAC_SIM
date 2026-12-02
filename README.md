# 5GA通感一体跨层攻击模拟演示平台

当前版本：**v0.5.0**（见 [CHANGELOG](CHANGELOG.md)）

> v0.5 实现：系统更名为“5GA通感一体跨层攻击模拟演示平台”，Web 拆分为车联网/低空
> 两个独立进程/端口，顶栏场景按钮互跳且互不停止；v0.4 的低空场景 `profile=iov/lowalt/mixed`
> 三态；`lowalt` 不依赖 SUMO，使用原生 3D `AirspaceBackend`。概要设计见
> [低空无人机场景概要设计](docs/13-低空无人机场景概要设计.md)，实现级设计见
> [低空无人机场景详细设计](docs/14-低空无人机场景详细设计.md)。当前已落地
> 配置/世界/UAV/ISAC/Uu/UTM/物流/状态/U1–U6/链/防御纵切，以及 UTM 4D 调配、
> `/trace` 低空目标与 Web 2.5D 选中/回放/图表面板；任务1的认证/加密指标
> 不在该设计范围。

单机运行的车联网（V2X）与低空无人机跨层攻防模拟平台：**SUMO 车流 / 原生 3D 空域 + 自研感知/通信/认证/控制层 + 语义级 5G-A 核心网 + 跨层攻击剧本 + 独立真值 + 双场景 Web 控制台 + 事件级评估**。

面向任务②"动态安全威胁建模与协同防御研究"的核心指标：

| 指标 | 本环境提供的能力 |
|---|---|
| 攻击识别率 ≥99% | 事件级真值、可检出包络、4 类跨层攻击剧本、盲测切分 |
| 误检率 ≤1% | 难负样本（遮挡/切换/故障/真实急刹/GNSS 退化）、正常场景批量生成 |
| 算法时延 ≤100ms | 发射/到达/判决时间戳、流式接口、P50/P95/P99 报表 |
| 4 类官方攻击 | 感知篡改→拥塞、物理欺骗+控制误导、跨层隐蔽、双因素仿冒 |

## 快速开始

```bash
# 1. 安装（无需 root）
python3 -m venv .venv
.venv/bin/pip install -e ".[dev,dataset]"

# 2. 生成路网（首次或修改 assets 后）
./scripts/build_net.sh

# 3. 查看硬件与容量包络
.venv/bin/python -m isacsim info

# 4. 启动双场景控制台（两个独立进程/端口）
# 日常重启推荐用脚本（会停旧进程、等端口释放、探活两个场景）：
./sim_start.sh --port 8080 --lowalt-port 8081
# 或直接启动：
.venv/bin/python -m isacsim web --dual --port 8080 --lowalt-port 8081
# 车联网控制台：http://127.0.0.1:8080
# 低空控制台：  http://127.0.0.1:8081
# 也可单场景启动：isacsim web --scene lowalt --port 8081

# 5. 命令行跑一条攻击
.venv/bin/python -m isacsim run -a A3 --duration 20 --out out
# 低空场景（无需 SUMO）
.venv/bin/python -m isacsim run -c configs/scenes/lowalt_logistics.yaml --duration 60 --out out
# 低空 U2：设备侧通过、UTM 侧拒绝
.venv/bin/python -m isacsim run -c configs/scenes/lowalt_logistics.yaml -a U2 --duration 30 --out out

# 6. 批量生成并评估
.venv/bin/python -m isacsim batch --out out/ds --attacks 300 --normal 300 --duration 15 --workers 16 --no-streams
# 低空批量（U1–U6）
.venv/bin/python -m isacsim batch -c configs/scenes/lowalt_logistics.yaml --out out/ds_la --attacks 60 --normal 60 --types U1,U2,U3,U4,U5,U6 --duration 30 --workers 8
# 正常集默认注入 9 类合法运维动作；--no-ops 可关掉（旧口径）
.venv/bin/python -m isacsim eval --runs out/ds

# 7. 导出低空跨层窗口（供原型/模型消费）
.venv/bin/python -m isacsim export-lowalt --input out/<run_id> --out out/ds_lowalt --window 5
# 图快照（NPZ，供 STGNN/原型）
.venv/bin/python -m isacsim export-lowalt --input out/<run_id> --out out/graph_lowalt --format graph
# 时序图张量（T×N×F / T×2×E）
.venv/bin/python -m isacsim export-lowalt --input out/<run_id> --out out/graphseq_lowalt --format graph-seq

# 8. 清理旧 Web 会话（默认只预览，--yes 才删除）
.venv/bin/python -m isacsim clean --keep 3
```

## 运行追踪页（v1.3）

双场景控制台启动后，分别打开 **`http://127.0.0.1:8080/trace`**（车联网）和 **`http://127.0.0.1:8081/trace`**（低空）：

- 左侧 watch 树、中间实时卡片、右侧 trace 事件、底部时间轴；
- 不注入攻击时展示 3 RSU + gNB 目标列表、车队、PC5、检测器，以及 5G 核心网/平台节点状态；
- 右侧事件栏包含 `core.nas`/`core.session`/`app.*`/`defense.action`，A5 的洪泛事件自动聚合；
- 追踪页可按 A1–A10 的 profile 单步：A1 从 S1 开始，A2–A10 从 S0 开始，按攻击链停在 scheduler/core/platform/tick 边界；
- A3/A10 的 `radar.echo/track`、A4 的 `v2x.cam.clone`、A6 的 `v2x.cpm.degraded`（按 UE 的 CPM 接收降级）、A7 的 `v2x.cpm.forged` 已投影到事件栏；
- 核心网卡片包含 UE、PDU 会话（DNN/5QI）、UPF 流表（TEID/路由），平台卡片包含 token 与订阅；
- 追踪页顶栏可直接“开始/冻结/继续/停止”，不需要先回主控制台；
- 顶栏下方“攻击注入”条按场景选择 A1–A10（车联网）或 U1–U6（低空）、强度、时长后点“注入”；运行中注入会自动冻结；
- 点“下一步”按对应 S0–S5/S4 检查点观察注入、跨层后果、告警；A1 从 S1 开始；
- 第一版范围与已知限制见 [运行追踪 v1 实现说明](docs/trace/10-v1实现说明.md)；最新状态见 [当前实现状态](docs/trace/12-当前实现状态.md)。

## 组成

| 模块 | 说明 |
|---|---|
| `isacsim/world/` | SUMO 后端（TraCI 订阅、动态增删、制动执行器）、几何工具 |
| `isacsim/layers/` | 感知（回波/点迹/目标列表/GNSS）、V2X（CAM/CPM/DENM/SPaT、CBR/DCC）、Uu（gNB 覆盖驱动）、语义核心网、认证指纹、ADAS 控制、任务、图快照 |
| `isacsim/layers/core/` | AMF/SMF/UPF/NEF/UDM/AUSF 语义状态机、CoreBus、注册/鉴权/PDU 会话/QoS/TEID |
| `isacsim/world/airspace.py` | 原生 3D 空域、UAV 运动学/任务状态机/能量/围栏 |
| `isacsim/layers/uav.py` / `uav_nav.py` | UAV GNSS/遥测/RID/C2/链路；导航/指令仲裁 |
| `isacsim/layers/lowalt_sensing.py` | ISAC 3D 检测、航迹生命周期、1 Hz 延迟上报 |
| `isacsim/layers/utm.py` / `utm_deconflict.py` / `logistics.py` | 飞行计划/围栏/4D 调配；订单/投放 |
| `isacsim/layers/lowalt_state.py` / `lowalt_chain.py` / `lowalt_defense.py` | 三层状态、链、分层防御 |
| `isacsim/layers/platform/` | API/IAM/订阅/Ingest/云控/审计，输出 `app.*` 流 |
| `isacsim/attacks/` | A1–A10/U1–U6 跨层剧本 + 8 类单体原语 + 运行时调度器 |
| `isacsim/truth/` | 事件级真值（与检测隔离） |
| `isacsim/detect/` | 参考检测器（分域规则 + 跨层关联）+ 告警级链构建器 |
| `isacsim/eval/` | 告警聚类、事件匹配、Wilson 置信区间、链级指标、Markdown 报表 |
| `isacsim/batch/` | 多进程数据集生成 |
| `isacsim/io/` | 原生 JSONL/Parquet、pcapng、5G-A-NIDD 适配器 |
| `isacsim/web/` | FastAPI + SSE + Canvas 控制台；网络/平台/防御/链视图 |
| `isacsim/trace/` | Watch/Trace 数据层、检查点单步、运行追踪页后端 |

## 文档

- [环境与依赖](docs/00-环境与依赖.md)
- [系统架构与数据流](docs/01-系统架构与数据流.md)
- [跨层攻击剧本目录](docs/02-跨层攻击剧本目录.md)
- [指标测量与评估口径](docs/03-指标测量与评估口径.md)
- [算力包络与性能预算](docs/04-算力包络与性能预算.md)
- [Web 控制台使用说明](docs/05-Web控制台使用说明.md)
- [快速上手与演示](docs/06-快速上手与演示.md)
- [实现原理与数据生成](docs/07-实现原理与数据生成.md)
- [WSL 局域网访问](docs/08-WSL局域网访问.md)
- [攻击实现解析（A1–A10）](docs/attacks/README.md)
- [通信层扩展评估](docs/09-通信层扩展评估.md)
- [通信层语义级拓展详细设计](docs/10-通信层语义级拓展详细设计.md)
- [v0.3.0 验收报告](docs/11-v0.3.0验收报告.md)
- [核心网状态可视化设计](docs/12-核心网状态可视化设计.md)
- [低空无人机场景概要设计（任务2，v0.4 规划）](docs/13-低空无人机场景概要设计.md)
- [低空无人机场景详细设计（任务2，v0.4 规划）](docs/14-低空无人机场景详细设计.md)
- [前端设计评审与重构建议](docs/15-前端评审与重构建议.md)
- [后端设计与实现评审（2026-12-01）](docs/16-后端设计与实现评审-2026-12-01.md)
- [前后端评审汇总与统一意见（2026-12-01）](docs/17-前后端评审汇总与统一意见-2026-12-01.md)
- [运行追踪与单步设计](docs/trace/README.md)
- [运行追踪 v1 实现说明](docs/trace/10-v1实现说明.md)
- [运行追踪 v2 完善规划](docs/trace/11-v2完善规划.md)
- [当前实现状态](docs/trace/12-当前实现状态.md)
- [更新记录](CHANGELOG.md)

## 重要边界

- **参考检测器不是项目交付物**：它是验证"环境可用、指标可达"的基线，最终检测模型由合作单位提供；接口与数据格式对其开放。
- **核心网是语义级**：AMF/SMF/UPF/UDM/AUSF 为进程内状态机，不是 Open5GS/真实协议栈，不承诺 pcap/DPI 兼容；边界见 [详细设计](docs/10-通信层语义级拓展详细设计.md)。
- 感知为**参数化数值模型**（回波参数/点迹/目标列表），不做电磁仿真与图像渲染；"伪造停止牌"以目标级实现。
- 真值只由生成器产出，检测侧不可读；Web 上的真值视图仅供运维演示。
