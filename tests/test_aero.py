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


class TestAdiabaticReference:
    def test_t0_conserved_with_uniform_thermal_field(self, air: Fluid) -> None:
        """回归：热求解给出均匀绝热温度场时总温必须守恒。

        此前把工质温度当端口静温再加动温，绝热网络凭空产生 ~1.3 K
        的总温梯度（入口端口 52 m/s 场景）。
        """
        net, fluid = _series_net({"pressure": 5.0e5})
        res = SteadySolver(net, fluid).solve()
        field = {n: fluid.temperature for n in net.nodes}
        aero = compute_aero(net, res, fluid, node_temperatures=field)
        t0_all = [c["T0_in"] for c in aero["components"].values()]
        t0_all += [c["T0_out"] for c in aero["components"].values()]
        t0_all += [nd["T0"] for nd in aero["nodes"].values()]
        assert all(t == pytest.approx(fluid.temperature, rel=1e-9)
                   for t in t0_all)
        # 高速端口静温 = T0 − 动温（滞止解释），腔室静温保持温度场值
        c1 = aero["components"]["P1"]
        assert c1["T_in"] == pytest.approx(
            fluid.temperature - c1["v"] ** 2 / (2 * fluid.cp), rel=1e-9)
        assert aero["nodes"]["mid"]["T_s"] == pytest.approx(fluid.temperature)
        # 总压降 = 静压降 × 等熵因子（两端同径同速，动压头相消）
        ma1 = mach_number(c1["v"], c1["T_in"], fluid.gamma, fluid.gas_constant)
        factor = (1 + (fluid.gamma - 1) / 2 * ma1 ** 2) \
            ** (fluid.gamma / (fluid.gamma - 1))
        assert c1["dp0"] == pytest.approx(
            res["components"]["P1"]["pressure_drop"] * factor, rel=1e-9)

    def test_single_total_temperature_bc_is_reference(self, air: Fluid) -> None:
        """单一总温边界：绝热参考总温取边界值。"""
        net, fluid = _series_net({"pressure": 5.0e5,
                                  "total_temperature": 800.0})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid,
                            node_temperatures={n: 293.15 for n in net.nodes})
        for c in aero["components"].values():
            assert c["T0_in"] == pytest.approx(800.0, rel=1e-9)
            assert c["T0_out"] == pytest.approx(800.0, rel=1e-9)

    def test_heated_channel_keeps_local_total_temperature(self) -> None:
        """有壁温（非绝热）：端点总温仍由当地静温+动温构成。"""
        from flowturbine.core.components import RibbedChannel

        net = Network()
        net.add_node("a", pressure=3.0e5)
        net.add_node("b", pressure=2.9e5)
        net.add_component(RibbedChannel("RC", "a", "b", length=0.2,
                                        hydraulic_diameter=0.02,
                                        flow_area=1.0e-3,
                                        wall_temperature=800.0))
        fluid = Fluid("Air", 293.15)
        res = SteadySolver(net, fluid).solve()
        assert res["converged"]
        field = {"a": 293.15, "b": 400.0}  # 换热后温升场景
        aero = compute_aero(net, res, fluid, node_temperatures=field)
        c = aero["components"]["RC"]
        assert c["T0_in"] == pytest.approx(
            293.15 + c["v"] ** 2 / (2 * fluid.cp), rel=1e-9)
        assert c["T0_out"] == pytest.approx(
            400.0 + c["v"] ** 2 / (2 * fluid.cp), rel=1e-9)


    def test_element_temperatures_override_nodes(self, air: Fluid) -> None:
        """元件级温度（沿流向）优先于节点值：倒灌/汇流时显示真实
        元件进出口温度而非混合温度。"""
        net, fluid = _series_net({"pressure": 5.0e5})
        net.components["P2"].wall_temperature = 450.0  # 非绝热网络
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(
            net, res, fluid,
            node_temperatures={"in": 300.0, "mid": 350.0, "out": 400.0},
            element_temperatures={"P1": (300.0, 350.0),
                                  "P2": (350.0, 400.0)})
        c1 = aero["components"]["P1"]
        assert c1["T_in"] == pytest.approx(300.0)
        assert c1["T_out"] == pytest.approx(350.0)
        c2 = aero["components"]["P2"]
        assert c2["T_in"] == pytest.approx(350.0)
        assert c2["T_out"] == pytest.approx(400.0)
        # 非绝热气体端点总温仍 = 静温 + 动温
        assert c2["T0_out"] == pytest.approx(
            400.0 + c2["v"] ** 2 / (2 * fluid.cp), rel=1e-9)
        # 节点表不受元件级温度影响
        assert aero["nodes"]["out"]["T_s"] == pytest.approx(400.0)


