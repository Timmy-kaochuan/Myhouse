"""旋转效应测试：离心增压 + 科氏力摩擦乘子。

约定：Network.rpm 给出转速；元件动态属性 r_in/r_out 为端点到旋转
轴的距离，离心增压 ½ρω²(r_out²−r_in²) 外流为正驱动（静压沿半径
增大：dp/dr = ρω²r）；coriolis_k 为摩擦乘子系数 M = 1+k·ωD_h/w。
"""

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


@pytest.fixture(scope="module")
def air() -> Fluid:
    return Fluid("Air", 473.15)


def _orifice_net(fluid, r_in: float, r_out: float, p_up: float, p_dn: float):
    net = Network()
    net.rpm = 1000.0
    net.add_node("in", pressure=p_up)
    net.add_node("out", pressure=p_dn)
    net.add_component(Orifice("J1", "in", "out", diameter=0.02, Cd=0.62))
    net.components["J1"].r_in = r_in
    net.components["J1"].r_out = r_out
    return net


class TestCentrifugal:
    def test_outward_flow_with_equal_statics(self, water: Fluid) -> None:
        """两端静压相等：外流纯靠离心增压驱动，流量与手算一致。"""
        net = _orifice_net(water, r_in=0.2, r_out=0.4, p_up=3.0e5, p_dn=3.0e5)
        res = SteadySolver(net, water).solve()
        assert res["converged"]
        omega = 1000.0 * 2 * math.pi / 60.0
        dp_rot = 0.5 * water.density * omega ** 2 * (0.4 ** 2 - 0.2 ** 2)
        q_exp = 0.62 * math.pi * 0.02 ** 2 / 4 * math.sqrt(2 * dp_rot
                                                           / water.density)
        q = res["components"]["J1"]["flow_rate"]
        assert q == pytest.approx(q_exp, rel=1e-4)
        assert q > 0  # 外向流
        assert res["components"]["J1"]["dp_rotation"] == \
            pytest.approx(dp_rot, rel=1e-9)

    def test_inward_flow_adverse_reverses(self, water: Fluid) -> None:
        """内流为逆压项：静压相等时流动反向（向外），幅值同上。"""
        net = _orifice_net(water, r_in=0.4, r_out=0.2, p_up=3.0e5, p_dn=3.0e5)
        res = SteadySolver(net, water).solve()
        q = res["components"]["J1"]["flow_rate"]
        assert q < 0  # 离心势把流体推向外侧
        omega = 1000.0 * 2 * math.pi / 60.0
        dp_rot = 0.5 * water.density * omega ** 2 * (0.2 ** 2 - 0.4 ** 2)
        q_exp = -0.62 * math.pi * 0.02 ** 2 / 4 * math.sqrt(
            2 * abs(dp_rot) / water.density)
        assert q == pytest.approx(q_exp, rel=1e-4)

    def test_gas_outward_boost(self, air: Fluid) -> None:
        """气体外流：同样静压边界，转速越高流量越大。"""
        def run(rpm: float) -> float:
            net = Network()
            net.rpm = rpm
            net.add_node("in", pressure=6.0e5)
            net.add_node("out", pressure=5.9e5)
            net.add_component(Pipe("P1", "in", "out", length=1.0,
                                   diameter=0.05, roughness=4.6e-5))
            net.components["P1"].r_in = 0.3
            net.components["P1"].r_out = 0.5
            return SteadySolver(net, air).solve()["components"]["P1"]["mass_flow"]

        m0 = run(0.0)
        m1 = run(8000.0)
        assert m1 > m0 * 1.05  # 离心增压显著提高外流量


