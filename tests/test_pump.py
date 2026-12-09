"""泵元件测试：特性曲线、相似定律、解析逆与工作点求解。"""

import math

import pytest
from scipy.optimize import brentq

from flowturbine.core.components import Pipe, Pump
from flowturbine.core.components.pump import G
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", 293.15)


def make_pump(**kw) -> Pump:
    defaults = {"shutoff_head": 20.0, "rated_flow": 40.0 / 3600.0, "rated_head": 15.0}
    defaults.update(kw)
    return Pump("PUMP", "s", "d", **defaults)


class TestCurve:
    def test_rated_and_shutoff_points(self, water: Fluid) -> None:
        pump = make_pump()
        assert math.isclose(pump.head(0.0), 20.0, rel_tol=1e-12)           # 关死点
        assert math.isclose(pump.head(pump.rated_flow), 15.0, rel_tol=1e-12)  # 额定点

    def test_head_decreasing(self) -> None:
        pump = make_pump()
        assert (pump.head(0.0) > pump.head(pump.rated_flow)
                > pump.head(2.0 * pump.rated_flow) >= 0.0)

    def test_invalid_params_raise(self) -> None:
        with pytest.raises(ValueError):
            make_pump(rated_head=25.0)     # 额定扬程高于关死扬程
        with pytest.raises(ValueError):
            make_pump(rated_flow=0.0)
        with pytest.raises(ValueError):
            make_pump(efficiency=1.5)


class TestAffinity:
    def test_speed_scaling(self, water: Fluid) -> None:
        full = make_pump()
        half = make_pump(speed=0.5)
        assert math.isclose(half.head(0.0), 0.25 * 20.0, rel_tol=1e-12)   # H0 ∝ N²
        assert math.isclose(half.head(0.5 * full.rated_flow),
                            0.25 * 15.0, rel_tol=1e-12)                   # 相似工况点
        assert math.isclose(half.runout_flow(),
                            0.5 * full.runout_flow(), rel_tol=1e-12)      # Q ∝ N


class TestInverse:
    def test_round_trip(self, water: Fluid) -> None:
        """pressure_drop 与 flow_at 互为逆运算。"""
        pump = make_pump()
        for q in (0.005, 0.010, pump.rated_flow):
            dp = pump.pressure_drop(q, water)
            assert dp < 0                                          # 泵提供压升
            assert math.isclose(pump.flow_at(dp, water), q, rel_tol=1e-6)

    def test_zero_head_flow_is_runout(self, water: Fluid) -> None:
        """dp=0（零压升）对应走水极限流量。"""
        pump = make_pump()
        assert math.isclose(pump.flow_at(0.0, water), pump.runout_flow(),
                            rel_tol=1e-9)

    def test_beyond_shutoff_zero(self, water: Fluid) -> None:
        """所需扬程超过关死扬程：泵压不动，流量为 0。"""
        pump = make_pump()
        dp = -water.density * G * 21.0   # 需要 21 m > H0=20 m
        assert pump.flow_at(dp, water) == 0.0


class TestOperatingPoint:
    def _circuit(self, p_s: float, p_r: float) -> tuple[Network, Pump, Pipe]:
        net = Network()
        net.add_node("s", pressure=p_s)
        net.add_node("r", pressure=p_r)
        pump = make_pump()
        pipe = Pipe("P1", "d", "r", length=150.0, diameter=0.065)
        net.add_component(pump)
        net.add_component(pipe)
        return net, pump, pipe

    def _reference_flow(self, pump: Pump, pipe: Pipe,
                        water: Fluid, dp_boundary: float) -> float:
        """独立求工作点：泵压升 = 边界静压差（回水侧更高）+ 管道摩擦压降。"""

        def resid(q: float) -> float:
            rise = -pump.pressure_drop(q, water)
            return rise - dp_boundary - pipe.pressure_drop(q, water)

        return brentq(resid, 1e-6, 0.05, xtol=1e-13, rtol=1e-13)

    def test_asymmetric_boundaries(self, water: Fluid) -> None:
        net, pump, pipe = self._circuit(1.0e5, 1.1e5)
        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q = res["components"]["PUMP"]["flow_rate"]
        q_ref = self._reference_flow(pump, pipe, water, 1.0e4)
        assert math.isclose(q, q_ref, rel_tol=1e-4)
        assert q > 0
        # 链路能量平衡：dp(PUMP) + dp(P1) = p_s − p_r
        dp_sum = (res["components"]["PUMP"]["pressure_drop"]
                  + res["components"]["P1"]["pressure_drop"])
        assert math.isclose(dp_sum, -1.0e4, rel_tol=1e-6)

    def test_equal_boundaries(self, water: Fluid) -> None:
        """两侧同压：工作点完全由泵曲线与管路阻力曲线的交点决定。"""
        net, pump, pipe = self._circuit(1.0e5, 1.0e5)
        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q = res["components"]["PUMP"]["flow_rate"]
        q_ref = self._reference_flow(pump, pipe, water, 0.0)
        assert math.isclose(q, q_ref, rel_tol=1e-4)
        assert q > 0

    def test_speed_reduces_operating_flow(self, water: Fluid) -> None:
        """降速运行（N=0.8）工作点流量应下降。"""
        net = Network()
        net.add_node("s", pressure=1.0e5)
        net.add_node("r", pressure=1.0e5)
        net.add_component(make_pump())
        net.add_component(Pipe("P1", "d", "r", length=150.0, diameter=0.065))
        q_full = SteadySolver(net, water).solve()["components"]["PUMP"]["flow_rate"]

        net2 = Network()
        net2.add_node("s", pressure=1.0e5)
        net2.add_node("r", pressure=1.0e5)
        net2.add_component(make_pump(speed=0.8))
        net2.add_component(Pipe("P2", "d", "r", length=150.0, diameter=0.065))
        q_slow = SteadySolver(net2, water).solve()["components"]["PUMP"]["flow_rate"]

        assert 0 < q_slow < q_full
