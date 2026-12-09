"""管件库测试：K 值合理性、压降公式、通用反演与求解器联动。"""

import math

import pytest

from flowturbine.core.components import Elbow, Entrance, Exit, Fitting, Reducer, Tee
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", 293.15)


class TestKValues:
    def test_elbow_angle_effect(self) -> None:
        """90° 弯头 K 应大于 45°；虾米弯 K 应大于圆弯。"""
        e90 = Elbow("E90", "a", "b", diameter=0.05, angle=90.0)
        e45 = Elbow("E45", "a", "b", diameter=0.05, angle=45.0)
        m90 = Elbow("M90", "a", "b", diameter=0.05, angle=90.0, miter=True)
        assert 0.3 < e90.K < 2.0
        assert e45.K < e90.K < m90.K

    def test_tee_branch_more_loss(self) -> None:
        """三通支管损失（L/D=60）大于直通（L/D=20）。"""
        through = Tee("T1", "a", "b", diameter=0.05)
        branch = Tee("T2", "a", "b", diameter=0.05, branch=True)
        assert branch.K > through.K > 0
        assert math.isclose(through.K / branch.K, 1.0 / 3.0, rel_tol=1e-6)

    def test_conical_much_less_than_sharp(self) -> None:
        """30° 锥形渐缩的 K 远小于骤缩。"""
        sharp = Reducer("R1", "a", "b", d_upstream=0.08, d_downstream=0.05)
        conical = Reducer("R2", "a", "b", d_upstream=0.08, d_downstream=0.05,
                          angle=30.0)
        assert conical.K < sharp.K
        assert 0.3 < sharp.K < 1.0

    def test_entrance_and_exit(self) -> None:
        sharp = Entrance("IN1", "a", "b", diameter=0.05)
        rounded = Entrance("IN2", "a", "b", diameter=0.05, rounded=True)
        out = Exit("OUT", "a", "b", diameter=0.05)
        assert 0.4 < sharp.K < 0.7        # 锐边入口 ≈ 0.5~0.6
        assert rounded.K < sharp.K        # 圆角入口损失更小
        assert math.isclose(out.K, 1.0)   # 出口动能全部耗散


class TestFittingBase:
    def test_pressure_drop_formula(self, water: Fluid) -> None:
        """dp = K·ρ·v²/2 与手算一致。"""
        fit = Fitting("F", "a", "b", K=2.0, d_ref=0.05)
        q = 0.01  # m^3/s
        v = q / (math.pi * 0.05 ** 2 / 4)
        expected = 2.0 * water.density * v ** 2 / 2
        assert math.isclose(fit.pressure_drop(q, water), expected, rel_tol=1e-12)

    def test_zero_flow_and_monotonic(self, water: Fluid) -> None:
        fit = Fitting("F", "a", "b", K=1.5, d_ref=0.05)
        assert fit.pressure_drop(0.0, water) == 0.0
        assert fit.pressure_drop(0.005, water) < fit.pressure_drop(0.010, water)

    def test_flow_at_round_trip(self, water: Fluid) -> None:
        """通用数值反演对定 K 管件成立。"""
        fit = Fitting("F", "a", "b", K=1.5, d_ref=0.05)
        for q in (0.002, 0.005, 0.010):
            dp = fit.pressure_drop(q, water)
            assert math.isclose(fit.flow_at(dp, water), q, rel_tol=1e-8)

    def test_negative_K_raises(self) -> None:
        with pytest.raises(ValueError):
            Fitting("F", "a", "b", K=-1.0, d_ref=0.05)


class TestSolverIntegration:
    def test_series_line_with_fittings(self, water: Fluid) -> None:
        """串联管路（含入口/弯头/变径/出口）：压降手算交叉验证 + 能量平衡。"""
        net = Network()
        net.add_node("tank_in", pressure=4.0e5)
        net.add_node("tank_out", pressure=1.0e5)
        net.add_component(Entrance("IN", "tank_in", "n1", diameter=0.08))
        net.add_component(Elbow("E1", "n1", "n2", diameter=0.08, angle=90.0))
        net.add_component(Reducer("RED", "n2", "n3", d_upstream=0.08,
                                  d_downstream=0.05, angle=30.0))
        net.add_component(Exit("OUT", "n3", "tank_out", diameter=0.05))

        res = SteadySolver(net, water).solve_series("tank_in", "tank_out")
        q = res["flow_rate"]
        assert q > 0

        # 每个管件压降与 K·ρv²/2 手算一致
        for cid, comp in net.components.items():
            dp = res["components"][cid]["pressure_drop"]
            v = q / comp.area
            assert math.isclose(dp, comp.K * water.density * v ** 2 / 2,
                                rel_tol=1e-9)
        # 能量平衡
        dp_sum = sum(v["pressure_drop"] for v in res["components"].values())
        assert math.isclose(dp_sum, 3.0e5, rel_tol=1e-6)

    def test_nodal_solver_with_fittings(self, water: Fluid) -> None:
        """节点法同样支持管件（并联支路各带一个弯头/三通）。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_component(Elbow("E-top", "s", "mid", diameter=0.05))
        net.add_component(Tee("T", "mid", "r", diameter=0.05, branch=True))
        net.add_component(Tee("T2", "s", "r2", diameter=0.05))  # 直通支路
        net.add_component(Elbow("E2", "r2", "r", diameter=0.05, angle=45.0))

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q_tee = res["components"]["T"]["flow_rate"]
        q_tee2 = res["components"]["T2"]["flow_rate"]
        # 两路径压降相等（并联特性）
        dp_path1 = (res["components"]["E-top"]["pressure_drop"]
                    + res["components"]["T"]["pressure_drop"])
        dp_path2 = (res["components"]["T2"]["pressure_drop"]
                    + res["components"]["E2"]["pressure_drop"])
        assert math.isclose(dp_path1, dp_path2, rel_tol=1e-6)
        assert q_tee > 0 and q_tee2 > 0
