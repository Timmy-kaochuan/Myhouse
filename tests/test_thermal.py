"""RibbedChannel 元件与 ThermalSolver 温度场测试。"""

import math

import pytest

from flowturbine.core.components import Orifice, Pipe, RibbedChannel
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.thermal import ThermalSolver, integrate_element

# ---------------------------------------------------------------- RibbedChannel


def make_channel(**kw):
    d = {"component_id": "RC-1", "upstream": "a", "downstream": "b",
         "length": 0.10, "hydraulic_diameter": 0.010, "flow_area": 1e-4,
         "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0,
         "wall_temperature": 950.0}
    d.update(kw)
    return RibbedChannel(**d)


def test_ribbed_channel_geometry():
    ch = make_channel()
    length, dh, area, perim = ch.heat_geometry()
    assert (length, dh, area) == (0.10, 0.010, 1e-4)
    # A=WH=1e-4, aspect=1 -> W=H=0.01, 湿周 2(W+H)=0.04
    assert perim == pytest.approx(0.04, rel=1e-12)
    # 圆管等效：显式给换热周长
    ch2 = make_channel(heat_perimeter=math.pi * 0.01)
    assert ch2.heat_perimeter == pytest.approx(math.pi * 0.01)


def test_ribbed_channel_validation():
    with pytest.raises(ValueError):
        make_channel(eD=0.5)
    with pytest.raises(ValueError):
        make_channel(pe=1.0)
    with pytest.raises(ValueError):
        make_channel(angle=120.0)
    with pytest.raises(ValueError):
        make_channel(n_ribbed_walls=3)


def test_ribbed_friction_exceeds_smooth():
    """同几何下肋化摩擦 > 光滑管摩擦（Han 体系典型 2~4 倍）。"""
    air = Fluid("Air", 700.0, 1.5e6)
    ch = make_channel()
    smooth = make_channel(correlation="smooth_db")
    q = 0.002
    f_rib = ch.darcy_friction(q, air)
    f_smooth = smooth.darcy_friction(q, air)
    assert f_rib > 1.5 * f_smooth
    dp = ch.pressure_drop(q, air)
    assert dp > 0


def test_ribbed_nusselt_enhancement():
    """肋化通道 Nu 高于同 Re 光滑 DB（典型增强 2 倍上下），工况在有效范围内。"""
    air = Fluid("Air", 700.0, 1.5e6)
    ch = make_channel()
    q = 0.002  # v=20 m/s，Re≈4e4，落在 Han 1988 有效范围
    nu, extrap = ch.nusselt(q, air)
    nu0 = 0.023 * ch.reynolds(q, air) ** 0.8 * air.prandtl ** 0.4
    assert nu > nu0
    assert not extrap


def test_ribbed_extrapolation_flag():
    """超出关联式提示范围（Re 过高）时给出外推标志。"""
    air = Fluid("Air", 700.0, 1.5e6)
    ch = make_channel()
    _, extrap = ch.nusselt(0.02, air)  # Re≈4e5，超出 1e4~6e4
    assert extrap


# ---------------------------------------------------------------- 积分器


def test_integrator_single_segment_matches_analytical():
    """N=1 时与等物性解析解严格一致：T_out = Tw-(Tw-Tin)exp(-hPL/(ṁcp))。"""
    p = Pipe("P-1", "a", "b", length=1.0, diameter=0.02,
             wall_temperature=400.0)
    t_in, q = 300.0, 0.001
    th = integrate_element(p, q, t_in, 101325.0, "Water", segments=1)
    f = Fluid("Water", t_in, 101325.0)
    v = q / p.heat_geometry()[2]
    re = v * 0.02 * f.density / f.viscosity
    nu = 0.023 * re ** 0.8 * f.prandtl ** 0.4
    h = nu * f.conductivity / 0.02
    mdot = f.density * q
    expect = 400.0 - (400.0 - t_in) * math.exp(
        -h * (math.pi * 0.02) * 1.0 / (mdot * f.cp))
    assert th.t_out == pytest.approx(expect, rel=1e-10)
    assert th.q_watt == pytest.approx(mdot * f.cp * (expect - t_in), rel=1e-10)
    assert th.t_bulk == pytest.approx((t_in + expect) / 2)


def test_integrator_segments_monotonic():
    """分段越多越接近壁温（变物性下收敛于真解）；能量守恒逐段一致。"""
    p = Pipe("P-1", "a", "b", length=1.0, diameter=0.02,
             wall_temperature=400.0)
    t1 = integrate_element(p, 0.001, 300.0, 101325.0, "Water", segments=1)
    t20 = integrate_element(p, 0.001, 300.0, 101325.0, "Water", segments=20)
    assert t1.t_out < t20.t_out < 400.0
    assert t20.q_watt > t1.q_watt


