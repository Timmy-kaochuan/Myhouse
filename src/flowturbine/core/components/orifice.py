"""孔板/气膜孔元件：不可压孔口方程。

适用场景：
- 气膜孔（film cooling holes）：冷却腔 -> 叶外主流（下游接压力边界节点）；
  成排同径孔用 count 合并建模；
- 冲击孔（impingement holes）：内腔 -> 内腔，两端均接内部节点；
- 尾缘劈缝（trailing edge slot）：以等效喉部面积建模。

孔口方程（不可压液体）：Q = Cd·A·sqrt(2·Δp/ρ)，Cd 为综合流量系数
（气膜孔典型 0.6~0.8，含倾角/入口圆角/压比影响）。

气体采用 Flowmaster "Cd Discrete Loss" 语义（经用户确认以 Flowmaster
定义为准）：mdot = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1))，
驱动 = 节点静压差 + 孔口动压头 ρ(Q/A)²/2（射流出口动压全额回收，
arm2 静压 = 下游节点静压），见 solver/steady.py::_orifice_mass_flow。
同 Cd 下气体流量比"静压→静压"教科书口径偏大，属两软件口径差异。
"""

import math

from flowturbine.core.components.base import Component


class Orifice(Component):
    """孔板/气膜孔：Cd·A 节流特性。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float = 0.0005, Cd: float = 0.7,
                 count: int = 1) -> None:
        super().__init__(component_id, upstream, downstream)
        if diameter <= 0 or Cd <= 0 or count < 1:
            raise ValueError("要求 diameter>0, Cd>0, count>=1")
        self.diameter = diameter  # 单孔直径 [m]
        self.Cd = Cd              # 综合流量系数 [-]
        self.count = count        # 并联孔数 [-]
        self.area = count * math.pi * diameter ** 2 / 4  # 总喉部面积 [m^2]

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """给定体积流量 [m^3/s] 的孔口压降 [Pa]（非负）。"""
        v = abs(flow_rate) / (self.Cd * self.area)
        return 0.5 * fluid.density * v * v

    def velocity(self, flow_rate: float) -> float:
        """喉部名义流速 [m/s]（流量/总面积，未除 Cd）。"""
        return abs(flow_rate) / self.area

    def flow_at(self, dp: float, fluid) -> float:
        """解析反演孔口方程：Q = Cd·A·sqrt(2|dp|/ρ)，零迭代精确解。"""
        q = self.Cd * self.area * math.sqrt(2.0 * abs(dp) / fluid.density)
        return math.copysign(q, dp)
