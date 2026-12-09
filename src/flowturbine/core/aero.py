"""气动量后处理：节点/元件的总温、总压、静温、静压与马赫数。

约定（一维不可压管网，冷却空气系统 Ma 通常 < 0.3）：
- 静压/静温是求解量：节点静压来自水力求解，节点静温来自换热求解
  （无热边界时按绝热处理，全场等于工质温度）；
- 绝热参考总温（气体）：网络无任何壁温（或温度场缺失）时，工质
  温度/单一总温边界即滞止温度 T0_ref——端口静温 = T0_ref − v²/2cp，
  总温全场守恒恒为 T0_ref；腔室静温保持温度场值。若把工质温度当
  端口静温再叠加动温，会在绝热网络中凭空产生总温梯度（高速端口
  如入口 52 m/s 会虚增 ~1.3 K）；
- 速度归属元件端点：元件内流速 v = Q/A，非绝热时端点总温
  T0 = T + v²/(2cp)，端点总压按等熵公式 P0 = p·(1+(γ−1)/2·Ma²)^(γ/(γ−1))
  （Ma→0 时退化为 p + ρv²/2）；
- 节点总压/总温按"腔室约定"取相邻元件端点中的最大流速做滞止
  （供气腔流速趋零时节点总压≈静压）；
- 总压边界端口：元件端口总压 = 边界给定值。总压边界即滞止容器
  （容器内流速趋零，静压 = 总压 = 给定值），端口静压 = P0 − 动压头
  （由 Ma 等熵关系隐含）。节点静压存的就是容器口径原值，若再按
  "静压 + 动压"推端口总压，会把入口动压重复计入（P0_in > P0 边界）；
- 元件总压降 Δp0 = P0_in − P0_out：含摩擦/局部损失与动压变化，
  绝热无功流动中总温守恒（T0_in = T0_out）。
"""

import math

_RU = 8.31446  # 普适气体常数 [J/(mol·K)]


def is_gas(fluid) -> bool:
    """气体判据：密度 < 100 kg/m³。

    液体按 cp/(cp−R) 算出的 gamma 无物理意义（水约 1.12），不能用
    gamma 区分相态；密度阈值对空气/蒸汽/燃气（~1 kg/m³）与液体
    （~1000 kg/m³）有 3 个量级的间隔，判据稳健。
    """
    return fluid.density < 100.0


def mach_number(v: float, t_static: float, gamma: float, r_gas: float) -> float:
    """马赫数 Ma = v/sqrt(γRT)。"""
    if t_static <= 0:
        return 0.0
    return abs(v) / math.sqrt(gamma * r_gas * t_static)


def total_temperature(t_static: float, v: float, cp: float) -> float:
    """总温 T0 = T + v²/(2cp)。"""
    return t_static + v * v / (2.0 * cp)


def total_pressure(p_static: float, t_static: float, v: float,
                   gamma: float, r_gas: float) -> float:
    """等熵总压 P0 = p·(1+(γ−1)/2·Ma²)^(γ/(γ−1))。"""
    if t_static <= 0 or gamma <= 1.0:
        return p_static
    ma2 = v * v / (gamma * r_gas * t_static)
    exponent = gamma / (gamma - 1.0)
    return p_static * (1.0 + (gamma - 1.0) / 2.0 * ma2) ** exponent


def dynamic_pressure_rise(p_static: float, t_static: float, v: float,
                          gamma: float, r_gas: float) -> float:
    """动压头 P0 − p（供节点总压换算用）。"""
    return total_pressure(p_static, t_static, v, gamma, r_gas) - p_static