class TestCoriolis:
    def test_multiplier_reduces_flow_and_self_consistent(self,
                                                         water: Fluid) -> None:
        """转速下摩擦增大流量下降，且乘子与结果自洽（M=1+ωD/w）。"""
        def run(rpm: float) -> tuple[float, float]:
            net = Network()
            net.rpm = rpm
            net.add_node("a", pressure=5.0e5)
            net.add_node("b", pressure=4.0e5)
            net.add_component(Pipe("P1", "a", "b", length=5.0, diameter=0.04,
                                   roughness=4.6e-5))
            net.components["P1"].coriolis_k = 1.0
            res = SteadySolver(net, water).solve()
            info = res["components"]["P1"]
            return info["flow_rate"], res["node_pressures"]["a"] \
                - res["node_pressures"]["b"]

        q0, dp0 = run(0.0)
        q1, dp1 = run(6000.0)
        assert dp0 == pytest.approx(dp1)
        assert q1 < q0  # 科氏摩擦增大
        omega = 6000.0 * 2 * math.pi / 60.0
        pipe = Pipe("x", "a", "b", length=5.0, diameter=0.04, roughness=4.6e-5)
        m = 1.0 + omega * 0.04 / (q1 / (math.pi * 0.04 ** 2 / 4))
        assert q1 == pytest.approx(pipe.flow_at(dp1 / m, water), rel=1e-6)


class TestConservationAndIO:
    def test_branched_mass_conservation_with_rotation(self, air: Fluid) -> None:
        """不对称半径分叉网络：质量守恒仍精确成立。"""
        net = Network()
        net.rpm = 9000.0
        net.add_node("in", pressure=7.0e5)
        net.add_node("mid")
        net.add_node("out1", pressure=6.5e5)
        net.add_node("out2", pressure=6.3e5)
        net.add_component(Pipe("P1", "in", "mid", length=2.0, diameter=0.05,
                               roughness=4.6e-5))
        net.add_component(Pipe("P2", "mid", "out1", length=4.0, diameter=0.03,
                               roughness=4.6e-5))
        net.add_component(Pipe("P3", "mid", "out2", length=4.0, diameter=0.03,
                               roughness=4.6e-5))
        net.components["P1"].r_in = 0.2
        net.components["P1"].r_out = 0.4
        net.components["P2"].r_in = 0.4
        net.components["P2"].r_out = 0.55
        net.components["P3"].r_in = 0.4
        net.components["P3"].r_out = 0.3  # 内流支路
        res = SteadySolver(net, air).solve()
        assert res["converged"]
        m_in = res["components"]["P1"]["mass_flow"]
        m_out = (res["components"]["P2"]["mass_flow"]
                 + res["components"]["P3"]["mass_flow"])
        assert m_in == pytest.approx(m_out, abs=1e-9)

    def test_series_matches_nodal_with_rotation(self, water: Fluid) -> None:
        net = Network()
        net.rpm = 1500.0
        net.add_node("a", pressure=5.0e5)
        net.add_node("b")
        net.add_node("c", pressure=3.0e5)
        net.add_component(Pipe("P1", "a", "b", length=3.0, diameter=0.05,
                               roughness=4.6e-5))
        net.add_component(Pipe("P2", "b", "c", length=3.0, diameter=0.05,
                               roughness=4.6e-5))
        for c in net.components.values():
            c.r_in, c.r_out = 0.2, 0.35
        s = SteadySolver(net, water)
        q_s = s.solve_series("a", "c")["components"]["P1"]["flow_rate"]
        q_n = SteadySolver(net, water).solve()["components"]["P1"]["flow_rate"]
        assert q_s == pytest.approx(q_n, rel=2e-3)

    def test_project_io_round_trip(self, water: Fluid, tmp_path) -> None:
        net = _orifice_net(water, r_in=0.2, r_out=0.4, p_up=3.0e5, p_dn=3.0e5)
        net.components["J1"].coriolis_k = 0.5
        path = str(tmp_path / "rot.json")
        save_project(net, water, path)
        net2, _ = load_project(path)
        assert net2.rpm == pytest.approx(1000.0)
        j1 = net2.components["J1"]
        assert j1.r_in == pytest.approx(0.2)
        assert j1.r_out == pytest.approx(0.4)
        assert j1.coriolis_k == pytest.approx(0.5)
