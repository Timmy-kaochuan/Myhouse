"""元件级能量积分：沿流向分段推进（变物性）。

一维能量方程（等壁温元件、局部物性）：

    dT_f/dx = h(x)·P_h / (ṁ·cp) · (T_w − T_f)

把元件分成 N 段，每段以段入口温度取物性（ρ、cp、μ、λ 由 CoolProp 按
当地温度+压力求值），段内 h、cp 视为常数做解析积分：

    T_out = T_w − (T_w − T_in)·exp(−h·P_h·ΔL/(ṁ·cp))

段内 Re、Nu 由元件关联式给出（光滑通道 Dittus-Boelter / 肋化通道 R/G
壁面律，见 thermal.correlations）。质量流量由水力解的体积流量换算：
ṁ = ρ(T_in)·Q。

壁温 wall_temperature=None 的元件按绝热处理：温度直通，仍输出 h/Nu/Re
供诊断。
"""

import math
from dataclasses import dataclass, field

from flowturbine.core.fluid import Fluid
from flowturbine.core.thermal import correlations as corr
from flowturbine.core.thermal.correlations import smooth_db_nusselt


@dataclass
class ElementThermal:
    """单个元件的换热积分结果。"""

    component_id: str
    t_in: float          # 进口流体温度 [K]
    t_out: float         # 出口流体温度 [K]
    t_bulk: float        # (T_in+T_out)/2 [K]
    q_watt: float        # 壁面加热量，正=流体吸热 [W]
    h: float             # 平均换热系数 [W/(m²·K)]
    nu: float            # 通道平均 Nu
    re: float            # 平均 Re
    mass_flow: float     # 质量流量 [kg/s]
    extrapolated: bool = False   # 有关联式段超出提示性有效范围
    warnings: list[str] = field(default_factory=list)


def integrate_element(comp, flow_rate: float, t_in: float, p_eval: float,
                      fluid_name: str, segments: int = 20,
                      mdot: float | None = None) -> ElementThermal:
    """沿元件流向积分能量方程。

    comp 需提供：wall_temperature、correlation_name、heat_geometry()
    -> (长度, 水力直径, 流通面积, 换热周长)，肋化元件另需
    eD/pe/aspect/angle/n_ribbed_walls 属性。

    mdot: 水力层质量流量（守恒值）。给出时各段流速按当地密度
    v = mdot/(ρ_seg·A) 重估（气体加热段流速沿程增大），能量方程用
    恒定 mdot；缺省退回体积流量口径（历史行为）。
    """
    length, dh, a_flow, p_heat = comp.heat_geometry()
    tw = getattr(comp, "wall_temperature", None)
    segments = max(1, int(segments))
    dl = length / segments

    t = float(t_in)
    q_total = 0.0
    h_sum = nu_sum = re_sum = 0.0
    extrapolated = False
    mdot_abs = abs(mdot) if mdot is not None else None

    for _ in range(segments):
        f = Fluid(fluid_name, t, p_eval)
        if mdot_abs is not None:
            v = mdot_abs / (f.density * a_flow)
        else:
            v = abs(flow_rate) / a_flow
        re = v * dh * f.density / f.viscosity
        if getattr(comp, "correlation_name", "smooth_db") == "smooth_db":
            nu = smooth_db_nusselt(re, f.prandtl)
        else:
            s = corr.GLOBAL_LIBRARY.get(comp.correlation_name)
            e_d = comp.eD
            nu = corr.rib_channel_nusselt(
                s, e_d, comp.pe, comp.aspect, comp.angle, re, f.prandtl,
                comp.n_ribbed_walls)[0]
            r = corr.evaluate_rib(s, e_d, comp.pe, comp.aspect, comp.angle, re)
            extrapolated = extrapolated or r.extrapolated

        h = nu * f.conductivity / dh
        h_sum += h
        nu_sum += nu
        re_sum += re

        if tw is None or flow_rate == 0:
            # 绝热或零流量：温度直通
            continue
        mdot_seg = mdot_abs if mdot_abs is not None \
            else f.density * abs(flow_rate)
        ntu = h * p_heat * dl / (mdot_seg * f.cp)
        t_next = tw - (tw - t) * math.exp(-ntu)
        q_total += mdot_seg * f.cp * (t_next - t)
        t = t_next

    return ElementThermal(
        component_id=comp.component_id,
        t_in=float(t_in), t_out=float(t), t_bulk=(float(t_in) + float(t)) / 2.0,
        q_watt=q_total, h=h_sum / segments, nu=nu_sum / segments,
        re=re_sum / segments,
        mass_flow=(mdot_abs if mdot_abs is not None else
                   Fluid(fluid_name, t_in, p_eval).density * abs(flow_rate)),
        extrapolated=extrapolated,
    )
