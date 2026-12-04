"""试点验证测试：CoolProp 物性、fluids 压降、串联求解器。"""

import math

import pytest

from flowturbine.core.components import Pipe, Valve
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver

from examples.series_demo import build_demo_network


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", temperature=293.15)


class TestFluid:
    def test_water_properties(self, water: Fluid) -> None:
        # 20 °C 水的物性参考值
        assert abs(water.density - 998.2) < 2.0
        assert abs(water.viscosity - 1.0e-3) < 1.0e-4

    def test_temperature_dependent(self) -> None:
        cold, hot = Fluid("Water", 293.15), Fluid("Water", 353.15)
        assert cold.density > hot.density          # 温度升高密度下降
        assert cold.viscosity > hot.viscosity      # 温度升高粘度下降


class TestPipe:
    def test_zero_flow(self, water: Fluid) -> None:
        pipe = Pipe("P", "a", "b", length=10.0, diameter=0.05)
        assert pipe.pressure_drop(0.0, water) == 0.0

    def test_monotonic_and_physical(self, water: Fluid) -> None:
        pipe = Pipe("P", "a", "b", length=100.0, diameter=0.05)
        dp1 = pipe.pressure_drop(0.005, water)   # 18 m^3/h
        dp2 = pipe.pressure_drop(0.010, water)   # 36 m^3/h
        assert 0 < dp1 < dp2                     # 随流量单调递增
        # 2x 流量压降增幅介于 2~4 倍（层流区 2 倍、充分湍流 4 倍）
        assert 2.0 < dp2 / dp1 < 4.0


class TestValve:
    def test_kv_definition(self, water: Fluid) -> None:
        # 全开、水、Q = Kv 时压降应为 1 bar
        valve = Valve("V", "a", "b", kv=25.0, opening=1.0)
        q = 25.0 / 3600.0
        dp = valve.pressure_drop(q, water)
        assert abs(dp - 1.0e5) < 1.0e5 * 0.02   # 密度修正约 ±0.2%

    def test_opening_reduces_flow_capacity(self, water: Fluid) -> None:
        full = Valve("V", "a", "b", kv=25.0, opening=1.0)
        part = Valve("V", "a", "b", kv=25.0, opening=0.5)
        assert part.pressure_drop(0.01, water) > full.pressure_drop(0.01, water)


class TestSeriesSolver:
    def test_demo_case_energy_balance(self) -> None:
        water = Fluid("Water", 293.15)
        net = build_demo_network()
        result = SteadySolver(net, water).solve_series("supply", "return")

        assert result["flow_rate"] > 0
        dp_sum = sum(v["pressure_drop"] for v in result["components"].values())
        assert math.isclose(dp_sum, result["pressure_drop_total"], rel_tol=1e-6)
        # 手估流量量级：约 15 m^3/h
        assert 10.0 < result["flow_rate"] * 3600 < 20.0

    def test_requires_pressure_boundary(self, water: Fluid) -> None:
        net = Network()
        net.add_node("a")
        net.add_node("b", pressure=1.0e5)
        net.add_component(Pipe("P", "a", "b", length=1.0, diameter=0.01))
        with pytest.raises(ValueError):
            SteadySolver(net, water).solve_series("a", "b")

    def test_no_path_raises(self, water: Fluid) -> None:
        net = Network()
        net.add_node("a", pressure=2.0e5)
        net.add_node("b", pressure=1.0e5)
        net.add_node("c", pressure=0.5e5)
        net.add_component(Pipe("P", "b", "c", length=1.0, diameter=0.01))
        with pytest.raises(ValueError):
            SteadySolver(net, water).solve_series("a", "b")
