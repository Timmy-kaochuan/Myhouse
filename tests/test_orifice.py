"""Orifice（孔板/气膜孔）元件测试。"""

import math

import pytest

from flowturbine.core.components import Orifice, Pipe
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.io.project_io import load_project, save_project


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", 293.15)


def test_construction_and_area():
    o = Orifice("F-1", "a", "b", diameter=0.0005, Cd=0.7, count=10)
    assert o.area == pytest.approx(10 * math.pi * 0.0005 ** 2 / 4)
    with pytest.raises(ValueError):
        Orifice("F-x", "a", "b", diameter=0.0)
    with pytest.raises(ValueError):
        Orifice("F-x", "a", "b", diameter=0.0005, count=0)


def test_pressure_drop_flow_at_roundtrip(water):
    """Δp->Q->Δp 正反一致性（任意流量）。"""
    o = Orifice("F-1", "a", "b", diameter=0.0005, Cd=0.75, count=8)
    for q in (1e-6, 5e-5, 3e-4, 1e-3):
        dp = o.pressure_drop(q, water)
        assert dp > 0
        assert o.flow_at(dp, water) == pytest.approx(q, rel=1e-6)
    assert o.pressure_drop(-q, water) == o.pressure_drop(q, water)  # 对称


def test_count_scaling(water):
    """同压差下流量与孔数成正比。"""
    rho = water.density
    a1 = math.pi * 0.0005 ** 2 / 4
    o1 = Orifice("F-1", "a", "b", diameter=0.0005, Cd=0.7, count=1)
    o8 = Orifice("F-2", "a", "b", diameter=0.0005, Cd=0.7, count=8)
    dp = 0.5 * rho * (2.0 / (0.7 * a1)) ** 2  # 令单孔 Q=2 m³/s 的压差
    q1, q8 = o1.flow_at(dp, water), o8.flow_at(dp, water)
    assert q8 == pytest.approx(8 * q1, rel=1e-6)


def test_hand_formula(water):
    """与手算孔口方程对比：Q = Cd·A·sqrt(2Δp/ρ)。"""
    o = Orifice("F-1", "a", "b", diameter=0.0005, Cd=0.7, count=1)
    dp = 50000.0  # 50 kPa
    expected = 0.7 * o.area * math.sqrt(2 * dp / water.density)
    assert o.flow_at(dp, water) == pytest.approx(expected, rel=1e-6)


def test_network_three_film_hole_rows(water):
    """供气腔 + 三排气膜孔排 -> 主流压力边界，验证流量分配。

    手算：每排 Q_i = Cd·A_i·sqrt(2·(p_cav - p_main)/ρ)，
    三排并联流量相加即为供气总流量。
    """
    p_cav, p_main = 3.0e5, 2.0e5  # 冷却腔压力与叶外主流静压 [Pa]
    net = Network()
    net.add_node("supply", pressure=p_cav)
    net.add_node("main", pressure=p_main)  # 叶外主流边界（共用）
    rows = [("row1", 0.0005, 40), ("row2", 0.0005, 60), ("row3", 0.0008, 20)]
    for cid, d, n in rows:
        net.add_node(f"腔-{cid}")
        net.add_component(Pipe(f"通道-{cid}", "supply", f"腔-{cid}",
                               length=0.05, diameter=0.01, roughness=4.6e-5))
        net.add_component(Orifice(cid, f"腔-{cid}", "main",
                                  diameter=d, Cd=0.7, count=n))

    result = SteadySolver(net, water).solve()
    assert result["converged"]

    dp_cav = p_cav - p_main
    total_expected = 0.0
    for cid, d, n in rows:
        a = n * math.pi * d ** 2 / 4
        total_expected += 0.7 * a * math.sqrt(2 * dp_cav / water.density)
    total_actual = sum(info["flow_rate"]
                       for cid, info in result["components"].items()
                       if cid.startswith("row"))
    assert total_actual == pytest.approx(total_expected, rel=2e-3)


def test_serialization_roundtrip(tmp_path):
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b")
    net.add_component(Orifice("F-1", "a", "b", diameter=0.0006, Cd=0.75,
                              count=12))
    path = str(tmp_path / "proj.json")
    save_project(net, Fluid("Water", 293.15), path)
    net2, _ = load_project(path)
    o = net2.components["F-1"]
    assert isinstance(o, Orifice)
    assert o.diameter == pytest.approx(0.0006)
    assert o.Cd == pytest.approx(0.75)
    assert o.count == 12
    assert o.area == pytest.approx(net.components["F-1"].area)


