"""准一维可压缩流动测试（气体自动启用）。

覆盖：低马赫一致性（退化为不可压）、质量守恒（kg/s）、孔板壅塞
饱和、亚临界公式对照、管道密度下降方向性、串联/节点法一致性、
液体路径回归。
"""

import math

import pytest

from flowturbine.core.components import Orifice, Pipe
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver, _DensityFluid


@pytest.fixture(scope="module")
def air() -> Fluid:
    return Fluid("Air", 473.15)


def _net(air: Fluid, outlet_p: float, area_orifice: float | None = None):
    """入口(6e5 静压) -> [孔板或管道] -> 出口(给定静压)。"""
    net = Network()
    net.add_node("in", pressure=6.0e5)
    net.add_node("out", pressure=outlet_p)
    if area_orifice is not None:
        d = math.sqrt(4.0 * area_orifice / math.pi)
        net.add_component(Orifice("J1", "in", "out", diameter=d, Cd=0.78))
    else:
        net.add_component(Pipe("P1", "in", "out", length=5.0, diameter=0.05,
                               roughness=4.6e-5))
    return net


class TestLowMach:
    def test_gas_degenerates_to_incompressible(self, air: Fluid) -> None:
        """小压差（Ma<0.05）：可压缩解与当地密度不可压解一致。"""
        net = _net(air, 5.99e5)  # Δp = 1 kPa
        res = SteadySolver(net, air).solve()
        assert res["compressible"]
        pipe = net.components["P1"]
        p_avg = 0.5 * (6.0e5 + 5.99e5)
        rho_loc = p_avg / (air.gas_constant * air.temperature)
        q_ref = pipe.flow_at(1.0e3, _DensityFluid(air, rho_loc))
        assert res["components"]["P1"]["mass_flow"] == \
            pytest.approx(rho_loc * q_ref, rel=1e-3)

    def test_liquid_path_unchanged(self) -> None:
        """水：保持体积流量路径，mass_flow = ρ_ref·Q。"""
        water = Fluid("Water", 293.15)
        net = Network()
        net.add_node("a", pressure=3.0e5)
        net.add_node("b", pressure=2.0e5)
        net.add_component(Pipe("P1", "a", "b", length=5.0, diameter=0.05,
                               roughness=4.6e-5))
        res = SteadySolver(net, water).solve()
        assert not res["compressible"]
        q = res["components"]["P1"]["flow_rate"]
        assert res["components"]["P1"]["mass_flow"] == \
            pytest.approx(water.density * q, rel=1e-12)


class TestMassConservation:
    def test_branched_junction_kg_per_s(self, air: Fluid) -> None:
        """分叉汇流点质量守恒（kg/s）。"""
        net = Network()
        net.add_node("in", pressure=6.0e5)
        net.add_node("mid")
        net.add_node("out1", pressure=5.5e5)
        net.add_node("out2", pressure=5.3e5)
        net.add_component(Pipe("P1", "in", "mid", length=2.0, diameter=0.06,
                               roughness=4.6e-5))
        net.add_component(Pipe("P2", "mid", "out1", length=4.0, diameter=0.04,
                               roughness=4.6e-5))
        net.add_component(Pipe("P3", "mid", "out2", length=6.0, diameter=0.03,
                               roughness=4.6e-5))
        res = SteadySolver(net, air).solve()
        assert res["converged"]
        m_in = res["components"]["P1"]["mass_flow"]
        m_out = (res["components"]["P2"]["mass_flow"]
                 + res["components"]["P3"]["mass_flow"])
        assert m_in == pytest.approx(m_out, abs=1e-9)


