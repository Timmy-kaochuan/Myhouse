"""通用节点法求解器测试：并联、环网、外部注入与鲁棒性。"""

import math

import pytest

from flowturbine.core.components import Entrance, Exit, Pipe, RibbedChannel, Valve
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", 293.15)


def _add_pipe(net: Network, cid: str, u: str, d: str,
              length: float, diameter: float = 0.05) -> None:
    net.add_component(Pipe(cid, u, d, length=length, diameter=diameter))


def _mass_balance(net: Network, result: dict, node: str) -> float:
    """节点净流量（流入-流出-注入），收敛时应为 0。

    气体结果残差以质量流量 [kg/s] 计，且元件 flow_rate 为当地体积
    流量（密度沿程变化），体积直接相加不严格守恒——故统一用
    mass_flow 相加；液体 mass_flow = ρ_ref·Q，等价于体积守恒。
    """
    balance = net.nodes[node].get("inflow", 0.0)
    if result.get("compressible"):
        balance = balance * _ref_density_hint(result)
    for comp in net.components.values():
        m = result["components"][comp.component_id]["mass_flow"]
        if comp.downstream == node:
            balance += m
        if comp.upstream == node:
            balance -= m
    return balance


def _ref_density_hint(result: dict) -> float:
    """气体网络外部注入（体积）换算参考密度——仅测试辅助。

    密度不在结果里显式给出，这里用 1 kg/m³ 的占位比值：注入为零的
    测试中该项不起作用。
    """
    return 1.0


class TestParallel:
    def test_two_equal_branches(self, water: Fluid) -> None:
        """两条完全相同的并联支路：流量均分、压降相等、质量守恒。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_node("a")
        net.add_node("b")
        _add_pipe(net, "P1", "s", "a", 20.0)
        _add_pipe(net, "P2", "a", "b", 50.0)
        _add_pipe(net, "P3", "a", "b", 50.0)
        _add_pipe(net, "P4", "b", "r", 20.0)

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q1 = res["components"]["P1"]["flow_rate"]
        q2 = res["components"]["P2"]["flow_rate"]
        q3 = res["components"]["P3"]["flow_rate"]
        q4 = res["components"]["P4"]["flow_rate"]

        assert math.isclose(q2, q3, rel_tol=1e-6)          # 对称均分
        assert math.isclose(q1, q2 + q3, rel_tol=1e-8)     # 节点 a 质量守恒
        assert math.isclose(q1, q4, rel_tol=1e-8)          # 干管流量一致
        dp2 = res["components"]["P2"]["pressure_drop"]
        dp3 = res["components"]["P3"]["pressure_drop"]
        assert math.isclose(dp2, dp3, rel_tol=1e-8)        # 并联压降相等
        assert abs(_mass_balance(net, res, "a")) < 1e-9
        assert abs(_mass_balance(net, res, "b")) < 1e-9

    def test_longer_branch_takes_less_flow(self, water: Fluid) -> None:
        """同径并联，L=100 vs L=50：流量比 ≈ sqrt(2)=1.414（湍流区）。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_node("a")
        net.add_node("b")
        _add_pipe(net, "P1", "s", "a", 10.0)
        _add_pipe(net, "P-short", "a", "b", 50.0)
        _add_pipe(net, "P-long", "a", "b", 100.0)
        _add_pipe(net, "P4", "b", "r", 10.0)

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q_short = res["components"]["P-short"]["flow_rate"]
        q_long = res["components"]["P-long"]["flow_rate"]
        assert 1.30 < q_short / q_long < 1.50

        dp_short = res["components"]["P-short"]["pressure_drop"]
        dp_long = res["components"]["P-long"]["pressure_drop"]
        assert math.isclose(dp_short, dp_long, rel_tol=1e-8)


