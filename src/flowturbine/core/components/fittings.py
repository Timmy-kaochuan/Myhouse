"""管件库：弯头、三通、变径管、入口/出口，K 值基于 fluids 关联式。

约定：
- 阻力系数 K 定义为 dp = K·ρ·v²/2，v 为参考直径 d_ref 处的流速；
- K 在湍流区近似与 Re 无关（Rennels/Crane 关联式），由构造时一次性计算；
- 变径管的参考直径取下游小径（Crane 约定）。
"""

import math

import fluids
from fluids import friction_factor

from flowturbine.core.components.base import Component

_DEFAULT_ROUGHNESS = 4.6e-5  # 商业钢管 [m]
_DEFAULT_RE = 1.0e5          # K 值估算的代表雷诺数


class Fitting(Component):
    """定 K 值管件基类。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 K: float, d_ref: float) -> None:
        super().__init__(component_id, upstream, downstream)
        if K < 0:
            raise ValueError("阻力系数 K 不能为负")
        self.K = K
        self.d_ref = d_ref  # 参考直径 [m]（K 对应该流速）

    @property
    def area(self) -> float:
        """参考直径截面面积 [m^2]。"""
        return math.pi * self.d_ref ** 2 / 4.0

    def velocity(self, flow_rate: float) -> float:
        """参考截面流速 [m/s]。"""
        return abs(flow_rate) / self.area

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """局部压降 [Pa]：dp = K·ρ·v²/2。"""
        if flow_rate == 0:
            return 0.0
        v = self.velocity(flow_rate)
        return self.K * fluid.density * v ** 2 / 2.0

    def flow_at(self, dp: float, fluid) -> float:
        """解析反演：Q = A·sqrt(2|dp|/(K·ρ))，零迭代精确解。

        K=0 时压降恒为 0、反演无意义，退回基类行为（报超出范围）。
        """
        if self.K <= 0:
            return super().flow_at(dp, fluid)
        q = self.area * math.sqrt(2.0 * abs(dp) / (self.K * fluid.density))
        return math.copysign(q, dp)


class Elbow(Fitting):
    """弯头。angle 为弯曲角度 [度]；rc = 弯曲半径/管径；miter=True 为虾米弯。

    K 由 fluids 圆弯关联式（Rennels）计算，需要所在管道的摩擦因子 fd；
    fd 缺省按给定的 Re 与粗糙度估算。
    """

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float, angle: float = 90.0, rc: float = 1.5,
                 miter: bool = False, fd: float | None = None,
                 roughness: float = _DEFAULT_ROUGHNESS,
                 Re: float = _DEFAULT_RE) -> None:
        self._fd_explicit = fd is not None  # GUI：区分用户给定 vs 自动估算
        if fd is None:
            fd = friction_factor(Re, eD=roughness / diameter)
        if miter:
            K = fluids.bend_miter(angle=angle, Di=diameter, Re=Re,
                                  roughness=roughness)
        else:
            K = fluids.bend_rounded(Di=diameter, angle=angle, fd=fd, rc=rc)
        super().__init__(component_id, upstream, downstream, K, diameter)
        self.angle = angle
        self.rc = rc
        self.miter = miter
        self.fd = fd
        self.roughness = roughness
        self.Re = Re


class Tee(Fitting):
    """三通。Crane 手册等效长度法：K = (L/D)·f_T。

    branch=False 流经直通（L/D=20），branch=True 流经支管（L/D=60）；
    f_T 为充分湍流摩擦因子，按给定粗糙度取 Re=1e7 的摩擦因子近似。
    """

    L_OVER_D_THROUGH = 20.0
    L_OVER_D_BRANCH = 60.0

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float, branch: bool = False,
                 roughness: float = _DEFAULT_ROUGHNESS) -> None:
        fd_t = friction_factor(1e7, eD=roughness / diameter)
        l_over_d = self.L_OVER_D_BRANCH if branch else self.L_OVER_D_THROUGH
        super().__init__(component_id, upstream, downstream,
                         l_over_d * fd_t, diameter)
        self.branch = branch
        self.roughness = roughness


class Reducer(Fitting):
    """变径管（渐缩/骤缩）。angle=None 为骤缩；K 参考下游小径流速。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 d_upstream: float, d_downstream: float,
                 angle: float | None = None, fd: float | None = None,
                 roughness: float = _DEFAULT_ROUGHNESS,
                 Re: float = _DEFAULT_RE) -> None:
        self._fd_explicit = fd is not None
        if fd is None:
            fd = friction_factor(Re, eD=roughness / d_downstream)
        if angle is None:
            K = fluids.contraction_sharp(Di1=d_upstream, Di2=d_downstream, fd=fd)
        else:
            K = fluids.contraction_conical(Di1=d_upstream, Di2=d_downstream,
                                           fd=fd, angle=angle)
        super().__init__(component_id, upstream, downstream, K, d_downstream)
        self.d_upstream = d_upstream
        self.angle = angle
        self.fd = fd
        self.roughness = roughness
        self.Re = Re


class Entrance(Fitting):
    """入口：流体从容器进入管道。rounded=True 为圆角入口。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float, rounded: bool = False,
                 rc: float = 0.1) -> None:
        if rounded:
            K = fluids.entrance_rounded(Di=diameter, rc=rc)
        else:
            K = fluids.entrance_sharp()
        super().__init__(component_id, upstream, downstream, K, diameter)
        self.rounded = rounded
        self.rc = rc


class Exit(Fitting):
    """出口：管道排入容器，全部动能耗散（K=1.0）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float) -> None:
        super().__init__(component_id, upstream, downstream,
                         fluids.exit_normal(), diameter)