class TestChoking:
    def test_orifice_chokes_and_saturates(self, air: Fluid) -> None:
        """孔板压比低于临界：流量饱和，与更深欠压无关。"""
        d = math.sqrt(4.0 * 2.0e-4 / math.pi)
        net1 = Network()
        net1.add_node("in", pressure=6.0e5)
        net1.add_node("out", pressure=2.0e5)  # ratio 0.33 < 0.528
        net1.add_component(Orifice("J1", "in", "out", diameter=d, Cd=0.78))
        net2 = Network()
        net2.add_node("in", pressure=6.0e5)
        net2.add_node("out", pressure=0.5e5)  # 更深欠压
        net2.add_component(Orifice("J1", "in", "out", diameter=d, Cd=0.78))
        r1 = SteadySolver(net1, air).solve()
        r2 = SteadySolver(net2, air).solve()
        assert r1["choked"] == ["J1"] and r2["choked"] == ["J1"]
        m1 = r1["components"]["J1"]["mass_flow"]
        m2 = r2["components"]["J1"]["mass_flow"]
        assert m1 == pytest.approx(m2, rel=1e-2)
        assert m1 > 0

    def test_orifice_subcritical_formula(self, air: Fluid) -> None:
        """亚临界孔板与 Flowmaster 语义公式对照（独立定点迭代实现）。

        FM 口径：mdot = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1))，
        P_t1 = 节点静压 + 孔口动压头 ρ(Q/A)²/2，T_t1 = 总温。
        """
        area = 2.0e-4
        d = math.sqrt(4.0 * area / math.pi)
        net = Network()
        net.add_node("in", pressure=6.0e5)
        net.add_node("out", pressure=4.2e5)  # ratio 0.7 亚临界
        net.add_component(Orifice("J1", "in", "out", diameter=d, Cd=0.78))
        res = SteadySolver(net, air).solve()
        g, r_gas, t0 = air.gamma, air.gas_constant, air.temperature
        cd, p1, p2 = 0.78, 6.0e5, 4.2e5
        rho1 = p1 / (r_gas * t0)
        m = 0.0
        for _ in range(200):
            v = m / (rho1 * area)
            p1_eff = p1 + 0.5 * rho1 * v * v
            ratio = p2 / p1_eff
            x = ratio ** (2.0 / g) - ratio ** ((g + 1.0) / g)
            m_new = cd * area * p1_eff * math.sqrt(
                2.0 * g / (r_gas * t0 * (g - 1.0)) * x)
            if m and abs(m_new - m) <= 1e-12 * m_new:
                m = m_new
                break
            m = 0.5 * m + 0.5 * m_new if m else m_new
            rho1 = p1_eff / (r_gas * t0)
        assert res["components"]["J1"]["mass_flow"] == \
            pytest.approx(m, rel=1e-3)


class TestDensityScaling:
    def test_pipe_mass_flow_below_inlet_density_estimate(self, air: Fluid) -> None:
        """大压差管道：沿程密度下降，质量流量低于按进口密度的高估。"""
        net = _net(air, 3.0e5)
        res = SteadySolver(net, air).solve()
        pipe = net.components["P1"]
        rho_in = 6.0e5 / (air.gas_constant * air.temperature)
        q_in_ref = pipe.flow_at(3.0e5, _DensityFluid(air, rho_in))
        m = res["components"]["P1"]["mass_flow"]
        assert 0.6 * rho_in * q_in_ref < m < rho_in * q_in_ref

    def test_series_matches_nodal(self, air: Fluid) -> None:
        """串联求根与通用节点法流量一致（可压缩）。"""
        net = Network()
        net.add_node("in", pressure=6.0e5)
        net.add_node("mid")
        net.add_node("out", pressure=4.0e5)
        net.add_component(Pipe("P1", "in", "mid", length=3.0, diameter=0.05,
                               roughness=4.6e-5))
        net.add_component(Pipe("P2", "mid", "out", length=3.0, diameter=0.05,
                               roughness=4.6e-5))
        s = SteadySolver(net, air)
        r_series = s.solve_series("in", "out")
        r_nodal = SteadySolver(net, air).solve()
        assert r_series["components"]["P1"]["mass_flow"] == pytest.approx(
            r_nodal["components"]["P1"]["mass_flow"], rel=2e-3)