class TestTotalPressureBoundary:
    def test_total_bc_matches_equivalent_static_bc(self) -> None:
        """总压边界解与其管口等效静压边界解流量一致（tap 下放元件）。

        容器内流速趋零：总压边界经 _tap_solve 在元件方程内部换算管口
        静压（P0 − ½ρv²，随本元件流量自洽）；孔板 FM 口径的 arm1 动压
        自反馈同样在元件内自洽。历史上 solve() 里的节点级外层松弛与
        孔板内动压反馈双重计入，会诱发倒灌发散伪不动点，已删除
        （outer_passes 恒 1，总压边界节点静压 = P0 原值，与 FM 报告
        "节点静压 = 设定值原值"一致）。
        """
        net_p0, fluid = _series_net({"total_pressure": 5.0e5})
        res_p0 = SteadySolver(net_p0, fluid).solve()
        assert res_p0["converged"]
        assert res_p0["outer_passes"] == 1  # 无外层松弛：容器口径一步直达
        # 由总压解反推等效静压边界（动压密度与 _tap_solve 的
        # _local_density 同口径：滞止压力 + 绝热温降当地态，
        # T0_ref = fluid.temperature，本网络无 total_temperature 边界）
        aero = compute_aero(net_p0, res_p0, fluid)
        v_in = aero["components"]["P1"]["v"]
        t_loc = fluid.temperature - v_in ** 2 / (2.0 * fluid.cp)
        rho_bc = 5.0e5 / (fluid.gas_constant * t_loc)
        p_eq = 5.0e5 - 0.5 * rho_bc * v_in ** 2
        net_s, _ = _series_net({"pressure": p_eq})
        res_s = SteadySolver(net_s, fluid).solve()
        q_p0 = res_p0["components"]["P1"]["flow_rate"]
        q_s = res_s["components"]["P1"]["flow_rate"]
        # 宽一致即可：两条路径共享同一联合定点，但静压路径的密度定点
        # 只有 5 轮，M≈0.3 区截断误差 ~1-2%；tap 路径（brentq）收敛
        # 到真值，精度锚点在 test_orifice 的管道联合定点复算中
        assert q_p0 == pytest.approx(q_s, rel=5e-2)
        # 总压边界节点的静压 = P0 原值（容器口径，无动压扣减）
        assert res_p0["node_pressures"]["in"] == pytest.approx(5.0e5)

    def test_total_bc_node_shows_given_p0(self) -> None:
        net, fluid = _series_net({"total_pressure": 5.0e5,
                                  "total_temperature": 800.0})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid,
                            node_temperatures={"in": 800.0})
        assert aero["nodes"]["in"]["P0"] == pytest.approx(5.0e5)
        assert aero["nodes"]["in"]["T0"] == pytest.approx(800.0)
        assert aero["nodes"]["in"]["is_total_bc"]

    def test_total_bc_element_inlet_p0_equals_boundary(self) -> None:
        """总压边界：元件端口总压 = 边界给定值，入口动压不重复计入。

        总压边界即滞止容器（容器内流速趋零，静压 = 总压），元件端口
        总压应恒等于边界值、端口静压 = P0 − 动压头。历史行为把节点
        容器静压再叠加动压，P0_in = P0 + 动压 > 边界值（入口动压
        重复计入）。静压边界端口不受影响（节点静压 + 动压 = 端口总压）。
        """
        net, fluid = _series_net({"total_pressure": 5.0e5})
        res = SteadySolver(net, fluid).solve()
        aero = compute_aero(net, res, fluid)
        p1 = aero["components"]["P1"]
        assert p1["P0_in"] == pytest.approx(5.0e5)  # 恰为边界值
        # dp0 = 端口总压差（元件内总压损失），不再含重复动压
        assert p1["dp0"] == pytest.approx(
            p1["P0_in"] - p1["P0_out"])
        assert p1["dp0"] > 0
        # 静压边界下游端口：仍为节点静压 + 动压（管口恢复约定）
        assert aero["components"]["P2"]["P0_in"] > \
            res["node_pressures"]["mid"]

    def test_static_bc_takes_precedence(self) -> None:
        """同时给静压与总压时静压优先（求解用静压）。"""
        net, fluid = _series_net({"pressure": 5.0e5, "total_pressure": 9.0e5})
        res = SteadySolver(net, fluid).solve()
        assert res["converged"]
        assert res["node_pressures"]["in"] == pytest.approx(5.0e5)