# ---------------------------------------------------------------------------
# 气体双口径：flowmaster（默认，FM 对标）与 textbook（能量守恒）
# 边界取自 Flowmaster 对标算例：10.93/10.928 bar、Air 680.3 K、7 mm 单孔
# ---------------------------------------------------------------------------

_P0U, _P0D, _T0, _D_HOLE = 1093000.0, 1092800.0, 680.3, 0.007
_R_GAS, _GAMMA = 287.0, 1.4
_A_HOLE = math.pi * _D_HOLE ** 2 / 4
_RHO0 = _P0U / (_R_GAS * _T0)
_CRIT = (2.0 / (_GAMMA + 1.0)) ** (_GAMMA / (_GAMMA - 1.0))


def _fm_network(cd: float, model: str) -> tuple[Network, Fluid]:
    net = Network()
    net.add_node("N1", total_pressure=_P0U, total_temperature=_T0)
    net.add_node("N2", total_pressure=_P0D)
    net.add_component(Orifice("C3", "N1", "N2", diameter=_D_HOLE, Cd=cd,
                              model=model))
    return net, Fluid("Air", 293.15)


def _psi_reference(p1: float, p2: float) -> float:
    """可压缩流函数参考值（FM Eq2-3 合并式）。"""
    r = p2 / p1
    if r <= _CRIT:
        x = _CRIT ** (2.0 / _GAMMA) - _CRIT ** ((_GAMMA + 1.0) / _GAMMA)
    else:
        x = r ** (2.0 / _GAMMA) - r ** ((_GAMMA + 1.0) / _GAMMA)
    return math.sqrt(2.0 * _GAMMA / (_R_GAS * _T0 * (_GAMMA - 1.0)) * x)


def test_model_default_and_validation():
    o = Orifice("F-1", "a", "b", diameter=0.001, Cd=0.7)
    assert o.model == "flowmaster"  # 默认口径保持 FM 对标语义
    with pytest.raises(ValueError):
        Orifice("F-x", "a", "b", diameter=0.001, Cd=0.7, model="iso")


def test_textbook_matches_reference_three_cd():
    """textbook 口径：三点与可压缩流函数解析值对照（静压差驱动）。"""
    # 解析参考值 [g/s]（手算核对：CdA·p1·ψ(p2/p1)）
    reference = {0.576: 1.04878, 0.825: 1.50219, 0.9: 1.63836}
    for cd, expect_g in reference.items():
        net, fluid = _fm_network(cd, "textbook")
        result = SteadySolver(net, fluid).solve()
        assert result["converged"]
        m = result["components"]["C3"]["mass_flow"]
        assert m * 1e3 == pytest.approx(expect_g, rel=5e-4), (
            f"Cd={cd}: {m*1e3:.4f} vs {expect_g:.4f} g/s")
        # 与不可压教科书式差异 < 0.1%（可压缩修正量级）
        incompressible = cd * _A_HOLE * math.sqrt(2.0 * _RHO0 * 200.0)
        assert abs(m / incompressible - 1.0) < 1e-3


def test_textbook_energy_ceiling():
    """textbook 口径受能量守恒约束：Cd→1 收敛到物理上限 A·sqrt(2ρΔp)。"""
    ceiling = _A_HOLE * math.sqrt(2.0 * _RHO0 * 200.0)  # Cd=1 上限
    net, fluid = _fm_network(0.999, "textbook")
    m = SteadySolver(net, fluid).solve()["components"]["C3"]["mass_flow"]
    assert m < ceiling
    assert m == pytest.approx(0.999 * ceiling, rel=2e-3)


def test_flowmaster_regression_three_cd():
    """flowmaster 口径回归：三点对标数值不变（含动压反馈的割线求解）。"""
    reference = {0.576: 1.2828, 0.825: 2.6552, 0.9: 3.7482}
    for cd, expect_g in reference.items():
        net, fluid = _fm_network(cd, "flowmaster")
        result = SteadySolver(net, fluid).solve()
        assert result["converged"]
        m = result["components"]["C3"]["mass_flow"]
        assert m * 1e3 == pytest.approx(expect_g, rel=3e-3), (
            f"Cd={cd}: {m*1e3:.4f} vs {expect_g:.4f} g/s")


