"""源元件（流量源/压力源）测试：FM Sources 口径的水力、传热、序列化与 lint。

流量源（FM Source: Flow）：强加流量，节点压力由网络反算，注入流
自带温度（气体总温口径）。
压力源（FM Source: Pressure）：给定压力+温度，流量由节点连续性反算；
总压口径并入总压边界映射（滞止容器语义），静压口径直达端口静压。
"""

import math
import os

import pytest

from flowturbine.core.components import (
    FlowSource,
    InternalDuct,
    Pipe,
    PressureSource,
)
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.solver import ThermalSolver
from flowturbine.core.topology_lint import lint_network
from flowturbine.io.project_io import save_project, load_project


def _water():
    return Fluid("Water", 300.0, 2e5)


def _air():
    return Fluid("Air", 500.0, 5e5)


# ------------------------------------------------------------ 水力：流量源

def test_flow_source_liquid_extract():
    """液体流量源抽出：管道流量守恒 q1 − q2 + s = 0，节点压力反算。"""
    net = Network()
    net.add_node("tank", pressure=4e5)
    net.add_component(Pipe("P1", "tank", "mid", length=5.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "mid", "out", length=5.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "mid", volume_flow=2e-4,
                                 direction="extract"))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    q1 = r["components"]["P1"]["flow_rate"]
    q2 = r["components"]["P2"]["flow_rate"]
    fs = r["components"]["FS1"]["flow_rate"]
    assert math.isclose(q1 - q2 + fs, 0.0, abs_tol=1e-12)
    assert fs == -2e-4 and q1 > 0


def test_flow_source_liquid_inject_drives_network():
    """液体流量源注入驱动串段管网：流量一致、沿程压力递减。"""
    net = Network()
    net.add_component(Pipe("P1", "a", "b", length=10.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "b", "c", length=10.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "a", volume_flow=5e-4,
                                 direction="inject"))
    net.add_component(PressureSource("PS1", "c", pressure=3e5,
                                     pressure_type="static",
                                     total_temperature=300.0))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    # 串段流量一致（残差绝对容差 1e-9 对小流量为 ~2e-6 相对）
    for cid in ("P1", "P2"):
        assert math.isclose(r["components"][cid]["flow_rate"], 5e-4,
                            rel_tol=1e-5)
    # 沿程压力递减，源注入节点压力最高
    pa, pb, pc = (r["node_pressures"][n] for n in ("a", "b", "c"))
    assert pa > pb > pc > 0
    # 压力源抽吸量 = 注入量
    assert math.isclose(r["components"]["PS1"]["flow_rate"], -5e-4,
                        rel_tol=1e-5)


def test_flow_source_gas_with_duct():
    """气体流量源注入 + 内部导管 + 压力源：质量流量闭环。"""
    net = Network()
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.05,
                                 direction="inject", total_temperature=700.0))
    net.add_component(InternalDuct("D1", "n0", "n1", length=0.4,
                                   flow_area=2e-4, hydraulic_diameter=0.016,
                                   n_internal=10))
    net.add_component(PressureSource("PS1", "n1", pressure=4.2e5,
                                     pressure_type="total",
                                     total_temperature=600.0))
    r = SteadySolver(net, _air()).solve()
    assert r["converged"]
    assert math.isclose(r["components"]["FS0"]["mass_flow"], 0.05, rel_tol=1e-6)
    assert math.isclose(r["components"]["D1"]["mass_flow"], 0.05, rel_tol=1e-6)
    # 压力源在出口吸收流量（供给量为负）
    assert math.isclose(r["components"]["PS1"]["mass_flow"], -0.05,
                        rel_tol=1e-5)
    # 进口节点压力高于压力源（摩擦+动压头）
    assert r["node_pressures"]["n0"] > 4.2e5


# ------------------------------------------------------------ 水力：压力源

def test_pressure_source_pair_drives_pipe():
    """两个压力源夹一段管道：流量与 flow_at(dp) 闭式解一致。"""
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=8.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    water = _water()
    r = SteadySolver(net, water).solve()
    assert r["converged"]
    q = r["components"]["P1"]["flow_rate"]
    q_ref = net.components["P1"].flow_at(1e5, water)
    assert math.isclose(q, q_ref, rel_tol=1e-9)
    # 压力源供给量 = 管道流量（连续性反算）
    assert math.isclose(r["components"]["PS1"]["flow_rate"], q, rel_tol=1e-9)
    assert math.isclose(r["components"]["PS2"]["flow_rate"], -q, rel_tol=1e-9)


