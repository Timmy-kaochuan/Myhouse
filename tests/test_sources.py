"""源元件（流量源/压力源）测试：FM Sources 口径的水力、传热、序列化与 lint。

流量源（FM Source: Flow）：强加流量，节点压力由网络反算，注入流
自带温度（气体总温口径）。
压力源（FM Source: Pressure）：给定压力+温度，流量由节点连续性反算；
总压口径并入总压边界映射（滞止容器语义），静压口径直达端口静压。
"""

import math
import os

import pytest

from flowturbine.core.components import (
    FlowSource,
    InternalDuct,
    Pipe,
    PressureSource,
)
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.solver import ThermalSolver
from flowturbine.core.topology_lint import lint_network
from flowturbine.io.project_io import save_project, load_project


def _water():
    return Fluid("Water", 300.0, 2e5)


def _air():
    return Fluid("Air", 500.0, 5e5)


# ------------------------------------------------------------ 水力：流量源

def test_flow_source_liquid_extract():
    """液体流量源抽出：管道流量守恒 q1 − q2 + s = 0，节点压力反算。"""
    net = Network()
    net.add_node("tank", pressure=4e5)
    net.add_component(Pipe("P1", "tank", "mid", length=5.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "mid", "out", length=5.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "mid", volume_flow=2e-4,
                                 direction="extract"))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    q1 = r["components"]["P1"]["flow_rate"]
    q2 = r["components"]["P2"]["flow_rate"]
    fs = r["components"]["FS1"]["flow_rate"]
    assert math.isclose(q1 - q2 + fs, 0.0, abs_tol=1e-12)
    assert fs == -2e-4 and q1 > 0


def test_flow_source_liquid_inject_drives_network():
    """液体流量源注入驱动串段管网：流量一致、沿程压力递减。"""
    net = Network()
    net.add_component(Pipe("P1", "a", "b", length=10.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "b", "c", length=10.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "a", volume_flow=5e-4,
                                 direction="inject"))
    net.add_component(PressureSource("PS1", "c", pressure=3e5,
                                     pressure_type="static",
                                     total_temperature=300.0))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    # 串段流量一致（残差绝对容差 1e-9 对小流量为 ~2e-6 相对）
    for cid in ("P1", "P2"):
        assert math.isclose(r["components"][cid]["flow_rate"], 5e-4,
                            rel_tol=1e-5)
    # 沿程压力递减，源注入节点压力最高
    pa, pb, pc = (r["node_pressures"][n] for n in ("a", "b", "c"))
    assert pa > pb > pc > 0
    # 压力源抽吸量 = 注入量
    assert math.isclose(r["components"]["PS1"]["flow_rate"], -5e-4,
                        rel_tol=1e-5)


def test_flow_source_gas_with_duct():
    """气体流量源注入 + 内部导管 + 压力源：质量流量闭环。"""
    net = Network()
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.05,
                                 direction="inject", total_temperature=700.0))
    net.add_component(InternalDuct("D1", "n0", "n1", length=0.4,
                                   flow_area=2e-4, hydraulic_diameter=0.016,
                                   n_internal=10))
    net.add_component(PressureSource("PS1", "n1", pressure=4.2e5,
                                     pressure_type="total",
                                     total_temperature=600.0))
    r = SteadySolver(net, _air()).solve()
    assert r["converged"]
    assert math.isclose(r["components"]["FS0"]["mass_flow"], 0.05, rel_tol=1e-6)
    assert math.isclose(r["components"]["D1"]["mass_flow"], 0.05, rel_tol=1e-6)
    # 压力源在出口吸收流量（供给量为负）
    assert math.isclose(r["components"]["PS1"]["mass_flow"], -0.05,
                        rel_tol=1e-5)
    # 进口节点压力高于压力源（摩擦+动压头）
    assert r["node_pressures"]["n0"] > 4.2e5


# ------------------------------------------------------------ 水力：压力源