def test_integrator_adiabatic():
    p = Pipe("P-1", "a", "b", length=1.0, diameter=0.02, wall_temperature=None)
    th = integrate_element(p, 0.001, 300.0, 101325.0, "Water")
    assert th.t_out == pytest.approx(300.0)
    assert th.q_watt == 0.0
    assert th.h == th.h  # 仍输出 h 供诊断


# ---------------------------------------------------------------- ThermalSolver


def series_network():
    """supply -> RC1 -> mid -> RC2 -> sink（双对壁 90° 肋方通道）。"""
    net = Network()
    net.add_node("supply", pressure=1.5e6)
    net.add_node("sink", pressure=1.2e6)
    kw = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
          "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0}
    net.add_component(RibbedChannel("RC1", "supply", "mid",
                                    length=0.15, wall_temperature=950.0, **kw))
    net.add_component(RibbedChannel("RC2", "mid", "sink",
                                    length=0.15, wall_temperature=950.0, **kw))
    return net


def test_series_heating_chain():
    res = ThermalSolver(series_network(), "Air", inlet_temperature=700.0,
                        reference_pressure=1.35e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    c1, c2 = res.components["RC1"], res.components["RC2"]
    # 沿程逐级加热，出口逼近壁温但不超过
    assert 700.0 < c1["t_out"] < c2["t_out"] < 950.0
    assert c1["q_watt"] > 0 and c2["q_watt"] > 0
    # 串联质量流量守恒（气体可压缩解）；体积流量因温升密度下降而增大
    m1 = res.hydraulic["components"]["RC1"]["mass_flow"]
    m2 = res.hydraulic["components"]["RC2"]["mass_flow"]
    assert m1 == pytest.approx(m2, rel=1e-8)
    q1 = res.hydraulic["components"]["RC1"]["flow_rate"]
    q2 = res.hydraulic["components"]["RC2"]["flow_rate"]
    assert q2 > q1  # 热端密度低、当地体积流量更大
    # 元件级 mass_flow 现取水力层守恒值：串联严格相等
    assert c1["mass_flow"] == pytest.approx(c2["mass_flow"], rel=1e-8)
    assert c1["mass_flow"] == pytest.approx(m1, rel=1e-10)
    # mid 节点温度 = RC1 出口
    assert res.node_temperatures["mid"] == pytest.approx(c1["t_out"])


def test_parallel_mixing_energy_balance():
    """并联两支不同壁温通道汇流：混合温度介于两支之间且满足热容加权。"""
    net = Network()
    net.add_node("supply", pressure=1.5e6)
    net.add_node("sink", pressure=1.2e6)
    kw = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
          "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0}
    net.add_component(RibbedChannel("RCA", "supply", "j",
                                    length=0.15, wall_temperature=980.0, **kw))
    net.add_component(RibbedChannel("RCB", "supply", "j",
                                    length=0.15, wall_temperature=880.0, **kw))
    net.add_component(RibbedChannel("RCC", "j", "sink",
                                    length=0.10, wall_temperature=950.0, **kw))
    res = ThermalSolver(net, "Air", inlet_temperature=700.0,
                        reference_pressure=1.35e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    ta, tb = res.components["RCA"]["t_out"], res.components["RCB"]["t_out"]
    t_mix = res.node_temperatures["j"]
    assert min(ta, tb) <= t_mix <= max(ta, tb)
    # 热容加权混合（用输出端物性复算；物性评估压力取自水力解）
    def mcp(cid):
        r = res.components[cid]
        comp = net.components[cid]
        p = 0.5 * (res.hydraulic["node_pressures"][comp.upstream]
                   + res.hydraulic["node_pressures"][comp.downstream])
        f = Fluid("Air", r["t_out"], p)
        return r["mass_flow"] * f.cp, r["t_out"]
    ma, ta_ = mcp("RCA")
    mb, tb_ = mcp("RCB")
    assert t_mix == pytest.approx((ma * ta_ + mb * tb_) / (ma + mb), rel=1e-2)
    # 汇合后 RCC 入口即混合温度
    assert res.components["RCC"]["t_in"] == pytest.approx(t_mix)


def test_film_hole_exhaust_leaves_network():
    """冷却腔 -> 气膜孔 -> 叶外：排气随质量流离网，不影响上游温度链。"""
    net = Network()
    net.add_node("supply", pressure=1.5e6)
    net.add_node("ambient", pressure=1.0e6)
    net.add_component(RibbedChannel("RC1", "supply", "chamber",
                                    length=0.15, hydraulic_diameter=0.010,
                                    flow_area=1e-4, eD=0.0625, pe=10.0,
                                    angle=90.0, aspect=1.0,
                                    wall_temperature=950.0))
    net.add_component(Orifice("FH1", "chamber", "ambient",
                              diameter=0.0008, Cd=0.7, count=40))
    res = ThermalSolver(net, "Air", inlet_temperature=700.0,
                        reference_pressure=1.25e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    assert res.components["RC1"]["t_out"] > 700.0
    assert res.components["FH1"]["t_in"] == pytest.approx(
        res.components["RC1"]["t_out"])
    # 串联质量流量守恒（气体可压缩解）；体积流量因温升密度下降而增大
    m1 = res.hydraulic["components"]["RC1"]["mass_flow"]
    m2 = res.hydraulic["components"]["FH1"]["mass_flow"]
    assert m1 == pytest.approx(m2, rel=1e-8)
    # 元件级 mass_flow 现取水力层守恒值：孔板与上游通道严格相等
    assert res.components["FH1"]["mass_flow"] == pytest.approx(
        res.components["RC1"]["mass_flow"], rel=1e-8)
    assert res.components["FH1"]["mass_flow"] == pytest.approx(m2, rel=1e-10)


def test_exhaust_boundary_shows_discharge_temperature():
    """回归：排气（净流入）边界节点由到达流混合定温，不钳位进口温度。

    此前所有压力边界都被播种为进口温度，换热通道出口腔（如叶尖
    排气腔）显示 700 K 进口温度，温升被覆盖。
    """
    res = ThermalSolver(series_network(), "Air", inlet_temperature=700.0,
                        reference_pressure=1.35e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    c2 = res.components["RC2"]
    assert c2["t_out"] > 700.0  # 换热后排气温度
    assert res.node_temperatures["sink"] == pytest.approx(c2["t_out"], rel=1e-9)
    # 供气边界仍是温度源
    assert res.node_temperatures["supply"] == pytest.approx(700.0)


def test_pass_through_boundary_mixed_not_clamped():
    """穿越型边界（有到达流也有离开流，净零）：由到达流混合定温。"""
    net = Network()
    net.add_node("supply", pressure=1.5e6)
    net.add_node("vent", pressure=1.2e6)
    net.add_node("sink", pressure=1.0e6)
    kw = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
          "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0}
    net.add_component(RibbedChannel("RC1", "supply", "mid", length=0.15,
                                    wall_temperature=950.0, **kw))
    net.add_component(Orifice("V1", "mid", "vent", diameter=0.004, Cd=0.7))
    net.add_component(RibbedChannel("RC2", "mid", "sink", length=0.15,
                                    wall_temperature=950.0, **kw))
    res = ThermalSolver(net, "Air", inlet_temperature=700.0,
                        reference_pressure=1.35e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    assert res.components["RC1"]["t_out"] > 700.0
    # vent 同时接收 RC1 排气与向 V1 排气：温度 = RC1 出口温度
    assert res.node_temperatures["vent"] == pytest.approx(
        res.components["RC1"]["t_out"], rel=1e-9)


def test_backflow_branch_temps_follow_flow_direction():
    """倒灌支路：元件温度沿真实流向传播，汇流节点按热容加权。"""
    net = Network()
    net.add_node("a", pressure=3.0e5)       # 入口供气
    net.add_node("b", pressure=2.0e5)       # 高压"出口"——向网络倒灌
    net.add_node("c", pressure=1.0e5)       # 低压出口
    kw = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
          "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0}
    net.add_component(RibbedChannel("RC1", "a", "j", length=0.15,
                                    wall_temperature=950.0, **kw))
    net.add_component(RibbedChannel("RC2", "b", "j", length=0.15,
                                    wall_temperature=950.0, **kw))
    net.add_component(RibbedChannel("RC3", "j", "c", length=0.15,
                                    wall_temperature=950.0, **kw))
    res = ThermalSolver(net, "Air", inlet_temperature=700.0,
                        reference_pressure=1.35e6, segments=10,
                        max_outer=8).solve()
    assert res.converged
    # 两股来流都被加热后在 j 混合：混合温度介于两支出口之间
    tj = res.node_temperatures["j"]
    t1 = res.components["RC1"]["t_out"]
    t2 = res.components["RC2"]["t_out"]
    assert t1 > 700.0 and t2 > 700.0  # 倒灌支路同样被加热
    assert min(t1, t2) - 1e-6 <= tj <= max(t1, t2) + 1e-6
    assert res.components["RC3"]["t_in"] == pytest.approx(tj)


def test_cycle_detection():
    """温度场出现有向环（n1→n2→n1）时 v1 明确报错而非死循环。

    无源环路中被动元件驱动不了定向环流，这里直接以含环流量场的
    水力结果（如同泵驱动）测试传播层的环检测。
    """
    net = Network()
    net.add_node("supply", pressure=1.5e6)
    net.add_node("sink", pressure=1.2e6)
    kw = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
          "wall_temperature": 950.0}
    net.add_component(RibbedChannel("RC1", "supply", "n1", length=0.15,
                                    eD=0.0625, pe=10.0, angle=90.0,
                                    aspect=1.0, **kw))
    net.add_component(RibbedChannel("RC2", "n1", "n2", length=0.15,
                                    eD=0.0625, pe=10.0, angle=90.0,
                                    aspect=1.0, **kw))
    net.add_component(RibbedChannel("RC3", "n2", "n1", length=0.15,
                                    eD=0.0625, pe=10.0, angle=90.0,
                                    aspect=1.0, **kw))
    net.add_component(RibbedChannel("RC4", "n2", "sink", length=0.15,
                                    eD=0.0625, pe=10.0, angle=90.0,
                                    aspect=1.0, **kw))

    # 伪水力结果：RC2 正向 (n1->n2)、RC3 正向 (n2->n1) 构成定向环
    hyd = {
        "converged": True, "iterations": 1, "residual": 0.0,
        "node_pressures": {"supply": 1.5e6, "sink": 1.2e6,
                           "n1": 1.4e6, "n2": 1.4e6},
        "components": {"RC1": {"flow_rate": 0.0, "pressure_drop": 0.0},
                       "RC2": {"flow_rate": 0.01, "pressure_drop": 0.0},
                       "RC3": {"flow_rate": 0.01, "pressure_drop": 0.0},
                       "RC4": {"flow_rate": 0.0, "pressure_drop": 0.0}},
    }
    solver = ThermalSolver(net, "Air", inlet_temperature=700.0,
                           reference_pressure=1.35e6)
    with pytest.raises(RuntimeError, match="回路"):
        solver._propagate(hyd)


def test_wall_temperature_is_external_input():
    """壁温是元件属性：外部流程更新后重算，出口温度随之上升。"""
    net = series_network()
    solver = ThermalSolver(net, "Air", inlet_temperature=700.0,
                           reference_pressure=1.35e6, segments=10,
                           max_outer=8)
    r1 = solver.solve()
    net.components["RC1"].wall_temperature = 1100.0
    net.components["RC2"].wall_temperature = 1100.0
    r2 = ThermalSolver(net, "Air", inlet_temperature=700.0,
                       reference_pressure=1.35e6, segments=10,
                       max_outer=8).solve()
    assert r2.components["RC1"]["t_out"] > r1.components["RC1"]["t_out"]


def test_pipe_heat_participation_and_fluid_map_compat():
    """Pipe 可选换热；SteadySolver 默认调用（无 fluid_map）不受影响。"""
    from flowturbine.core.solver.steady import SteadySolver
    net = Network()
    net.add_node("a", pressure=3e5)
    net.add_node("b", pressure=2e5)
    net.add_component(Pipe("P1", "a", "b", length=10.0, diameter=0.05))
    base = Fluid("Water", 293.15)
    res = SteadySolver(net, base).solve()          # 不传 fluid_map
    assert res["converged"]
    fm = {"P1": Fluid("Water", 350.0)}
    res2 = SteadySolver(net, base).solve(fluid_map=fm)
    assert res2["components"]["P1"]["flow_rate"] != \
        res["components"]["P1"]["flow_rate"]  # 物性变化 -> 流量重分布


def test_project_io_roundtrip(tmp_path):
    """RibbedChannel 与 Pipe 壁温字段的工程文件读写。"""
    from flowturbine.io.project_io import load_project, save_project
    net = series_network()
    net.add_node("p1", pressure=1.4e6)
    net.add_component(Pipe("P9", "p1", "supply", length=0.5, diameter=0.03,
                           wall_temperature=None))
    fluid = Fluid("Air", 700.0, 1.35e6)
    path = str(tmp_path / "proj.json")
    save_project(net, fluid, path)
    net2, fluid2 = load_project(path)
    assert fluid2.pressure == pytest.approx(1.35e6)
    rc = net2.components["RC1"]
    assert isinstance(rc, RibbedChannel)
    assert rc.eD == pytest.approx(0.0625)
    assert rc.correlation_name == "han_1988_orthogonal"
    assert rc.wall_temperature == pytest.approx(950.0)
    assert net2.components["P9"].wall_temperature is None