def test_pressure_source_static_direct_port():
    """静压口径压力源：节点静压 = 设定值，直达元件端口。"""
    net = Network()
    net.add_component(PressureSource("PS1", "a", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=4e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["a"], 4e5, rel_tol=1e-12)
    assert math.isclose(r["components"]["P1"]["flow_rate"], 0.0, abs_tol=1e-12)


def test_pressure_source_total_overrides_node_props():
    """同节点同时给节点总压边界与压力源：源值优先。"""
    net = Network()
    net.add_node("a", total_pressure=3e5, total_temperature=500.0)
    net.add_node("b", pressure=2.8e5)
    net.add_component(PressureSource("PS1", "a", pressure=5e5,
                                     pressure_type="total",
                                     total_temperature=500.0))
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["a"], 5e5, rel_tol=1e-12)
    kinds = [i["kind"] for i in lint_network(net)]
    assert "bc_conflict" in kinds


def test_pressure_source_reference_diameter_velocity_head():
    """静压源 + Reference Diameter：节点压力 = 给定静压 + 源臂速度头。

    FM 手册 p.2588-2589 口径（docs/fm_manual_notes.md §2）：给定静压
    定义在源内参考截面，流体加速进入源口，节点侧静压高出一个速度头
    p_node − p_s = s²/(2ρA_ref²)。数值验证（FM 实测反推 D_ref≈25mm，
    偏移 +50 Pa）与级联解析（D_ref→0 时流量退化为纯速度头节流）。
    """
    from flowturbine.core.components import InternalDuct

    net = Network()
    net.add_node("n1", total_pressure=1093000.0, total_temperature=287.99)
    net.add_node("n2")
    net.add_component(InternalDuct("D1", "n1", "n2", length=0.159,
        flow_area=1.76e-4, hydraulic_diameter=0.02, heat_bc="wall_inner",
        t_wall_inner=1073.15, friction_option="loss_k",
        loss_coefficient=0.4336))
    net.add_component(PressureSource("PS1", "n1", pressure=1093000.0,
                                     pressure_type="total",
                                     total_temperature=287.99))
    net.add_component(PressureSource("PS2", "n2", pressure=1092800.0,
                                     pressure_type="static",
                                     reference_diameter=0.025))
    base = Fluid("Air", 293.15, 1093000.0)
    r = SteadySolver(net, base).solve()
    assert r["converged"]
    m = r["components"]["D1"]["mass_flow"]
    # FM 同事算例：ṁ=16.6 g/s（同参数），口径带宽内
    assert abs(m * 1000 - 16.6) / 16.6 < 0.05
    # 速度头为正偏移：节点压力高于源给定静压
    assert r["node_pressures"]["n2"] > 1092800.0
    # 速度头方程自洽：p_n − p_s = s²/(2ρA_ref²)
    s2 = r["components"]["PS2"]["mass_flow"]
    rho = Fluid("Air", 287.99, 1092800.0).density
    a_ref = math.pi * 0.025 ** 2 / 4
    dp_head = s2 * s2 / (2.0 * rho * a_ref ** 2)
    assert math.isclose(r["node_pressures"]["n2"] - 1092800.0,
                        dp_head, rel_tol=1e-6)


def test_pressure_source_reference_diameter_none_unchanged():
    """不设 Reference Diameter：行为与旧版完全一致（钉死节点静压）。"""
    net = Network()
    net.add_node("a", total_pressure=4e5, total_temperature=500.0)
    net.add_node("b")
    net.add_component(Pipe("P1", "a", "b", length=2.0, diameter=0.05,
                           roughness=4.6e-5))
    net.add_component(PressureSource("PS2", "b", pressure=3.8e5,
                                     pressure_type="static"))
    r = SteadySolver(net, _water()).solve()
    assert r["converged"]
    assert math.isclose(r["node_pressures"]["b"], 3.8e5, rel_tol=1e-12)


def test_t0_ref_dedup_node_and_source_same_value():
    """节点与源元件同填同一 total_temperature：去重后取该值（回归）。

    旧实现按条目数判断——节点值与源值并存（面板显式填写的正常状态）
    时 len(t0s)==2，参考总温错误退回工质温度 293.15 K，气体孔口流量
    偏大 ~40%（sqrt(573.15/293.15)）。
    """
    from flowturbine.core.components import Orifice

    def build(with_source_temp: bool) -> Network:
        net = Network()
        net.add_node("a", total_pressure=1093000.0,
                     total_temperature=573.15)
        net.add_node("b")
        net.add_component(Orifice("F1", "a", "b", diameter=0.007, Cd=0.8))
        src_kw = {"pressure": 1093000.0, "pressure_type": "total"}
        if with_source_temp:
            src_kw["total_temperature"] = 573.15
        net.add_component(PressureSource("PS1", "a", **src_kw))
        net.add_component(PressureSource("PS2", "b", pressure=1092800.0,
                                         pressure_type="static"))
        return net

    m_ref = SteadySolver(build(False), Fluid("Air", 293.15)).solve()[
        "components"]["F1"]["mass_flow"]
    m = SteadySolver(build(True), Fluid("Air", 293.15)).solve()[
        "components"]["F1"]["mass_flow"]
    assert math.isclose(m, m_ref, rel_tol=1e-9)