def test_textbook_counterflow_symmetric():
    """textbook 口径反向压差对称返回负流量。"""
    net = Network()
    net.add_node("a", total_pressure=_P0D, total_temperature=_T0)
    net.add_node("b", total_pressure=_P0U)
    net.add_component(Orifice("C3", "a", "b", diameter=_D_HOLE, Cd=0.9,
                              model="textbook"))
    m = SteadySolver(net, Fluid("Air", 293.15)).solve()["components"]["C3"][
        "mass_flow"]
    assert m < 0
    assert abs(m) == pytest.approx(1.63836e-3, rel=5e-4)


def test_flowmaster_total_to_static_no_backflow():
    """总压→静压边界（flowmaster_test4 案例）：不得误判倒灌。

    历史缺陷：solve() 的节点级外层动压松弛与孔板 FM 口径 arm1 动压
    自反馈双重计入，首轮正常解后上游管口静压被压到低于下游静压
    （FM 口径动压头 847 Pa > 净压差 200 Pa），元件按静压差误判倒灌，
    动压头变双侧叠加（驱动 = 净压差 + 2×动压），2Cd²>1 正反馈发散
    锁进倒灌伪不动点（曾输出 −38.8 g/s、v=167 m/s 且 converged 误报）。
    修复后容器口径直达元件方程，解与静压-静压同参数一致。
    """
    fluid = Fluid("Air", 293.15)
    net = Network()
    net.add_node("N1", total_pressure=_P0U, total_temperature=_T0)
    net.add_node("N3", pressure=_P0D)
    net.add_component(Orifice("C3", "N1", "N3", diameter=_D_HOLE, Cd=0.9,
                              model="flowmaster"))
    res = SteadySolver(net, fluid).solve()
    assert res["converged"]
    m = res["components"]["C3"]["mass_flow"]
    assert m > 0.0  # 正向流动，不倒灌
    # 与静压-静压同参数解一致（容器口径 = 静压口径）
    net2 = Network()
    net2.add_node("N1", pressure=_P0U, total_temperature=_T0)
    net2.add_node("N3", pressure=_P0D)
    net2.add_component(Orifice("C3", "N1", "N3", diameter=_D_HOLE, Cd=0.9,
                               model="flowmaster"))
    m2 = SteadySolver(net2, fluid).solve()["components"]["C3"]["mass_flow"]
    assert m == pytest.approx(m2, rel=1e-3)


def test_flowmaster_backflow_network_converges():
    """真倒灌网络（下游总压更高）稳定收敛、负流量与正向对称。

    外层松弛删除后，倒灌支动压头只在本侧（下游）计入一次，不再与
    节点级扣减叠加成 2×dyn 正反馈——倒灌解稳定存在且与正向解
    流量对称（同为 200 Pa 驱动的 FM 口径值）。
    """
    fluid = Fluid("Air", 293.15)
    net = Network()
    net.add_node("N1", pressure=_P0D)               # 上游静压（低压）
    net.add_node("N3", total_pressure=_P0U,         # 下游总压（高压）
                 total_temperature=_T0)
    net.add_component(Orifice("C3", "N1", "N3", diameter=_D_HOLE, Cd=0.9,
                              model="flowmaster"))
    res = SteadySolver(net, fluid).solve()
    assert res["converged"]
    m = res["components"]["C3"]["mass_flow"]
    assert m < 0.0
    fwd = Network()
    fwd.add_node("N1", pressure=_P0U, total_temperature=_T0)
    fwd.add_node("N3", pressure=_P0D)
    fwd.add_component(Orifice("C3", "N1", "N3", diameter=_D_HOLE, Cd=0.9,
                              model="flowmaster"))
    m_fwd = SteadySolver(fwd, fluid).solve()["components"]["C3"]["mass_flow"]
    assert -m == pytest.approx(m_fwd, rel=1e-3)


