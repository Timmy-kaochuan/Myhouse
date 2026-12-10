"""孔板/气膜孔元件：全面对齐 Flowmaster "Cd Discrete Loss" 口径
（2026-12-10 用户确认：唯一口径，不再提供教科书/K 驱动选项）。

适用场景：
- 气膜孔（film cooling holes）：冷却腔 -> 叶外主流（下游接压力边界节点）；
  成排同径孔用 count 合并建模；
- 冲击孔（impingement holes）：内腔 -> 内腔，两端均接内部节点；
- 尾缘劈缝（trailing edge slot）：以等效喉部面积建模。

气体（Flowmaster Cd Discrete Loss 语义，实现见
solver/steady.py::_orifice_mass_flow）：
  mdot = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1·Z))
  P_t1    = arm1 总压 = 上游节点静压 + 孔口动压头 ρ(Q/A)²/2（+旋转增压）
  P_stat2 = arm2 静压 = 下游节点静压
  T_t1    = arm1 总温
即驱动压差 = 节点静压差 + 孔口动压头（射流出口动压全额回收）。
与 FM 三点对标：同 Cd 偏差 -8.0%/+1.8% 内。已知局限（经完整数值验证，
FM 口径固有、两边共有）：动压正反馈增益 Cd²，闭环放大 1/(1-Cd²)；
FM 自身同配置重复运行解漂移 ~1.4%（其元件方程与内部喉部 Bernoulli
联立后近乎恒等，解为迭代路径快照）。对 FM 交数时请注明口径与
±8% 非确定性带宽。

不可压液体：Q = Cd·A·sqrt(2·Δp/ρ)，Cd 为综合流量系数
（气膜孔典型 0.6~0.8，含倾角/入口圆角/压比影响）。

Cd 取值约束：Cd=1 时元件方程退化无唯一解（流量被自身动压头驱动，
反馈增益→1，FM 同配置解漂移即源于此），故要求 0 < Cd < 1。
"""

import math

from flowturbine.core.components.base import Component


class Orifice(Component):
    """孔板/气膜孔：Cd·A 节流特性（Flowmaster Cd Discrete Loss 口径）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float = 0.0005, Cd: float = 0.7,
                 count: int = 1) -> None:
        super().__init__(component_id, upstream, downstream)
        if diameter <= 0 or not (0.0 < Cd < 1.0) or count < 1:
            raise ValueError("要求 diameter>0, 0<Cd<1, count>=1")
        self.diameter = diameter  # 单孔直径 [m]
        self.Cd = Cd              # 综合流量系数 [-]
        self.count = count        # 并联孔数 [-]
        self.area = count * math.pi * diameter ** 2 / 4  # 总喉部面积 [m^2]

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """给定体积流量 [m^3/s] 的孔口压降 [Pa]（非负）。

        Cd·A 节流特性：ΔP = ρ(Q/(Cd·A))²/2。
        """
        v = abs(flow_rate) / (self.Cd * self.area)
        return 0.5 * fluid.density * v * v

    def velocity(self, flow_rate: float) -> float:
        """喉部名义流速 [m/s]（流量/总面积，未除 Cd）。"""
        return abs(flow_rate) / self.area

    def flow_at(self, dp: float, fluid) -> float:
        """解析反演孔口方程（零迭代精确解，带方向）。

        Q = Cd·A·sqrt(2|dp|/ρ)。
        """
        q = self.Cd * self.area * math.sqrt(2.0 * abs(dp) / fluid.density)
        return math.copysign(q, dp)
