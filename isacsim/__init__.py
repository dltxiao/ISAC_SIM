"""5GA通感一体跨层攻击模拟演示平台（代码包名保持 isacsim）。"""

__version__ = "0.5.0"
SCHEMA_VERSION = "isacsim.record/2"
GENERATOR_VERSION = f"isacsim-{__version__}"

# 固定仿真时间零点：2024-11-05T21:40:00Z（东八区 11-06 05:40），便于跨域对齐与复算
T0_NS = 1_730_842_800_000_000_000
