# 无人机攻击设计（U1–U6）

> 状态：无人机场景
> 适用版本：v0.5.x
> 最后核对：2026-12-02 @ 3dd8465
> 读者：后端 / 攻击剧本作者 / 验收

U1–U6 是无人机场景的跨层攻击。通用机制（AttackSpec、调度器、阶段、链、防御）见
[总体设计 05](../../总体设计/05-攻击与防御框架.md)；场景总表/检查点见
[无人机场景 05](../05-攻击与防御.md)。

| 编号 | 名称 | 主要注入面 | 链 |
|---|---|---|---|
| U1 | 感知篡改→幽灵航迹/C2 拥塞 | ISAC 目标列表 | isac→utm→uav→mission/logi |
| U2 | GNSS 欺骗+控制误导 | GNSS/C2 | gnss→uav→isac/utm→uav→mission |
| U3 | C2 重放+遥测掩盖 | C2/遥测 | c2→uav→telemetry→isac/utm→mission |
| U4 | 双因素仿冒（RID/证书/指纹） | 身份/RID | auth/rid→uav/utm→mission |
| U5 | 复合 U2+U3 | GNSS+C2 | 共享 uav 节点 |
| U6 | 复合 U1+A9 | ISAC+平台 | 共享 utm/platform 节点 |

单篇：

- [U1 感知篡改→幽灵航迹](U1-感知篡改幽灵航迹.md)
- [U2 GNSS 欺骗+控制误导](U2-GNSS欺骗与控制误导.md)
- [U3 C2 重放+遥测掩盖](U3-C2重放与遥测掩盖.md)
- [U4 双因素仿冒](U4-双因素仿冒.md)
- [U5 GNSS 与 C2 复合](U5-GNSS与C2复合.md)
- [U6 幽灵航迹与平台越权复合](U6-幽灵航迹与平台越权复合.md)