def test_pipeline_total_bc_tap_consistency():
    """管道类元件的总压边界：tap 解收敛到联合定点真值。

    _tap_solve 对 g(x) = ½ρ_tap·v² − x 用 brentq 全局求根（dyn 过半
    的高增益区定点/阻尼/割线均不可靠），内层精确收敛；这里用独立
    复算的联合定点（dyn 与管内密度同环）验证 tap 解即真值。
    等效静压边界解仅做宽一致断言：静压路径的密度定点只有 5 轮，
    M≈0.65 区截断误差 ~1%（两条路径共享同一不动点，仅截断程度不同）。
    """
    from scipy.optimize import brentq

    from flowturbine.core.solver.steady import _DensityFluid

    fluid = Fluid("Air", 293.15)
    net = Network()
    net.add_node("in", total_pressure=5.0e5, total_temperature=300.0)
    net.add_node("out", pressure=3.0e5)
    net.add_component(Pipe("P1", "in", "out", length=1.0, diameter=0.05))
    res_t = SteadySolver(net, fluid).solve()
    assert res_t["converged"]
    c = res_t["components"]["P1"]
    q_t, v = c["flow_rate"], c["velocity"]
    assert q_t > 0  # 不倒灌

    # 独立复算联合定点真值。动压密度与 _tap_solve 的 _local_density
    # 同口径：P0/(R·(T0_ref−v²/2cp))，T0_ref 取单一总温边界值 300 K
    def rho_tap_of(v_val: float) -> float:
        t_loc = max(300.0 - v_val ** 2 / (2.0 * fluid.cp), 30.0)
        return 5.0e5 / (fluid.gas_constant * t_loc)

    pipe = net.components["P1"]
    dp0 = 5.0e5 - 3.0e5
    rho = fluid.density
    q_ref = 0.0
    for _ in range(100):
        def f_dyn(xx: float) -> float:
            q_x = pipe.flow_at(dp0 - xx, _DensityFluid(fluid, rho))
            v_x = pipe.velocity(abs(q_x))
            return 0.5 * rho_tap_of(v_x) * v_x * v_x - xx

        x = brentq(f_dyn, 0.0, dp0, xtol=1e-9, rtol=1e-12)
        q_ref = pipe.flow_at(dp0 - x, _DensityFluid(fluid, rho))
        v_ref = pipe.velocity(abs(q_ref))
        p_avg = 0.5 * (5.0e5 + 3.0e5 - x)
        rho_new = p_avg / (fluid.gas_constant
                           * max(300.0 - v_ref ** 2 / (2.0 * fluid.cp), 30.0))
        if abs(rho_new - rho) <= 1e-7 * rho:
            rho = rho_new
            break
        rho = rho_new
    assert q_t == pytest.approx(q_ref, rel=1e-3)

    # 等效静压边界解（反推动压口径与 _tap_solve 一致）：宽一致，
    # 容差覆盖静压路径 5 轮密度定点的截断误差
    dyn = 0.5 * rho_tap_of(v) * v ** 2
    net2 = Network()
    net2.add_node("in", pressure=5.0e5 - dyn, total_temperature=300.0)
    net2.add_node("out", pressure=3.0e5)
    net2.add_component(Pipe("P1", "in", "out", length=1.0, diameter=0.05))
    res_s = SteadySolver(net2, fluid).solve()
    assert res_s["converged"]
    assert q_t == pytest.approx(res_s["components"]["P1"]["flow_rate"],
                                rel=2e-2)


def test_serialization_model_roundtrip(tmp_path):
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b")
    net.add_component(Orifice("F-1", "a", "b", diameter=0.0006, Cd=0.75,
                              count=12, model="textbook"))
    path = str(tmp_path / "proj.json")
    save_project(net, Fluid("Water", 293.15), path)
    net2, _ = load_project(path)
    assert net2.components["F-1"].model == "textbook"


# ---------------------------------------------------------------------------
# K 驱动（已知损失系数可选覆盖，非 FM 输入）：FM 的 Cd Discrete Loss 面板
# 只有 Cd；报告里的 Loss Coefficient 是后处理反算量（2Δp/(ρv²)）
# ---------------------------------------------------------------------------

_K_FM = 0.2965          # FM 12-09 报告 Loss Coefficient Result