class TestLoop:
    def test_ring_energy_balance(self, water: Fluid) -> None:
        """环网：A→B 两条路径（直管 vs 管道+阀门）压降必须相等。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_node("a")
        net.add_node("b")
        net.add_node("c")
        _add_pipe(net, "P1", "s", "a", 30.0, diameter=0.08)
        _add_pipe(net, "P2", "a", "b", 60.0)                 # 路径 1：直管
        _add_pipe(net, "P3", "a", "c", 100.0)                # 路径 2：管道+阀门
        net.add_component(Valve("V1", "c", "b", kv=32.0, opening=0.7))
        _add_pipe(net, "P4", "b", "r", 30.0, diameter=0.08)

        res = SteadySolver(net, water).solve()
        assert res["converged"]

        dp2 = res["components"]["P2"]["pressure_drop"]
        dp3 = res["components"]["P3"]["pressure_drop"]
        dpv = res["components"]["V1"]["pressure_drop"]
        assert math.isclose(dp2, dp3 + dpv, rel_tol=1e-6)   # 环能量平衡

        q1 = res["components"]["P1"]["flow_rate"]
        q2 = res["components"]["P2"]["flow_rate"]
        q3 = res["components"]["P3"]["flow_rate"]
        q4 = res["components"]["P4"]["flow_rate"]
        assert math.isclose(q1, q2 + q3, rel_tol=1e-8)
        assert math.isclose(q1, q4, rel_tol=1e-8)
        assert q2 > 0 and q3 > 0                            # 两路径均正向流动
        for node in ("a", "b", "c"):
            assert abs(_mass_balance(net, res, node)) < 1e-9


class TestExternalFlow:
    def test_single_boundary_with_demands(self, water: Fluid) -> None:
        """一个压力边界 + 节点需求：流量由需求决定，沿途压力递减。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("d1", inflow=-0.002)   # 需求 2 L/s
        net.add_node("d2", inflow=-0.003)   # 需求 3 L/s
        _add_pipe(net, "P1", "s", "d1", 30.0)
        _add_pipe(net, "P2", "d1", "d2", 50.0)

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        # P1 输送全部需求（0.002+0.003），P2 只输送 d2 的需求
        assert math.isclose(res["components"]["P1"]["flow_rate"], 0.005,
                            rel_tol=1e-6)
        assert math.isclose(res["components"]["P2"]["flow_rate"], 0.003,
                            rel_tol=1e-6)
        p = res["node_pressures"]
        assert p["d2"] < p["d1"] < p["s"]


