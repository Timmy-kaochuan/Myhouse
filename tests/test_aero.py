"""气动量后处理与总压/总温边界测试。"""

import math

import pytest

from flowturbine.core.aero import (
    compute_aero,
    mach_number,
    total_pressure,
    total_temperature,
)
from flowturbine.core.components import Pipe
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


@pytest.fixture(scope="module")
def air() -> Fluid:
    return Fluid("Air", 293.15)


def _series_net(inlet_bc: dict) -> tuple[Network, Fluid]:
    """入口(边界) -> 两段管道 -> 出口(静压 3e5) 的串联网络。"""
    net = Network()
    net.add_node("in", **inlet_bc)
    net.add_node("mid")
    net.add_node("out", pressure=3.0e5)
    net.add_component(Pipe("P1", "in", "mid", length=10.0, diameter=0.05,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "mid", "out", length=10.0, diameter=0.05,
                           roughness=4.6e-5))
    return net, Fluid("Air", 473.15)


class TestFluidGasProperties:
    def test_air_gamma_and_gas_constant(self, air: Fluid) -> None:
        assert air.gas_constant == pytest.approx(287.05, rel=1e-3)
        assert air.gamma == pytest.approx(1.4, rel=1e-2)
        assert air.sound_speed == pytest.approx(343.0, rel=5e-2)

    def test_liquid_gamma_formal_value(self) -> None:
        """液体 gamma 仅形式值（cp/(cp-R)，无物理意义），保证可计算。"""
        water = Fluid("Water", 293.15)
        assert 1.0 < water.gamma < 1.3
        assert water.sound_speed > 0  # 液体声速不参与 Ma 判读


class TestAeroFormulas:
    def test_static_mach_zero_totals_equal(self) -> None:
        """零流速：总温=静温、总压=静压。"""
        assert total_temperature(500.0, 0.0, 1000.0) == pytest.approx(500.0)
        assert total_pressure(3e5, 500.0, 0.0, 1.4, 287.0) == pytest.approx(3e5)

    def test_mach_and_totals_consistent(self) -> None:
        """Ma、T0、P0 三者与教科书算例一致。"""
        t, p, v, gamma, r = 473.15, 3.0e5, 100.0, 1.4, 287.05
        ma = mach_number(v, t, gamma, r)
        assert ma == pytest.approx(v / math.sqrt(gamma * r * t))
        t0 = total_temperature(t, v, 1004.7)  # cp ≈ 1004.7 J/(kg·K) @473K
        assert t0 == pytest.approx(t + v * v / (2 * 1004.7), rel=1e-12)
        p0 = total_pressure(p, t, v, gamma, r)
        ratio = (1 + (gamma - 1) / 2 * ma ** 2) ** (gamma / (gamma - 1))
        assert p0 == pytest.approx(p * ratio, rel=1e-12)


class TestComputeAero:
    def test_adiabatic_total_temperature_conserved(self, air: Fluid) -> None:
        """绝热无功流动：元件进出口总温守恒。"""
        net, fluid = _series_net({"pressure": 5.0e5})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid)
        c1 = aero["components"]["P1"]
        c2 = aero["components"]["P2"]
        assert c1["T0_in"] == pytest.approx(c1["T0_out"], rel=1e-9)
        assert c2["T0_in"] == pytest.approx(c2["T0_out"], rel=1e-9)
        assert c1["T0_out"] == pytest.approx(c2["T0_in"], rel=1e-9)
        assert c1["dp0"] > 0  # 总压沿程下降
        assert res["components"]["P1"]["velocity"] == \
            pytest.approx(c1["v"], rel=1e-12)

    def test_component_mach(self, air: Fluid) -> None:
        net, fluid = _series_net({"pressure": 5.0e5})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid)
        c = aero["components"]["P1"]
        t_mid = 0.5 * (c["T_in"] + c["T_out"])
        assert c["Ma"] == pytest.approx(
            mach_number(c["v"], t_mid, fluid.gamma, fluid.gas_constant),
            rel=1e-9)


class TestTotalPressureBoundary:
    def test_total_bc_matches_equivalent_static_bc(self) -> None:
        """总压边界解与等效静压边界解流量一致（外层松弛收敛）。"""
        net_p0, fluid = _series_net({"total_pressure": 5.0e5})
        res_p0 = SteadySolver(net_p0, fluid).solve()
        assert res_p0["converged"]
        assert res_p0["outer_passes"] >= 2  # 动压头至少修正一轮
        # 由总压边界解反推等效静压边界
        aero = compute_aero(net_p0, res_p0, fluid)
        v_in = aero["components"]["P1"]["v"]
        p_eq = 5.0e5 - 0.5 * fluid.density * v_in ** 2
        net_s, _ = _series_net({"pressure": p_eq})
        res_s = SteadySolver(net_s, fluid).solve()
        q_p0 = res_p0["components"]["P1"]["flow_rate"]
        q_s = res_s["components"]["P1"]["flow_rate"]
        assert q_p0 == pytest.approx(q_s, rel=2e-3)
        # 总压边界节点的静压解 = P0 - 动压头
        assert res_p0["node_pressures"]["in"] == pytest.approx(p_eq, rel=1e-2)

    def test_total_bc_node_shows_given_p0(self) -> None:
        net, fluid = _series_net({"total_pressure": 5.0e5,
                                  "total_temperature": 800.0})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid,
                            node_temperatures={"in": 800.0})
        assert aero["nodes"]["in"]["P0"] == pytest.approx(5.0e5)
        assert aero["nodes"]["in"]["T0"] == pytest.approx(800.0)
        assert aero["nodes"]["in"]["is_total_bc"]

    def test_static_bc_takes_precedence(self) -> None:
        """同时给静压与总压时静压优先（求解用静压）。"""
        net, fluid = _series_net({"pressure": 5.0e5, "total_pressure": 9.0e5})
        res = SteadySolver(net, fluid).solve()
        assert res["converged"]
        assert res["node_pressures"]["in"] == pytest.approx(5.0e5)
