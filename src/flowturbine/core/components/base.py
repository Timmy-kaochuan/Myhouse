"""管网元件基类。"""

import math

from scipy.optimize import brentq


class Component:
    """所有管网元件的公共基类。"""

    def __init__(self, component_id: str, upstream: str, downstream: str) -> None:
        self.component_id = component_id
        self.upstream = upstream      # 入口节点
        self.downstream = downstream  # 出口节点

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """给定体积流量 [m^3/s] 下的压降 [Pa]（非负值），由子类实现。

        要求：压降随 |流量| 单调递增。
        """
        raise NotImplementedError

    def flow_at(self, dp: float, fluid) -> float:
        """给定沿程压降 dp = p_up - p_down [Pa]，求流量 [m^3/s]。

        正值表示从上游流向下游。对单调的 pressure_drop 曲线做数值反演：
        先倍增流量上界确定区间，再用 brentq 求根。任意满足
        "压降随 |流量| 单调递增" 的元件均可复用此通用实现。
        """
        if dp == 0:
            return 0.0
        target = abs(dp)

        def f(q: float) -> float:
            return self.pressure_drop(q, fluid) - target

        # 上界倍增搜索；缓存上次的上界，相邻调用（如雅可比差分）直接命中
        hi = getattr(self, "_flow_hi_cache", 1e-9)
        found = False
        for _ in range(80):
            if self.pressure_drop(hi, fluid) >= target:
                found = True
                break
            hi *= 2.0
        if not found:
            raise RuntimeError(f"{self.component_id}: 目标压降超出元件流量范围")
        self._flow_hi_cache = hi

        q = brentq(f, 0.0, hi, xtol=1e-15, rtol=1e-14)
        return math.copysign(q, dp)
