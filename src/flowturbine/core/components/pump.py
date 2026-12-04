"""泵元件：离心泵扬程曲线 H(Q) = N²·H0 − a·Q²（含变频相似定律）。

扬程曲线采用过两个工况点的抛物线：
    关死点 (Q=0, H=H0) 与额定点 (Q=Q_rated, H=H_rated)。
转速比 N（变频调速）按相似定律换算：H(Q; N) = N²·H0 − a·Q²，
其中 a = (H0 − H_rated)/Q_rated² 为常数，额定运行点随 N 平方缩放。

注意：本试点仅建模正向流动；反向/倒流工况请串接止回阀元件描述。
"""

import math

from flowturbine.core.components.base import Component

G = 9.80665  # 标准重力加速度 [m/s^2]


class Pump(Component):
    """离心泵（二次扬程曲线 + 变频相似定律）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 shutoff_head: float, rated_flow: float, rated_head: float,
                 speed: float = 1.0, efficiency: float = 0.75) -> None:
        super().__init__(component_id, upstream, downstream)
        if not 0 < rated_head < shutoff_head:
            raise ValueError("要求 0 < rated_head < shutoff_head")
        if rated_flow <= 0 or speed <= 0:
            raise ValueError("rated_flow 与 speed 必须为正")
        if not 0 < efficiency <= 1:
            raise ValueError("效率应在 (0, 1] 范围内")
        self.shutoff_head = shutoff_head  # 关死扬程 H0 [m]
        self.rated_flow = rated_flow      # 额定流量 [m^3/s]
        self.rated_head = rated_head      # 额定扬程 [m]
        self.speed = speed                # 转速比 N（1.0 = 额定转速）
        self.efficiency = efficiency      # 泵效率（试点版为常数）

    # ------------------------------------------------------------ 特性曲线

    @property
    def _a(self) -> float:
        """抛物线系数 a = (H0 − H_rated)/Q_rated² [m/(m³/s)²]。"""
        return (self.shutoff_head - self.rated_head) / self.rated_flow ** 2

    def head(self, flow_rate: float) -> float:
        """扬程 [m]：H = N²·H0 − a·q²（下限截断为 0）。"""
        q = max(0.0, flow_rate)
        return max(0.0, self.speed ** 2 * self.shutoff_head - self._a * q ** 2)

    def runout_flow(self) -> float:
        """走水极限流量 [m^3/s]：H=0 处的流量（曲线与横轴交点）。"""
        return (self.speed * self.rated_flow
                * math.sqrt(self.shutoff_head / (self.shutoff_head - self.rated_head)))

    # ------------------------------------------------------------ 求解器接口

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """泵压降 [Pa] = −ρg·H(q)。负值表示压升。"""
        return -fluid.density * G * self.head(flow_rate)

    def flow_at(self, dp: float, fluid) -> float:
        """由压差求流量 [m^3/s]（泵曲线的解析逆）。

        h = −dp/(ρg) 为系统所需扬程：
        - h ≥ N²·H0（含 dp ≤ −ρgH0 的压不动工况）：流量 0；
        - 否则 q = sqrt((N²H0 − h)/a)，并夹在走水极限以内。
        dp > 0（泵两端压力不升反降）按 h < 0 处理，流量取走水极限，
        保持曲线在 dp=0 处连续（倒流工况不建模）。
        """
        h_needed = -dp / (fluid.density * G)
        h_max = self.speed ** 2 * self.shutoff_head
        if h_needed >= h_max:
            return 0.0
        q = math.sqrt(max(0.0, h_max - h_needed) / self._a)
        return min(q, self.runout_flow())

    # ------------------------------------------------------------ 功率

    def hydraulic_power(self, flow_rate: float, fluid) -> float:
        """水力功率 [W] = ρg·Q·H。"""
        return fluid.density * G * flow_rate * self.head(flow_rate)

    def shaft_power(self, flow_rate: float, fluid) -> float:
        """轴功率 [W] = 水力功率 / 效率。"""
        return self.hydraulic_power(flow_rate, fluid) / self.efficiency
