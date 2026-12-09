"""阀门元件：Kv 流量系数 + 线性开度特性（试点版）。"""

import math

from flowturbine.core.components.base import Component


class Valve(Component):
    """阀门。Kv 定义：阀全开、压降 1 bar 时通过的水流量 [m^3/h]。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 kv: float, opening: float = 1.0) -> None:
        super().__init__(component_id, upstream, downstream)
        self.kv = kv            # m^3/h @ 1 bar
        self.opening = opening  # 0~1，线性特性

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """压降 [Pa]：dp = (Q/Kv_eff)^2 * 1e5 * (rho/rho_water)。

        Kv 以水为基准，非水工质按密度修正。
        """
        if flow_rate == 0:
            return 0.0
        if self.opening <= 0:
            return math.inf  # 全关：不允许通过
        kv_eff = self.kv * self.opening
        q_h = abs(flow_rate) * 3600.0  # m^3/h
        return 1e5 * (q_h / kv_eff) ** 2 * (fluid.density / 1000.0)

    def flow_at(self, dp: float, fluid) -> float:
        """给定压降求流量；全关时任何有限压降下流量为 0。

        解析反演：Q = Kv_eff/3600 · sqrt(|dp|/(1e5·ρ/1000))，零迭代。
        """
        if self.opening <= 0:
            return 0.0
        q = (self.kv * self.opening / 3600.0) * math.sqrt(
            abs(dp) / (1e5 * fluid.density / 1000.0))
        return math.copysign(q, dp)