def test_k_hand_formula_and_roundtrip(water):
    """K 驱动不可压特性：ΔP = K·ρv²/2（v 按总面积），与 Cd 无关。"""
    o = Orifice("F-1", "a", "b", diameter=0.007, Cd=0.9, K=_K_FM)
    for q in (1e-4, 1e-3, 5e-3):
        dp = o.pressure_drop(q, water)
        v = q / o.area
        assert dp == pytest.approx(_K_FM * 0.5 * water.density * v * v,
                                   rel=1e-12)
        assert o.flow_at(dp, water) == pytest.approx(q, rel=1e-9)
    assert o.pressure_drop(-q, water) == o.pressure_drop(q, water)  # 对称


def test_k_independent_of_model_and_cd():
    """K 给定后 Cd/model 不参与水力：任意 Cd、任意口径解完全相同。"""
    base = None
    for cd, model in ((0.9, "flowmaster"), (0.3, "flowmaster"),
                      (0.9, "textbook")):
        net = Network()
        net.add_node("N1", total_pressure=1093000.0, total_temperature=573.15)
        net.add_node("N2", pressure=1093000.0 - 128.4)
        net.add_component(Orifice("C3", "N1", "N2", diameter=0.007, Cd=cd,
                                  model=model, K=_K_FM))
        m = SteadySolver(net, Fluid("Air", 293.15)).solve()[
            "components"]["C3"]["mass_flow"]
        if base is None:
            base = m
        assert m == pytest.approx(base, rel=1e-12)


def test_fm_1209_report_replication():
    """FM 12-09 报告数字的自洽性校验（不是物理验证）。

    报告：10.93 bar、300 ℃（ρ0=6.6435）、ΔP0=128.4 Pa、v=11.4202 m/s、
    ṁ=0.0029 kg/s。注意 K=0.2965 与 Δp=128.4 本就是由该流量反算的，
    填回 K 再解出 2.92 g/s 属循环自洽，不能证明与 FM 物理一致。
    """
    net = Network()
    net.add_node("N1", total_pressure=1093000.0, total_temperature=573.15)
    net.add_node("N2", pressure=1093000.0 - 128.4)
    net.add_component(Orifice("C3", "N1", "N2", diameter=0.007, Cd=0.9,
                              K=_K_FM))
    res = SteadySolver(net, Fluid("Air", 293.15)).solve()
    assert res["converged"]
    info = res["components"]["C3"]
    rho0 = 1093000.0 / (287.058 * 573.15)
    v_hand = math.sqrt(2.0 * 128.4 / (rho0 * _K_FM))
    m_hand = rho0 * math.pi * 0.007 ** 2 / 4 * v_hand
    assert info["mass_flow"] == pytest.approx(m_hand, rel=2e-3)
    assert abs(info["mass_flow"]) == pytest.approx(0.0029, rel=1e-2)  # FM 报告
    assert info["velocity"] == pytest.approx(v_hand, rel=2e-3)
    assert info["velocity"] == pytest.approx(11.4202, rel=1e-2)       # FM 报告


def test_k_validation_and_cd1_guard():
    """K 非法值拒绝；Cd≥1 的 flowmaster 口径（动压自反馈退化）明确报错。"""
    with pytest.raises(ValueError):
        Orifice("F-x", "a", "b", diameter=0.007, Cd=0.9, K=0.0)
    with pytest.raises(ValueError):
        Orifice("F-x", "a", "b", diameter=0.007, Cd=0.9, K=-0.5)
    net = Network()
    net.add_node("N1", total_pressure=_P0U, total_temperature=_T0)
    net.add_node("N3", pressure=_P0D)
    net.add_component(Orifice("C3", "N1", "N3", diameter=_D_HOLE, Cd=1.0,
                              model="flowmaster"))
    with pytest.raises(ValueError):
        SteadySolver(net, Fluid("Air", 293.15)).solve()


def test_k_serialization_roundtrip(tmp_path):
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b")
    net.add_component(Orifice("F-K", "a", "b", diameter=0.007, Cd=0.9,
                              K=_K_FM))
    net.add_component(Orifice("F-CD", "a", "b", diameter=0.005, Cd=0.75))
    path = str(tmp_path / "proj.json")
    save_project(net, Fluid("Water", 293.15), path)
    net2, _ = load_project(path)
    assert net2.components["F-K"].K == pytest.approx(_K_FM)
    assert net2.components["F-CD"].K is None  # 旧式 Cd 驱动工程不受影响
