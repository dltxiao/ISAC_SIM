# 总体设计 · Web 与追踪

> 状态：总体设计
> 上级：[总体设计](README.md)
> 来源：由 `01-总体设计.md` 拆分（2026-12-02）

## 8.1 双场景控制台

- 每个场景一个 Web app/端口；顶栏场景按钮互跳，不停止对方；
- 三视图：`路网/空域`、`核心网`、`叠加`；
- 控件：开始/暂停/继续/停止、倍速、攻击注入、运行产物、清理、参数；
- 面板：统计、基础设施、参与实体、攻击、日志、低空、运行产物；
- `/trace` 独立页面，消费增量 trace 流。

## 8.2 REST/SSE

| 端点 | 用途 |
|---|---|
| `GET /api/state` | 主控制台快照 |
| `GET /api/stream` | 主控制台 SSE（内容签名空闲静默、gzip） |
| `GET /api/trace/state` | 追踪页首帧 |
| `GET /api/trace/stream` | 增量 trace（resync/targets/frames/events） |
| `POST /api/session/*` | 开始/暂停/继续/停止/速度 |
| `POST /api/attacks` | 注入攻击 |
| `POST /api/trace/step` | 检查点/tick 单步 |
| `GET /api/runs/{id}/download` | 运行产物 zip |

## 8.3 追踪模型

- `WatchTarget`/`WatchFrame`/`TraceEvent`/`StepFrame`/`Cursor`；
- 目标：scene/sensor/fleet/pc5/detector/core/platform/uav/isac/utm/logi/state/chain/def；
- 阶段条：当前攻击 S0–S5、证据、点击定位；
- 增量协议：首帧 `resync`，后续 `targets/frames/events`；重帧 2 Hz 节流；3 s 无数据标记过期；
- 回放：低空前端 120 s 瘦快照；服务端回放/trace.jsonl 未实现；
- 导出：运行产物 zip；trace 单独导出未实现。

## 8.4 前端工程

- 原生 ES Module，无构建/CDN；
- `app/`（主页面）、`map/`（画布）、`panels/`（面板）、`core/`（共享）、`trace/`（追踪）；
- 主页面与追踪页共享 `core/` 的格式化/状态/战役名/SSE；无重复实现；
- 性能：差量 patch、2 Hz 重面板、空闲 DOM 0 变更。