def test_pressure_source_pair_drives_pipe():
    """两个压力源夹一段管道：流量与 flow_at(dp) 闭式解一致。"""
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=8.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    water = _water()
    r = SteadySolver(net, water).solve()
    assert r["converged"]
    q = r["components"]["P1"]["flow_rate"]
    q_ref = net.components["P1"].flow_at(1e5, water)
    assert math.isclose(q, q_ref, rel_tol=1e-9)
    # 压力源供给量 = 管道流量（连续性反算）
    assert math.isclose(r["components"]["PS1"]["flow_rate"], q, rel_tol=1e-9)
    assert math.isclose(r["components"]["PS2"]["flow_rate"], -q, rel_tol=1e-9)


def test_pressure_source_static_direct_port():
    """静压口径压力源：节点静压 = 设定值，直达元件端口。"""
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["a"], 4e5, rel_tol=1e-12)
    assert math.isclose(r["components"]["P1"]["flow_rate"], 0.0, abs_tol=1e-12)


def test_pressure_source_total_overrides_node_props():
    """同节点同时给节点总压边界与压力源：源值优先。"""
    net = Network()
    net.add_node("a", total_pressure=3e5, total_temperature=500.0)
    net.add_node("b", pressure=2.8e5)
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="total",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["a"], 5e5, rel_tol=1e-12)
    kinds = [i["kind"] for i in lint_network(net)]
    assert "bc_conflict" in kinds


def test_t0_ref_dedup_node_and_source_same_value():
    """节点与源元件同填同一 total_temperature：去重后取该值（回归）。

    旧实现按条目数判断——节点值与源值并存（面板显式填写的正常状态）
    时 len(t0s)==2，参考总温错误退回工质温度 293.15 K，气体孔口流量
    偏大 ~40%（sqrt(573.15/293.15)）。
    """
    from flowturbine.core.components import Orifice

    def build(with_source_temp: bool) -> Network:
        net = Network()
        net.add_node("a", total_pressure=1093000.0,
                     total_temperature=573.15)
        net.add_node("b")
        net.add_component(Orifice("F1", "a", "b", diameter=0.007, Cd=0.8))
        src_kw = {"pressure": 1093000.0, "pressure_type": "total"}
        if with_source_temp:
            src_kw["total_temperature"] = 573.15
        net.add_component(PressureSource("PS1", "a", **src_kw))
        net.add_component(PressureSource("PS2", "b", pressure=1092800.0,
                                         pressure_type="static"))
        return net

    m_ref = SteadySolver(build(False), Fluid("Air", 293.15)).solve()[
        "components"]["F1"]["mass_flow"]
    m = SteadySolver(build(True), Fluid("Air", 293.15)).solve()[
        "components"]["F1"]["mass_flow"]
    assert math.isclose(m, m_ref, rel_tol=1e-9)


def test_t0_ref_source_overrides_stale_node_value():
    """源元件 total_temperature 与节点值不同：源值覆盖节点旧值（回归）。

    用户在源元件面板填新温度而节点残留旧值时，水力参考总温应以
    源元件值为准（FM 语义：进气温度由 Source: Pressure 的 Constant
    Temperature 给定），节点值无需手动清除。旧实现两者并存即退回
    工质温度 293.15 K，比节点旧值错得更远。
    """
    from flowturbine.core.components import Orifice

    def build(node_temp, source_temp):
        net = Network()
        net.add_node("a", total_pressure=1093000.0,
                     total_temperature=node_temp)
        net.add_node("b")
        net.add_component(Orifice("F1", "a", "b", diameter=0.007, Cd=0.8))
        net.add_component(PressureSource("PS1", "a", pressure=1093000.0,
                                         pressure_type="total",
                                         total_temperature=source_temp))
        net.add_component(PressureSource("PS2", "b", pressure=1092800.0,
                                         pressure_type="static"))
        return net

    s = SteadySolver(build(680.3, 287.99), Fluid("Air", 293.15))
    s._setup_compressible()
    assert s._t0_ref == 287.99        # 源值覆盖节点旧值 680.3
    s2 = SteadySolver(build(680.3, None), Fluid("Air", 293.15))
    s2._setup_compressible()
    assert s2._t0_ref == 680.3        # 源未填时用节点值


# ------------------------------------------------------------ 传热

