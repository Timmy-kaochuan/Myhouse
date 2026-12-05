"""GUI 冒烟测试：offscreen 平台下实例化主窗口并走通建模→仿真流程。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from flowturbine.core.components import Pipe, Valve


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp):
    from flowturbine.gui.main_window import MainWindow

    return MainWindow()


def test_main_window_instantiates(window):
    assert "FlowTurbine" in window.windowTitle()
    assert window._tree.topLevelItemCount() == 2  # 节点/元件 两个分组
    window.close()  # 未修改状态，closeEvent 不应弹窗


def test_add_node_and_component(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    window._doc.mark_dirty()
    window._action_add_node()
    assert "N-001" in net.nodes
    # 无选中时回退到第一个节点作为上游
    window._action_add_component("Pipe")
    assert net.components["P-001"].upstream == "A"
    assert "pressure" not in net.nodes["N-001"]  # 新下游节点自动注册（无边界属性）
    # 选中节点后，新增元件以其为上游
    window._tree.setCurrentItem(window._tree.topLevelItem(0).child(0))
    window._action_add_component("Pipe")
    assert net.components["P-002"].upstream == "A"


def test_property_panel_node_edit(window):
    net = window._doc.network
    net.add_node("A", pressure=200000)
    window._property.show_node("A")
    window._property._edit_node_id.setText("B")
    window._property._edit_pressure.setText("250000")
    window._property._apply_node()
    assert "A" not in net.nodes
    assert net.nodes["B"]["pressure"] == pytest.approx(250000)


def test_property_panel_component_edit(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=50.0, diameter=0.05,
                           roughness=4.6e-5))
    window._property.show_component("P1")
    editor = window._property._param_editors["length"][0]
    editor.setValue(123.0)
    window._property._apply_component()
    assert net.components["P1"].length == pytest.approx(123.0)


def test_optional_param_keeps_auto(window):
    """可选参数（如 Elbow.fd）编辑器留空时保持“自动”语义。"""
    net = window._doc.network
    net.add_node("A", pressure=500000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=10.0, diameter=0.05))
    window._action_add_component("Elbow")
    auto_fd = net.components["E-001"].fd  # 构造期自动计算并存储
    assert auto_fd > 0
    window._property.show_component("E-001")
    fd_edit = window._property._param_editors["fd"][0]
    assert fd_edit.text().strip() == ""  # 不回填计算值，保持自动
    window._property._apply_component()
    assert net.components["E-001"].fd == pytest.approx(auto_fd)


def test_property_panel_string_param(window):
    """字符串参数（如 RibbedChannel.correlation）用文本框，选中不崩溃。"""
    from flowturbine.core.components import RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(RibbedChannel("RC1", "A", "B", length=0.2,
                                    hydraulic_diameter=0.012,
                                    flow_area=1.5e-4))
    window._property.show_component("RC1")  # 修复前：float() 转换崩溃
    widget, getter = window._property._param_editors["correlation"]
    assert widget.text() == "han_1988_orthogonal"
    assert getter() == "han_1988_orthogonal"


def test_run_simulation_populates_tables(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", inflow=-0.001)
    net.add_component(Pipe("P1", "A", "B", length=50, diameter=0.05,
                           roughness=4.6e-5))
    net.add_component(Valve("V1", "A", "B", kv=10.0))
    window._action_run(quiet=True)
    results = window._results
    assert results._node_table.rowCount() == len(net.nodes)
    assert results._comp_table.rowCount() == len(net.components)
    assert "收敛" in results._status.text()


def test_open_and_save_project(window, tmp_path):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=50, diameter=0.05))
    window._doc.mark_dirty()

    path = str(tmp_path / "proj.json")
    window._doc.save_project(path)
    assert window._doc.dirty is False

    window._doc.network = type(window._doc.network)()  # 清空模拟丢失
    window._doc.open_project(path)
    assert "P1" in window._doc.network.components
    assert "A" in window._doc.network.nodes


def _build_net(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=10, diameter=0.05))
    window._doc.mark_dirty()
    return net


def test_topology_canvas_builds_items(window):
    net = _build_net(window)
    canvas = window._canvas
    assert set(canvas._node_items) == set(net.nodes)
    assert set(canvas._comp_items) == {"P1"}
    assert "x" in net.nodes["A"] and "y" in net.nodes["B"]  # 自动布局


def test_canvas_selection_syncs_tree_and_property(window):
    _build_net(window)
    window._canvas._node_items["A"].setSelected(True)
    assert window._tree.currentItem().data(
        0, Qt.ItemDataRole.UserRole) == ("node", "A")
    assert window._property._node_id == "A"


def test_canvas_node_move_persists(window):
    _build_net(window)
    item = window._canvas._node_items["B"]
    item.setPos(500.0, -300.0)
    window._canvas.commit_node_position(item)
    net = window._doc.network
    assert net.nodes["B"]["x"] == pytest.approx(500.0)
    assert net.nodes["B"]["y"] == pytest.approx(-300.0)
    assert window._doc.dirty


def test_property_edit_preserves_layout(window):
    net = window._doc.network
    net.add_node("A", pressure=100000)
    net.nodes["A"]["x"], net.nodes["A"]["y"] = 123.0, 456.0
    window._property.show_node("A")
    window._property._edit_pressure.setText("150000")
    window._property._apply_node()
    assert net.nodes["A"]["x"] == pytest.approx(123.0)
    assert net.nodes["A"]["pressure"] == pytest.approx(150000)


def test_auto_layout_clears_coords(window):
    net = window._doc.network
    net.add_node("A")
    net.nodes["A"]["x"] = 999.0
    window._doc.mark_dirty()
    window._canvas.auto_layout()
    assert net.nodes["A"]["x"] != 999.0
