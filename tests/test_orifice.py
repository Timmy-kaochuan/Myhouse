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
