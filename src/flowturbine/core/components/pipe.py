"""管道元件：沿程阻力（Darcy-Weisbach），摩擦因子由 fluids 计算。"""

import math

from fluids import Reynolds, friction_factor

from flowturbine.core.components.base import Component


class Pipe(Component):
    """直管段。可选壁面换热（壁温按元件给定，光滑通道 Dittus-Boelter）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 length: float, diameter: float, roughness: float = 4.6e-5,
                 wall_temperature: float | None = None) -> None:
        super().__init__(component_id, upstream, downstream)
        self.length = length          # m
        self.diameter = diameter      # m（内径）
        self.roughness = roughness    # m，默认商业钢管 0.046 mm
        self.wall_temperature = wall_temperature  # K；None=绝热
        self.correlation_name = "smooth_db"  # 光滑通道基准关联式

    def heat_geometry(self) -> tuple[float, float, float, float]:
        """换热几何：(长度, 内径, 流通面积, 换热周长=πD)。"""
        area = math.pi * self.diameter ** 2 / 4.0
        return self.length, self.diameter, area, math.pi * self.diameter

    def velocity(self, flow_rate: float) -> float:
        """管内流速 [m/s]。"""
        area = math.pi * self.diameter ** 2 / 4.0
        return abs(flow_rate) / area

    def friction(self, flow_rate: float, fluid) -> float:
        """Darcy 摩擦因子（fluids，Clamond 法）。"""
        Re = Reynolds(self.velocity(flow_rate), self.diameter,
                      rho=fluid.density, mu=fluid.viscosity)
        return friction_factor(Re, eD=self.roughness / self.diameter)

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """沿程压降 [Pa]：dp = f * (L/D) * rho * v^2 / 2。"""
        if flow_rate == 0:
            return 0.0
        v = self.velocity(flow_rate)
        f = self.friction(flow_rate, fluid)
        return f * (self.length / self.diameter) * fluid.density * v ** 2 / 2.0

    def flow_at(self, dp: float, fluid) -> float:
        """给定压差求流量：摩擦系数不动点迭代（解析反演）。

        dp = f·(L/D)·ρ·Q²/(2A²) 中 f 只是 Re（即 Q）的弱对数函数，
        由 f 反解 Q 的不动点映射收缩很快，数次迭代即达 1e-13 相对精度，
        每次迭代仅需一次 fluids 摩擦调用；远快于基类 brentq（约 50 次
        压降求值）。迭代异常不收敛时退回基类通用反演兜底。
        """
        if dp == 0:
            return 0.0
        area = math.pi * self.diameter ** 2 / 4.0
        coeff = (self.length / self.diameter * fluid.density
                 / (2.0 * area ** 2))
        target = abs(dp)
        f = getattr(self, "_f_last", None) or 0.02
        q = math.sqrt(target / (f * coeff))
        for _ in range(60):
            f_new = self.friction(q, fluid)
            q_new = math.sqrt(target / (f_new * coeff))
            if abs(q_new - q) <= 1e-13 * q_new:
                self._f_last = f_new
                return math.copysign(q_new, dp)
            q = q_new
        return super().flow_at(dp, fluid)  # pragma: no cover - 兜底