def test_flow_source_injection_temperature_seeds_node():
    """流量源注入总温播种节点：纯注入节点温度 = 注入总温。"""
    net = Network()
    net.add_node("sink", pressure=4e5)
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.02,
                                 direction="inject", total_temperature=700.0))
    net.add_component(Pipe("P1", "n0", "sink", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    tr = ThermalSolver(net, "Air", inlet_temperature=500.0).solve()
    assert tr.node_temperatures["n0"] == pytest.approx(700.0, rel=1e-9)
    # 管道出口直通注入温度
    assert tr.components["P1"]["t_out"] == pytest.approx(700.0, rel=1e-9)


def test_flow_source_injection_mixes_at_junction():
    """流量源注入与到达流按热容加权混合。"""
    net = Network()
    net.add_node("src", pressure=4.5e5, total_temperature=500.0)
    net.add_node("sink", pressure=4.0e5)
    net.add_component(Pipe("P1", "src", "mid", length=2.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "mid", "sink", length=2.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS0", "mid", mass_flow=0.01,
                                 direction="inject", total_temperature=700.0))
    solver = ThermalSolver(net, "Air", inlet_temperature=500.0)
    tr = solver.solve()
    hyd = tr.hydraulic
    m_pipe = hyd["components"]["P1"]["mass_flow"]
    m_fs = hyd["components"]["FS0"]["mass_flow"]
    p_ref = solver.reference_pressure
    cp500 = Fluid("Air", 500.0, p_ref).cp
    cp700 = Fluid("Air", 700.0, p_ref).cp
    t_mix = ((m_pipe * cp500 * 500.0 + m_fs * cp700 * 700.0)
             / (m_pipe * cp500 + m_fs * cp700))
    # 管道侧 cp 在元件平均压力下评估，与参考压力公式存在微小偏差
    assert tr.node_temperatures["mid"] == pytest.approx(t_mix, rel=1e-4)


def test_pressure_source_temperature_is_boundary_source():
    """压力源温度作为温度源播种下游（气体总温口径）。"""
    net = Network()
    net.add_node("sink", pressure=4e5)
    net.add_component(PressureSource("PS0", "n0", pressure=5e5,
                                     pressure_type="total",
                                     total_temperature=650.0))
    net.add_component(Pipe("P1", "n0", "sink", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    tr = ThermalSolver(net, "Air", inlet_temperature=500.0).solve()
    assert tr.node_temperatures["n0"] == pytest.approx(650.0, rel=1e-9)


# ---------------------------------------------- 压力源参考直径（FM Reference Diameter）

def test_pressure_source_ref_diameter_self_consistent():
    """参考直径静压源：节点值 = p_s + ½ρ(Q/A_ref)² 精确自洽（液体）。

    FM Source: Pressure 静压口径 Reference Diameter 语义：源给定静压
    位于参考直径截面，供给量 Q 流经该截面加速，节点腔室总压抬高
    动压头——复现 FM 报告"节点值 = 源给定 + 源臂速度头"。
    """
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="static",
                                     reference_diameter=0.025,
                                     total_temperature=300.0))
    net.add_component(Pipe("P1", "a", "b", length=8.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=300.0))
    water = _water()
    r = SteadySolver(net, water).solve()
    assert r["converged"]
    q = r["components"]["P1"]["flow_rate"]
    assert q > 0 and r["outer_passes"] > 1
    a_ref = 0.25 * math.pi * 0.025 ** 2
    expect = 5e5 + 0.5 * water.density * (q / a_ref) ** 2
    assert math.isclose(r["node_pressures"]["a"], expect,
                        rel_tol=1e-12, abs_tol=0.5)
    assert r["components"]["PS1"]["pressure_eff"] == pytest.approx(
        expect, abs=0.5)
    # 动压自反馈增强驱动：高于同网络纯静压口径的流量
    net0 = Network()
    net0.add_component(PressureSource("PS1", "a", pressure=5e5,
                                      pressure_type="static",
                                      total_temperature=300.0))
    net0.add_component(Pipe("P1", "a", "b", length=8.0, diameter=0.03,
                            roughness=4.6e-5))
    net0.add_component(PressureSource("PS2", "b", pressure=4e5,
                                      pressure_type="static",
                                      total_temperature=300.0))
    q0 = SteadySolver(net0, water).solve()["components"]["P1"]["flow_rate"]
    assert q > q0


def test_pressure_source_ref_diameter_degenerates_static():
    """参考直径极大（动压头→0）：退化为纯静压口径。"""
    def build(d_ref):
        net = Network()
        kw = dict(pressure=5e5, pressure_type="static",
                  total_temperature=300.0)
        if d_ref:
            kw["reference_diameter"] = d_ref
        net.add_component(PressureSource("PS1", "a", **kw))
        net.add_component(Pipe("P1", "a", "b", length=8.0, diameter=0.03,
                               roughness=4.6e-5))
        net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                         pressure_type="static",
                                         total_temperature=300.0))
        return net

    water = _water()
    r = SteadySolver(build(10.0), water).solve()
    r0 = SteadySolver(build(None), water).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["a"], 5e5, abs_tol=0.1)
    assert math.isclose(r["components"]["P1"]["flow_rate"],
                        r0["components"]["P1"]["flow_rate"], rel_tol=1e-6)
    assert r["outer_passes"] >= 1