class TestRobustness:
    def test_direct_two_boundaries(self, water: Fluid) -> None:
        """无未知节点：两边界直连，元件流量由压差直接确定。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        _add_pipe(net, "P1", "s", "r", 100.0)

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        assert res["iterations"] == 0
        dp = res["components"]["P1"]["pressure_drop"]
        assert math.isclose(dp, 2.0e5, rel_tol=1e-12)
        assert res["components"]["P1"]["flow_rate"] > 0

    def test_no_boundary_raises(self, water: Fluid) -> None:
        net = Network()
        net.add_node("a")
        net.add_node("b")
        _add_pipe(net, "P1", "a", "b", 10.0)
        with pytest.raises(ValueError):
            SteadySolver(net, water).solve()

    def test_isolated_unknown_node_raises(self, water: Fluid) -> None:
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_node("isolated")
        _add_pipe(net, "P1", "s", "r", 10.0)
        with pytest.raises(ValueError):
            SteadySolver(net, water).solve()

    def test_series_case_matches_series_solver(self, water: Fluid) -> None:
        """节点法结果与串联专用求解器互相印证。"""
        from examples.series_demo import build_demo_network

        net = build_demo_network()
        q_series = SteadySolver(net, water).solve_series("supply", "return")["flow_rate"]
        res = SteadySolver(net, water).solve()
        assert res["converged"]
        q_nodal = res["components"]["P-001"]["flow_rate"]
        assert math.isclose(q_series, q_nodal, rel_tol=1e-4)

    def test_near_zero_resistance_element_in_series(self, water: Fluid) -> None:
        """串联近零阻尼元件：雅可比差分步长须随压差缩放，否则迭代停滞。"""
        net = Network()
        net.add_node("s", pressure=1.1e5)
        net.add_node("r", pressure=1.099e5)
        net.add_node("a")
        net.add_node("b")
        net.add_component(Entrance("EN", "s", "a", diameter=0.05))
        net.add_component(RibbedChannel("RC", "a", "b", length=1.0,
                                        hydraulic_diameter=1.0, flow_area=1.0))
        net.add_component(Exit("EX", "b", "r", diameter=0.05))

        res = SteadySolver(net, water).solve()
        assert res["converged"]
        flows = [res["components"][cid]["flow_rate"] for cid in ("EN", "RC", "EX")]
        assert min(flows) > 0
        assert max(flows) - min(flows) < 1e-6 * max(flows)  # 串联流量一致

    def test_branch_with_near_zero_damping_channel(self) -> None:
        """分支管网 + 近零阻尼通道：信任域限步须压住对称过冲振荡。

        入口供气至节点 a：一路经近零阻尼通道直通 109000 Pa 低压汇，
        另一路经近零阻尼通道+出口排向 109900 Pa。低压汇把 a 拉到自身
        压力附近，109900 支路处于倒流区；解存在但普通牛顿全步长会在
        ±Q 间对称过冲、缓慢衰减地振荡而不收敛（真实用户算例复现）。
        """
        air = Fluid("Air", 293.15)
        net = Network()
        net.add_node("s1", pressure=1.100e5)  # 入口源
        net.add_node("s2", pressure=1.099e5)  # 出口 1（将被倒灌）
        net.add_node("s3", pressure=1.090e5)  # 出口 2（低压汇）
        net.add_node("a")
        net.add_node("b")
        net.add_component(Entrance("EN", "s1", "a", diameter=0.05,
                                   rounded=False))
        net.add_component(RibbedChannel("RC1", "a", "b", length=1.0,
                                        hydraulic_diameter=1.0, flow_area=1.0))
        net.add_component(Exit("EX", "b", "s2", diameter=0.05))
        net.add_component(RibbedChannel("RC2", "a", "s3", length=1.0,
                                        hydraulic_diameter=1.0, flow_area=1.0))

        res = SteadySolver(net, air).solve()
        assert res["converged"]
        for node in ("a", "b"):
            assert abs(_mass_balance(net, res, node)) < 1e-6
        q_en = res["components"]["EN"]["flow_rate"]
        q_ex = res["components"]["EX"]["flow_rate"]
        q_rc2 = res["components"]["RC2"]["flow_rate"]
        assert q_en > 0      # 入口正向供气
        assert q_ex < 0      # 低压汇把 109900 支路拉成倒灌
        assert q_rc2 > q_en  # 低压汇同时吸走入口与倒灌两股来流

    def test_warm_start_reduces_iterations(self, water: Fluid) -> None:
        """热启动：同一网络再次求解应从上次收敛解出发、迭代数下降。"""
        net = Network()
        net.add_node("s", pressure=5.0e5)
        net.add_node("r", pressure=3.0e5)
        net.add_node("a")
        net.add_node("b")
        _add_pipe(net, "P1", "s", "a", 20.0)
        _add_pipe(net, "P2", "a", "b", 50.0)
        _add_pipe(net, "P3", "a", "b", 50.0)
        _add_pipe(net, "P4", "b", "r", 20.0)

        first = SteadySolver(net, water).solve()
        assert first["converged"]
        assert getattr(net, "_warm_start", None)          # 收敛解已缓存

        second = SteadySolver(net, water).solve()
        assert second["converged"]
        assert second["iterations"] < first["iterations"]
        for cid in ("P1", "P2", "P3", "P4"):
            assert first["components"][cid]["flow_rate"] == pytest.approx(
                second["components"][cid]["flow_rate"], rel=1e-12)
