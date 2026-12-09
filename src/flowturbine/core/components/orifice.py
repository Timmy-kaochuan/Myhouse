"""孔板/气膜孔元件：不可压孔口方程。

适用场景：
- 气膜孔（film cooling holes）：冷却腔 -> 叶外主流（下游接压力边界节点）；
  成排同径孔用 count 合并建模；
- 冲击孔（impingement holes）：内腔 -> 内腔，两端均接内部节点；
- 尾缘劈缝（trailing edge slot）：以等效喉部面积建模。

孔口方程（不可压液体）：Q = Cd·A·sqrt(2·Δp/ρ)，Cd 为综合流量系数
（气膜孔典型 0.6~0.8，含倾角/入口圆角/压比影响）。

气体提供两种可压缩口径（model 参数，默认 "flowmaster"）：

- "flowmaster"：Flowmaster "Cd Discrete Loss" 语义（2026-12-08 用户确认
  保留为默认）。mdot = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1·Z))，
  驱动 = 节点静压差 + 孔口动压头 ρ(Q/A)²/2（射流出口动压全额回收，
  arm2 静压 = 下游节点静压），见 solver/steady.py::_orifice_mass_flow。
  与 FM 三点对标：同 Cd 偏差 -8.0%/+1.8% 内。已知局限（经完整数值验证）：
  该口径动压正反馈增益 Cd²，闭环放大 1/(1-Cd²)；且 FM 自身同配置重复
  运行解漂移 ~1.4%（其元件方程与内部喉部 Bernoulli 联立后近乎恒等，
  解为迭代路径快照，见用户提供的 FM 报告 Sim4/Sim5）。对 FM 交数时
  请注明口径与 ±8% 非确定性带宽。
- "textbook"：教科书孔口口径，驱动仅取静压差（无动压回收），
  mdot = Cd·A·p1·ψ(p2/p1)·sqrt(2/(R·T_t1))，不可压极限即
  mdot = Cd·A·sqrt(2·ρ·Δp)。能量守恒自洽：Cd→1 时收敛到物理上限
  A·sqrt(2ρΔp)，适合设计选型与方案对比。
- K 驱动（可选覆盖，给定 K 时启用）：注意 Flowmaster 的 Cd Discrete
  Loss 面板只有 Cd 输入，报告里的 Loss Coefficient（2Δp/(ρv²)）是
  后处理反算量、不是输入；本参数因此仅作“已知损失系数”入口，供
  厂家数据/实验只给 K 时使用，不属于 FM 口径。语义：Δp0 = K·ρv²/2
  （元件进口总压 → 下游静压；容器节点即边界给定值），等效喉部面积
  A/√K，闭式一步求解；不可压极限 mdot = A·sqrt(2ρΔp/K)。也用于规避
  Cd=1 时 flowmaster 口径的退化（K=1/Cd²−1→0，方程无唯一解）。
"""

import math

from flowturbine.core.components.base import Component


class Orifice(Component):
    """孔板/气膜孔：Cd·A 节流特性。"""

    _MODELS = ("flowmaster", "textbook")

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 diameter: float = 0.0005, Cd: float = 0.7,
                 count: int = 1, model: str = "flowmaster",
                 K: float | None = None) -> None:
        super().__init__(component_id, upstream, downstream)
        if diameter <= 0 or Cd <= 0 or count < 1:
            raise ValueError("要求 diameter>0, Cd>0, count>=1")
        if K is not None and K <= 0:
            raise ValueError("K 须 >0（留空 = 由 Cd 驱动）")
        if model not in self._MODELS:
            raise ValueError(
                f"model 须为 {'/'.join(self._MODELS)}，收到 {model!r}")
        self.diameter = diameter  # 单孔直径 [m]
        self.Cd = Cd              # 综合流量系数 [-]
        self.count = count        # 并联孔数 [-]
        self.model = model        # 气体口径："flowmaster" | "textbook"
        self.K = K                # 损失系数直接输入（给定后覆盖 Cd 驱动）[-]
        self.area = count * math.pi * diameter ** 2 / 4  # 总喉部面积 [m^2]

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """给定体积流量 [m^3/s] 的孔口压降 [Pa]（非负）。

        K 驱动时 ΔP = K·ρv²/2（v 按总面积，FM K 定义），否则为
        Cd·A 节流特性 ΔP = ρ(Q/(Cd·A))²/2。
        """
        if self.K is not None:
            v = abs(flow_rate) / self.area
            return self.K * 0.5 * fluid.density * v * v
        v = abs(flow_rate) / (self.Cd * self.area)
        return 0.5 * fluid.density * v * v

    def velocity(self, flow_rate: float) -> float:
        """喉部名义流速 [m/s]（流量/总面积，未除 Cd）。"""
        return abs(flow_rate) / self.area

    def flow_at(self, dp: float, fluid) -> float:
        """解析反演孔口方程（零迭代精确解，带方向）。

        K 驱动：Q = A·sqrt(2|dp|/(ρ·K))；Cd 驱动：Q = Cd·A·sqrt(2|dp|/ρ)。
        """
        if self.K is not None:
            q = self.area * math.sqrt(
                2.0 * abs(dp) / (fluid.density * self.K))
        else:
            q = self.Cd * self.area * math.sqrt(2.0 * abs(dp) / fluid.density)
        return math.copysign(q, dp)