def test_pressure_source_ref_diameter_backflow_clamp():
    """倒灌（网络向源注入）：动压头 clamp 为 0，节点 = 设定静压。

    FM 静压源吸收时节点按设定值原值处理（报告实证），且吸收减速
    增压属源臂内部语义不在网络侧叠加；clamp 同时使外循环 g 在倒灌
    支上线性化（g = p − p_s），防割线跨 inject/extract kink 失真。
    """
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=4e5,
                                     pressure_type="static",
                                     reference_diameter=0.025,
                                     total_temperature=300.0))
    net.add_component(Pipe("P1", "b", "a", length=8.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=5e5,
                                     pressure_type="static",
                                     total_temperature=300.0))
    water = _water()
    r = SteadySolver(net, water).solve()
    assert r["converged"]
    assert r["components"]["PS1"]["flow_rate"] < 0.0   # 倒灌（吸收）
    assert math.isclose(r["node_pressures"]["a"], 4e5,
                        rel_tol=1e-12, abs_tol=1e-6)


def test_pressure_source_ref_diameter_gas_local_density():
    """气体参考直径源：当地密度动压头自洽（独立复算核对）。

    ρ 取参考截面当地值（p_eff/(R·T_loc)，T_loc = T0 − v²/2cp，
    与孔板 arm1 动压同式）；测试内独立定点复算整个 p_eff-ρ-v 耦合。
    """
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=1.1e6,
                                     pressure_type="static",
                                     reference_diameter=0.025,
                                     total_temperature=650.0))
    # 高阻抗支路（A_pipe < A_ref，定点增益 < 1）：参考直径远小于
    # 连接管道且驱动充裕时无有限自洽解（参考截面节流壅塞工况），
    # 属不适定用法
    net.add_component(Pipe("P1", "a", "b", length=4.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_node("b", pressure=1.0e6)
    air = _air()
    r = SteadySolver(net, air).solve()
    assert r["converged"]
    m = r["components"]["P1"]["mass_flow"]
    assert m > 0 and r["outer_passes"] > 1
    a_ref = 0.25 * math.pi * 0.025 ** 2
    # 独立复算：p_eff = p_s + ½ρv²、ρ = p_eff/(R·(T0−v²/2cp)) 定点
    rho = air.density
    p_eff = 1.1e6
    for _ in range(60):
        v = m / (rho * a_ref)
        head = 0.5 * rho * v * v
        p_eff = 1.1e6 + head
        t_loc = max(650.0 - v * v / (2.0 * air.cp), 30.0)
        rho_new = p_eff / (air.gas_constant * t_loc)
        if abs(rho_new - rho) <= 1e-12 * rho:
            rho = rho_new
            break
        rho = 0.5 * rho + 0.5 * rho_new
    assert math.isclose(r["node_pressures"]["a"], p_eff, abs_tol=0.5)


def _net_duct_ref(p_s, p_out, d_ref):
    """duct K 重构算例（FM 口径）：d_ref=None 为纯静压口径。"""
    net = Network()
    kw = dict(pressure=p_s, pressure_type="static",
              total_temperature=288.0)
    if d_ref:
        kw["reference_diameter"] = d_ref
    net.add_component(PressureSource("PS1", "in", **kw))
    net.add_component(InternalDuct("D", "in", "out", length=0.5,
                                   flow_area=1.767e-4,
                                   hydraulic_diameter=0.015,
                                   friction_option="loss_k",
                                   loss_coefficient=0.4336, n_internal=20))
    net.add_node("out", pressure=p_out)
    return net


def test_pressure_source_ref_diameter_matches_manual_head():
    """FM 对标口径：自动自洽 vs 手动两步（节点值 = 源给定 + 速度头）。

    FM 静压源对齐规则（docs/fm_manual_notes.md）：按报告节点值填
    （= 源给定 + 源臂速度头）或用 reference_diameter 自动算。重构
    duct K 算例（K=0.4336，FM 报告 150 Pa = 0.4336·½·12.87·7.34²；
    原始边界数值随手册笔记丢失，此处锁定口径与自洽方向）：手动法
    速度头按纯静压解流量一步外推（偏低），自动法随解流量自洽，
    两者偏差应在 FM 对标带宽（±8%）内。
    """
    air = Fluid("Air", 288.0, 1093000.0)
    p_s, p_out, d_ref = 1093000.0, 1092850.0, 0.025
    a_ref = 0.25 * math.pi * d_ref ** 2
    r_auto = SteadySolver(_net_duct_ref(p_s, p_out, d_ref), air).solve()
    m_auto = r_auto["components"]["D"]["mass_flow"]
    # 手动两步：纯静压解 → ρ 用源驻点条件 → 节点值 = p_s + ½ρ(Q/A_ref)²
    r0 = SteadySolver(_net_duct_ref(p_s, p_out, None), air).solve()
    m0 = r0["components"]["D"]["mass_flow"]
    rho0 = p_s / (air.gas_constant * 288.0)
    v0 = m0 / (rho0 * a_ref)
    r1 = SteadySolver(_net_duct_ref(p_s + 0.5 * rho0 * v0 * v0, p_out,
                                    None), air).solve()
    m1 = r1["components"]["D"]["mass_flow"]
    assert r_auto["converged"] and r0["converged"] and r1["converged"]
    assert m_auto > m0 and m1 > m0          # 动压头增强驱动
    assert math.isclose(m_auto, m1, rel_tol=0.08)


def test_pressure_source_ref_diameter_validation():
    """构造校验：参考直径必须为正，且仅静压口径可用。"""
    with pytest.raises(ValueError, match="reference_diameter"):
        PressureSource("PS", "a", pressure_type="static",
                       reference_diameter=-0.025)
    with pytest.raises(ValueError, match="static"):
        PressureSource("PS", "a", pressure_type="total",
                       reference_diameter=0.025)
    ps = PressureSource("PS", "a", pressure_type="static",
                        reference_diameter=0.025)
    assert ps.reference_area() == pytest.approx(0.25 * math.pi * 0.025 ** 2)
    assert PressureSource("PS", "a").reference_area() is None


def test_no_ref_sources_reports_single_pass():
    """无参考直径源的网络外循环次数 = 1（回归：结果键始终存在）。"""
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="static",
                                     total_temperature=300.0))
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    net.add_node("b", pressure=4e5)
    r = SteadySolver(net, _water()).solve()
    assert r["converged"] and r["outer_passes"] == 1