def test_t0_ref_source_overrides_stale_node_value():
    """源元件 total_temperature 与节点值不同：源值覆盖节点旧值（回归）。

    用户在源元件面板填新温度而节点残留旧值时，水力参考总温应以
    源元件值为准（FM 语义：进气温度由 Source: Pressure 的 Constant
    Temperature 给定），节点值无需手动清除。旧实现两者并存即退回
    工质温度 293.15 K，比节点旧值错得更远。
    """
    from flowturbine.core.components import Orifice

    def build(node_temp, source_temp):
        net = Network()
        net.add_node("a", total_pressure=1093000.0,
                     total_temperature=node_temp)
        net.add_node("b")
        net.add_component(Orifice("F1", "a", "b", diameter=0.007, Cd=0.8))
        net.add_component(PressureSource("PS1", "a", pressure=1093000.0,
                                         pressure_type="total",
                                         total_temperature=source_temp))
        net.add_component(PressureSource("PS2", "b", pressure=1092800.0,
                                         pressure_type="static"))
        return net

    s = SteadySolver(build(680.3, 287.99), Fluid("Air", 293.15))
    s._setup_compressible()
    assert s._t0_ref == 287.99        # 源值覆盖节点旧值 680.3
    s2 = SteadySolver(build(680.3, None), Fluid("Air", 293.15))
    s2._setup_compressible()
    assert s2._t0_ref == 680.3        # 源未填时用节点值


# ------------------------------------------------------------ 传热