def compute_aero(network, results: dict, fluid, node_temperatures=None,
                 element_temperatures=None) -> dict:
    """由稳态解与温度场计算节点/元件气动量。

    element_temperatures 可选：{cid: (t_in, t_out)}，热求解器给出的
    元件级进出口静温（沿流向、含换热温升、倒灌方向正确）。缺省时
    元件端点温度取节点值。

    返回:
        {"nodes": {nid: {"p_s","T_s","P0","T0","v_ref"}},
         "components": {cid: {"v","Ma","T_in","T_out","T0_in","T0_out",
                              "P0_in","P0_out","dp0"}}}
    """
    cp = fluid.cp
    gamma = fluid.gamma
    r_gas = fluid.gas_constant
    t_default = fluid.temperature
    gas = is_gas(fluid)

    # 绝热参考总温（仅气体）：无任何壁温，或温度场缺失（换热求解
    # 失败回退）时启用。单一总温边界优先，否则用工质温度。
    adiabatic_ref: float | None = None
    if gas:
        has_heat = any(getattr(c, "wall_temperature", None) is not None
                       for c in network.components.values())
        if not has_heat or node_temperatures is None:
            t0s = [float(props["total_temperature"])
                   for props in network.nodes.values()
                   if props.get("total_temperature") is not None]
            adiabatic_ref = t0s[0] if len(t0s) == 1 else t_default

    def _temps(nid: str, v: float, chamber: bool = False) -> tuple[float, float]:
        """(静温, 总温)。

        chamber=False 为元件端点（端口，流速 v）：绝热气体静温
        T = T0_ref − v²/2cp、总温恒 T0_ref；chamber=True 为节点
        （腔室）：静温取温度场值，绝热时总温不叠加端口动温。
        """
        if adiabatic_ref is not None:
            if chamber:
                t_s = (node_temperatures or {}).get(nid, adiabatic_ref)
                return t_s, adiabatic_ref
            return adiabatic_ref - v * v / (2.0 * cp), adiabatic_ref
        if node_temperatures is None:
            t0 = t_default
            return (t0 - v * v / (2.0 * cp) if gas else t0), t0
        t_s = node_temperatures.get(nid, t_default)
        return t_s, (total_temperature(t_s, v, cp) if gas else t_s)

    flows = {cid: info.get("flow_rate", 0.0)
             for cid, info in results.get("components", {}).items()}

    # 元件端点：速度/静温/总温/总压
    comp_aero: dict = {}
    node_velocity: dict = {}  # 节点相邻元件端点最大流速（腔室约定）
    for comp in network.components.values():
        cid = comp.component_id
        q = abs(flows.get(cid, 0.0))
        v = comp.velocity(q) if hasattr(comp, "velocity") else 0.0
        pair = (element_temperatures or {}).get(cid)
        if adiabatic_ref is not None:
            # 绝热：端口静温 = T0_ref − 动温（滞止解释），总温守恒
            t_in = t_out = adiabatic_ref - v * v / (2.0 * cp)
            t0_in = t0_out = adiabatic_ref
        elif pair is not None:
            # 换热元件：热求解器的元件级温度（沿流向；倒灌时入口在
            # downstream 侧），汇流混合前的真实出口温度
            t_in, t_out = float(pair[0]), float(pair[1])
            t0_in = total_temperature(t_in, v, cp) if gas else t_in
            t0_out = total_temperature(t_out, v, cp) if gas else t_out
        else:
            t_in, t0_in = _temps(comp.upstream, v)
            t_out, t0_out = _temps(comp.downstream, v)
        p_up = results.get("node_pressures", {}).get(comp.upstream)
        p_dn = results.get("node_pressures", {}).get(comp.downstream)
        up_p0 = network.nodes.get(comp.upstream, {}).get("total_pressure")
        ma = mach_number(v, 0.5 * (t_in + t_out), gamma, r_gas)
        info = {"v": v, "Ma": ma, "T_in": t_in, "T_out": t_out,
                "T0_in": t0_in, "T0_out": t0_out,
                "P0_in": None, "P0_out": None, "dp0": None}
        if p_up is not None:
            if up_p0 is not None:
                # 总压边界：端口总压 = 边界给定值（容器滞止，端口静压
                # = P0 − 动压头）。节点静压存的是容器口径原值（静=总），
                # 再叠加动压会把入口动压重复计入（P0_in > P0 边界）。
                info["P0_in"] = float(up_p0)
            else:
                info["P0_in"] = total_pressure(p_up, t_in, v, gamma, r_gas)
        if p_dn is not None:
            info["P0_out"] = total_pressure(p_dn, t_out, v, gamma, r_gas)
        if info["P0_in"] is not None and info["P0_out"] is not None:
            info["dp0"] = info["P0_in"] - info["P0_out"]
        comp_aero[cid] = info
        for nid in (comp.upstream, comp.downstream):
            if v > node_velocity.get(nid, 0.0):
                node_velocity[nid] = v

    # 节点：静压（求解量）+ 静温 + 腔室约定滞止量
    node_aero: dict = {}
    for nid, props in network.nodes.items():
        p_s = results.get("node_pressures", {}).get(nid)
        v_ref = node_velocity.get(nid, 0.0)
        t_s, t0 = _temps(nid, v_ref, chamber=True)
        info = {"p_s": p_s, "T_s": t_s, "v_ref": v_ref,
                "T0": t0,
                "P0": None,
                "is_total_bc": props.get("total_pressure") is not None
                or props.get("total_temperature") is not None}
        if props.get("total_temperature") is not None:
            info["T0"] = float(props["total_temperature"])  # 边界给定值优先
        if props.get("total_pressure") is not None:
            info["P0"] = float(props["total_pressure"])  # 边界给定值优先
        elif p_s is not None:
            info["P0"] = p_s + dynamic_pressure_rise(
                p_s, t_s, v_ref, gamma, r_gas)
        node_aero[nid] = info
    return {"nodes": node_aero, "components": comp_aero}