# ------------------------------------------------------------ lint

def test_lint_sources_count_as_boundary_and_injection():
    """源元件满足边界/注入要求，不误报 no_boundary。"""
    net = Network()
    net.add_component(Pipe("P1", "a", "b", length=1.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "a", volume_flow=1e-4,
                                 direction="inject"))
    net.add_component(PressureSource("PS1", "b", pressure=3e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    kinds = [i["kind"] for i in lint_network(net)]
    assert "no_boundary" not in kinds
    assert "dead_end" not in kinds


# ------------------------------------------------------------ 序列化 / 构造校验

def test_sources_serialize_roundtrip(tmp_path):
    """源元件参数与单端口连接性保存/加载往返一致。"""
    net = Network()
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.05,
                                 direction="extract", total_temperature=700.0))
    net.add_component(PressureSource("PS0", "n1", pressure=4.2e5,
                                     pressure_type="static",
                                     temperature=300.0,
                                     reference_diameter=0.025))
    net.add_component(Pipe("P1", "n0", "n1", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    path = str(tmp_path / "sources.ftproj.json")
    save_project(net, _air(), path)
    net1, _ = load_project(path)
    fs = net1.components["FS0"]
    assert fs.upstream == "n0" and fs.downstream is None
    assert fs.mass_flow == 0.05 and fs.direction == "extract"
    assert fs.total_temperature == 700.0
    ps = net1.components["PS0"]
    assert ps.pressure == 4.2e5 and ps.pressure_type == "static"
    assert ps.temperature == 300.0 and ps.total_temperature is None
    assert ps.reference_diameter == 0.025
    # 求解行为往返一致
    air = _air()
    r0 = SteadySolver(net, air).solve()
    r1 = SteadySolver(net1, air).solve()
    assert math.isclose(r0["components"]["P1"]["mass_flow"],
                        r1["components"]["P1"]["mass_flow"], rel_tol=1e-9)


def test_source_rejects_downstream_and_negative_flow():
    """单端口元件拒绝下游节点；流量幅值非负。"""
    with pytest.raises(ValueError):
        FlowSource("FS", "a", "b")
    with pytest.raises(ValueError):
        PressureSource("PS", "a", "b")
    with pytest.raises(ValueError):
        FlowSource("FS", "a", mass_flow=-1.0)
    with pytest.raises(ValueError):
        FlowSource("FS", "a", direction="wrong")


def test_source_default_params_constructible():
    """GUI 新建默认参数可直接构造（总温/温度缺省 None）。"""
    fs = FlowSource("FS", "a", mass_flow=0.0, volume_flow=0.0,
                    direction="inject", total_temperature=None,
                    temperature=None)
    assert fs.signed_injection(True) == 0.0
    assert fs.source_temperature(True) is None


# ------------------------------------------------------------ GUI

def test_gui_source_panel_and_canvas():
    """属性面板渲染源元件（下拉框/℃ 转换），画布建源符号。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from flowturbine.gui.document import ProjectDocument
    from flowturbine.gui.widgets.property_panel import PropertyPanel
    from flowturbine.gui.widgets.topology_canvas import TopologyCanvas

    doc = ProjectDocument()
    net = doc.network
    net.add_node("a")
    net.add_component(FlowSource("FS1", "a", mass_flow=0.05,
                                 total_temperature=700.0))
    panel = PropertyPanel(doc)
    panel.show_component("FS1")
    editors = panel._param_editors
    assert set(editors) == {"mass_flow", "volume_flow", "direction",
                            "total_temperature", "temperature"}
    assert editors["direction"][0].currentText() == "inject"
    w, _getter = editors["total_temperature"]
    w.setText("426.85")  # ℃ -> K
    panel._apply_component("FS1")
    assert net.components["FS1"].total_temperature == pytest.approx(700.0)

    canvas = TopologyCanvas(doc)
    assert "FS1" in canvas._comp_items
    canvas._comp_items["FS1"].set_result(0.05, 0.0)


def test_gui_source_panel_apply_without_downstream():
    """单端口源元件面板编辑：下游留空也必须能提交（回归）。

    旧面板校验强制"上下游节点不能为空"，源元件下游留空被拒——
    显示"无效"且参数修改静默失效；且空字符串传给构造器会被
    "不接受下游节点"校验拒绝。
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from flowturbine.gui.document import ProjectDocument
    from flowturbine.gui.widgets.property_panel import PropertyPanel

    doc = ProjectDocument()
    net = doc.network
    net.add_node("a")
    net.add_component(PressureSource("PS1", "a", pressure=1.0e6))
    panel = PropertyPanel(doc)
    panel.show_component("PS1")
    assert panel._edit_down is None          # 单端口：无下游编辑框
    spin, _getter = panel._param_editors["pressure"]
    spin.setValue(1.5e6)
    assert panel._apply_component() is True
    assert net.components["PS1"].pressure == pytest.approx(1.5e6)
