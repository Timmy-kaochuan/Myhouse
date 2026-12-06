"""肋化冷却通道元件：带肋内冷通道的水力（f0×f/f0）与换热（R/G 关联式）。

几何以水力直径 + 流通面积描述（矩形截面由 W/H=aspect 还原湿周），
肋参数 e/D、p/e、α、W/H 直接对应关联式有效范围；关联式名指向
thermal.correlations.GLOBAL_LIBRARY 中的系数组（内置 Han 系列，
支持 JSON 注册自定义组）。correlation="smooth_db" 时退化为光滑
通道（fluids 摩擦 + Dittus-Boelter）。
"""

import math

from fluids import Reynolds, friction_factor

from flowturbine.core.components.base import Component
from flowturbine.core.thermal import correlations as corr

SMOOTH_DB = "smooth_db"


class RibbedChannel(Component):
    """带肋冷却通道（矩形/方形截面，e/D、p/e、α、W/H 按典型工况取值）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 length: float, hydraulic_diameter: float, flow_area: float,
                 eD: float = 0.05, pe: float = 10.0, angle: float = 90.0,
                 aspect: float = 1.0, n_ribbed_walls: int = 2,
                 correlation: str = "han_1988_orthogonal",
                 wall_temperature: float | None = None,
                 heat_perimeter: float | None = None,
                 roughness: float = 0.0) -> None:
        super().__init__(component_id, upstream, downstream)
        if length <= 0 or hydraulic_diameter <= 0 or flow_area <= 0:
            raise ValueError("要求 length>0, hydraulic_diameter>0, flow_area>0")
        if not 0 < eD <= 0.25 or pe < 2 or not 0 < angle <= 90 or aspect <= 0:
            raise ValueError("要求 0<eD<=0.25, pe>=2, 0<angle<=90, aspect>0")
        if n_ribbed_walls not in (1, 2, 4):
            raise ValueError("n_ribbed_walls 只能为 1、2 或 4")
        self.length = length                    # m
        self.hydraulic_diameter = hydraulic_diameter  # m
        self.flow_area = flow_area              # m^2
        self.eD = eD                            # 相对肋高 e/Dh [-]
        self.pe = pe                            # 肋间距/肋高 p/e [-]
        self.angle = angle                      # 肋与流向夹角 [deg]
        self.aspect = aspect                    # 宽高比 W/H [-]
        self.n_ribbed_walls = n_ribbed_walls    # 肋化壁数 [-]
        self.correlation_name = correlation     # 关联式系数组名
        self.wall_temperature = wall_temperature  # K；None=绝热
        self.roughness = roughness              # m，仅 smooth_db 使用
        # 换热周长：默认按矩形截面湿周还原；圆管用 π·Dh 显式传入
        self._heat_perimeter_explicit = heat_perimeter is not None
        self.heat_perimeter = (heat_perimeter if heat_perimeter is not None
                               else self._default_heat_perimeter())

    def _default_heat_perimeter(self) -> float:
        """矩形截面湿周 2(W+H)，由 A=WH 与 W/H=aspect 还原。"""
        h = math.sqrt(self.flow_area / self.aspect)
        w = self.aspect * h
        return 2.0 * (w + h)

    # ---------------------------------------------------------------- 水力
    def velocity(self, flow_rate: float) -> float:
        """通道截面平均流速 [m/s]。"""
        return abs(flow_rate) / self.flow_area

    def reynolds(self, flow_rate: float, fluid) -> float:
        Re = Reynolds(self.velocity(flow_rate), self.hydraulic_diameter,
                      rho=fluid.density, mu=fluid.viscosity)
        return Re

    def darcy_friction(self, flow_rate: float, fluid) -> float:
        """Darcy 摩擦因子：肋化通道用 R/G 关联式（φ 加权光滑壁），或光滑管。"""
        if self.correlation_name == SMOOTH_DB:
            return friction_factor(
                self.reynolds(flow_rate, fluid),
                eD=self.roughness / self.hydraulic_diameter)
        s = corr.GLOBAL_LIBRARY.get(self.correlation_name)
        return corr.rib_channel_friction(
            s, self.eD, self.pe, self.aspect, self.angle,
            self.reynolds(flow_rate, fluid), self.n_ribbed_walls)

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """沿程压降 [Pa]：dp = f·(L/Dh)·ρv²/2。"""
        if flow_rate == 0:
            return 0.0
        v = self.velocity(flow_rate)
        f = self.darcy_friction(flow_rate, fluid)
        return f * (self.length / self.hydraulic_diameter) \
            * fluid.density * v ** 2 / 2.0

    def flow_at(self, dp: float, fluid) -> float:
        """给定压差求流量：摩擦系数不动点迭代（同 Pipe.flow_at）。

        f 只是 Re 的弱函数，由 f 反解 Q 收缩极快，达 1e-13 相对精度
        仅需数次关联式调用；不收敛时退回基类 brentq 兜底。
        """
        if dp == 0:
            return 0.0
        coeff = (self.length / self.hydraulic_diameter * fluid.density
                 / (2.0 * self.flow_area ** 2))
        target = abs(dp)
        f = getattr(self, "_f_last", None) or 0.02
        q = math.sqrt(target / (f * coeff))
        for _ in range(60):
            f_new = self.darcy_friction(q, fluid)
            q_new = math.sqrt(target / (f_new * coeff))
            if abs(q_new - q) <= 1e-13 * q_new:
                self._f_last = f_new
                return math.copysign(q_new, dp)
            q = q_new
        return super().flow_at(dp, fluid)  # pragma: no cover - 兜底

    # ---------------------------------------------------------------- 换热
    def heat_geometry(self) -> tuple[float, float, float, float]:
        """换热几何：(长度, 水力直径, 流通面积, 换热周长)。"""
        return self.length, self.hydraulic_diameter, self.flow_area, \
            self.heat_perimeter

    def nusselt(self, flow_rate: float, fluid) -> tuple[float, bool]:
        """通道平均 Nu 与是否超出关联式提示范围。"""
        if self.correlation_name == SMOOTH_DB:
            return corr.smooth_db_nusselt(self.reynolds(flow_rate, fluid),
                                          fluid.prandtl), False
        s = corr.GLOBAL_LIBRARY.get(self.correlation_name)
        nu, _ = corr.rib_channel_nusselt(
            s, self.eD, self.pe, self.aspect, self.angle,
            self.reynolds(flow_rate, fluid), fluid.prandtl,
            self.n_ribbed_walls)
        result = corr.evaluate_rib(s, self.eD, self.pe, self.aspect,
                                   self.angle,
                                   self.reynolds(flow_rate, fluid))
        return nu, result.extrapolated
