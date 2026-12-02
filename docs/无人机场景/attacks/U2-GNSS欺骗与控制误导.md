# U2 · GNSS 欺骗 + 控制指令误导

> 状态：无人机场景
> 上级：[无人机攻击索引](README.md) · [无人机场景 05](../05-攻击与防御.md)
> 公共：[攻击框架](../../总体设计/05-攻击与防御框架.md)

## 1 目标

通过 GNSS 偏差使导航估计偏移，再叠加伪 C2 指令，造成偏航/误降/RTL。

## 2 注入点

- `sensing.gnss` / UAV 导航输入；
- C2 指令/回执（伪指令或重放）；
- 可选链路干扰放大偏差。

## 3 因果链

```text
GNSS 偏差
  → 导航偏移（UAV 层）
  → 多源不一致（ISAC/UTM）
  → 伪 C2
  → 围栏/RTL/任务偏差
```

## 4 阶段

| 阶段 | 事件 | 暂停边界 |
|---|---|---|
| S0 | 注入开始 | after_scheduler |
| S1 | GNSS 偏差出现 | after_layer:uav |
| S2 | 导航估计偏移 | after_layer:uav |
| S3 | 多源不一致/告警 | after_layer:isac/utm |
| S4 | 伪 C2/围栏/RTL | after_tick |

## 5 真值与检测

- truth：`gnss_spoof`/`brake_inject`（按实现）与阶段参数；
- 观测：`sensing.gnss`、`uav.telemetry`、`isac.tracks`、`utm.*`、`uav.c2`、`task.state`；
- 多源一致性（GNSS vs ISAC vs UTM）是关键检测证据。

## 6 复现

```bash
python -m isacsim web --scene lowalt
# 注入 U2，调整 GNSS 偏差与伪指令幅度
```

## 7 边界

- 不直接改 UAV 世界坐标；只经导航/控制输入生效；
- 偏差应在合理范围内，避免物理不可达。
