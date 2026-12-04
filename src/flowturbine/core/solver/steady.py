"""稳态求解器（试点版）：两个压力边界之间的串联管网。"""

from scipy.optimize import brentq

from flowturbine.core.network import Network


class SteadySolver:
    """串联管网稳态求解器。

    原理：沿串联路径各元件压降之和等于两压力边界之差，
    残差 r(Q) = sum(dp_i(Q)) - dp_total 关于 Q 单调递增，用 brentq 求根。
    """

    Q_MIN = 1e-9   # 求根下限 [m^3/s]
    Q_MAX = 1e3    # 求根上限 [m^3/s]

    def __init__(self, network: Network, fluid) -> None:
        self.network = network
        self.fluid = fluid

    def solve_series(self, inlet: str, outlet: str) -> dict:
        """求解回路流量与各元件压降，返回结果字典。

        返回:
            {"flow_rate": Q [m^3/s],
             "pressure_drop_total": [Pa],
             "components": {元件id: {"pressure_drop": [Pa], ...调试量}}}
        """
        path = self.network.series_path(inlet, outlet)
        p_in = self.network.nodes[inlet].get("pressure")
        p_out = self.network.nodes[outlet].get("pressure")
        if p_in is None or p_out is None:
            raise ValueError("inlet/outlet 节点必须指定 pressure 边界条件")
        dp_total = p_in - p_out
        if dp_total <= 0:
            raise ValueError("要求 inlet 压力高于 outlet")

        def residual(q: float) -> float:
            return sum(c.pressure_drop(q, self.fluid) for c in path) - dp_total

        q = brentq(residual, self.Q_MIN, self.Q_MAX, xtol=1e-12, rtol=1e-12)

        components = {}
        for comp in path:
            info = {"pressure_drop": comp.pressure_drop(q, self.fluid)}
            if hasattr(comp, "velocity"):
                info["velocity"] = comp.velocity(q)
            if hasattr(comp, "friction"):
                info["friction_factor"] = comp.friction(q, self.fluid)
            components[comp.component_id] = info

        return {
            "flow_rate": q,
            "pressure_drop_total": dp_total,
            "components": components,
        }