def test_flow_source_injection_temperature_seeds_node():
    """流量源注入总温播种节点：纯注入节点温度 = 注入总温。"""
    net = Network()
    net.add_node("sink", pressure=4e5)
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.02,
                                 direction="inject", total_temperature=700.0))
    net.add_component(Pipe("P1", "n0", "sink", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    tr = ThermalSolver(net, "Air", inlet_temperature=500.0).solve()
    assert tr.node_temperatures["n0"] == pytest.approx(700.0, rel=1e-9)
    # 管道出口直通注入温度
    assert tr.components["P1"]["t_out"] == pytest.approx(700.0, rel=1e-9)


def test_flow_source_injection_mixes_at_junction():
    """流量源注入与到达流按热容加权混合。"""
    net = Network()
    net.add_node("src", pressure=4.5e5, total_temperature=500.0)
    net.add_node("sink", pressure=4.0e5)
    net.add_component(Pipe("P1", "src", "mid", length=2.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(Pipe("P2", "mid", "sink", length=2.0, diameter=0.03,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS0", "mid", mass_flow=0.01,
                                 direction="inject", total_temperature=700.0))
    solver = ThermalSolver(net, "Air", inlet_temperature=500.0)
    tr = solver.solve()
    hyd = tr.hydraulic
    m_pipe = hyd["components"]["P1"]["mass_flow"]
    m_fs = hyd["components"]["FS0"]["mass_flow"]
    p_ref = solver.reference_pressure
    cp500 = Fluid("Air", 500.0, p_ref).cp
    cp700 = Fluid("Air", 700.0, p_ref).cp
    t_mix = ((m_pipe * cp500 * 500.0 + m_fs * cp700 * 700.0)
             / (m_pipe * cp500 + m_fs * cp700))
    # 管道侧 cp 在元件平均压力下评估，与参考压力公式存在微小偏差
    assert tr.node_temperatures["mid"] == pytest.approx(t_mix, rel=1e-4)


def test_pressure_source_temperature_is_boundary_source():
    """压力源温度作为温度源播种下游（气体总温口径）。"""
    net = Network()
    net.add_node("sink", pressure=4e5)
    net.add_component(PressureSource("PS0", "n0", pressure=5e5,
                                     pressure_type="total",
                                     total_temperature=650.0))
    net.add_component(Pipe("P1", "n0", "sink", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    tr = ThermalSolver(net, "Air", inlet_temperature=500.0).solve()
    assert tr.node_temperatures["n0"] == pytest.approx(650.0, rel=1e-9)


# ------------------------------------------------------------ lint

def test_lint_sources_count_as_boundary_and_injection():
    """源元件满足边界/注入要求，不误报 no_boundary。"""
    net = Network()
    net.add_component(Pipe("P1", "a", "b", length=1.0, diameter=0.02,
                           roughness=4.6e-5))
    net.add_component(FlowSource("FS1", "a", volume_flow=1e-4,
                                 direction="inject"))
    net.add_component(PressureSource("PS1", "b", pressure=3e5,
                                     pressure_type="static",
                                     total_temperature=500.0))
    kinds = [i["kind"] for i in lint_network(net)]
    assert "no_boundary" not in kinds
    assert "dead_end" not in kinds


# ------------------------------------------------------------ 序列化 / 构造校验

def test_sources_serialize_roundtrip(tmp_path):
    """源元件参数与单端口连接性保存/加载往返一致。"""
    net = Network()
    net.add_component(FlowSource("FS0", "n0", mass_flow=0.05,
                                 direction="extract", total_temperature=700.0))
    net.add_component(PressureSource("PS0", "n1", pressure=4.2e5,
                                     pressure_type="static",
                                     temperature=300.0,
                                     reference_diameter=0.025))
    net.add_component(Pipe("P1", "n0", "n1", length=1.0, diameter=0.03,
                           roughness=4.6e-5))
    path = str(tmp_path / "sources.ftproj.json")
    save_project(net, _air(), path)
    net1, _ = load_project(path)
    fs = net1.components["FS0"]
    assert fs.upstream == "n0" and fs.downstream is None
    assert fs.mass_flow == 0.05 and fs.direction == "extract"
    assert fs.total_temperature == 700.0
    ps = net1.components["PS0"]
    assert ps.pressure == 4.2e5 and ps.pressure_type == "static"
    assert ps.temperature == 300.0 and ps.total_temperature is None
    assert ps.reference_diameter == 0.025
    # 求解行为往返一致
    air = _air()
    r0 = SteadySolver(net, air).solve()
    r1 = SteadySolver(net1, air).solve()
    assert math.isclose(r0["components"]["P1"]["mass_flow"],
                        r1["components"]["P1"]["mass_flow"], rel_tol=1e-9)


def test_source_rejects_downstream_and_negative_flow():
    """单端口元件拒绝下游节点；流量幅值非负；参考直径须为正。"""
    with pytest.raises(ValueError):
        FlowSource("FS", "a", "b")
    with pytest.raises(ValueError):
        PressureSource("PS", "a", "b")
    with pytest.raises(ValueError):
        FlowSource("FS", "a", mass_flow=-1.0)
    with pytest.raises(ValueError):
        FlowSource("FS", "a", direction="wrong")
    with pytest.raises(ValueError):
        PressureSource("PS", "a", reference_diameter=0.0)


def test_source_default_params_constructible():
    """GUI 新建默认参数可直接构造（总温/温度缺省 None）。"""
    fs = FlowSource("FS", "a", mass_flow=0.0, volume_flow=0.0,
                    direction="inject", total_temperature=None,
                    temperature=None)
    assert fs.signed_injection(True) == 0.0
    assert fs.source_temperature(True) is None


# ------------------------------------------------------------ GUI

def test_gui_source_panel_and_canvas():
    """属性面板渲染源元件（下拉框/℃ 转换），画布建源符号。"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from flowturbine.gui.document import ProjectDocument
    from flowturbine.gui.widgets.property_panel import PropertyPanel
    from flowturbine.gui.widgets.topology_canvas import TopologyCanvas

    doc = ProjectDocument()
    net = doc.network
    net.add_node("a")
    net.add_component(FlowSource("FS1", "a", mass_flow=0.05,
                                 total_temperature=700.0))
    panel = PropertyPanel(doc)
    panel.show_component("FS1")
    editors = panel._param_editors
    assert set(editors) == {"mass_flow", "volume_flow", "direction",
                            "total_temperature", "temperature"}
    assert editors["direction"][0].currentText() == "inject"
    w, _getter = editors["total_temperature"]
    w.setText("426.85")  # ℃ -> K
    panel._apply_component("FS1")
    assert net.components["FS1"].total_temperature == pytest.approx(700.0)

    canvas = TopologyCanvas(doc)
    assert "FS1" in canvas._comp_items
    canvas._comp_items["FS1"].set_result(0.05, 0.0)


def test_gui_source_panel_apply_without_downstream():
    """单端口源元件面板编辑：下游留空也必须能提交（回归）。

    旧面板校验强制"上下游节点不能为空"，源元件下游留空被拒——
    显示"无效"且参数修改静默失效；且空字符串传给构造器会被
    "不接受下游节点"校验拒绝。
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from flowturbine.gui.document import ProjectDocument
    from flowturbine.gui.widgets.property_panel import PropertyPanel

    doc = ProjectDocument()
    net = doc.network
    net.add_node("a")
    net.add_component(PressureSource("PS1", "a", pressure=1.0e6))
    panel = PropertyPanel(doc)
    panel.show_component("PS1")
    assert panel._edit_down is None          # 单端口：无下游编辑框
    spin, _getter = panel._param_editors["pressure"]
    spin.setValue(1.5e6)
    assert panel._apply_component() is True
    assert net.components["PS1"].pressure == pytest.approx(1.5e6)
