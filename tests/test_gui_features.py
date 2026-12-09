"""GUI 新特性测试：拓扑校验、模型树分组与状态标记、CSV 导出、节点锁定/栅格吸附。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDoubleSpinBox

from flowturbine.core.network import Network
from flowturbine.core.topology_lint import lint_network
from flowturbine.gui.widgets.property_panel import default_component_params
from flowturbine.io.project_io import COMPONENT_TYPES

# ------------------------------------------------------------ 拓扑校验

def _net(**nodes) -> Network:
    net = Network()
    for nid, props in nodes.items():
        net.add_node(nid, **props)
    return net


def _add(net, type_name, cid, up, dn):
    cls = COMPONENT_TYPES[type_name]
    net.add_component(cls(cid, up, dn, **default_component_params(cls)))


def test_lint_self_loop():
    net = _net(A={})
    _add(net, "Pipe", "P1", "A", "A")
    kinds = {i["kind"] for i in lint_network(net)}
    assert "self_loop" in kinds


def test_lint_dangling_and_dead_end():
    net = _net(A={"pressure": 300000.0}, B={}, C={})
    _add(net, "Pipe", "P1", "A", "B")
    _add(net, "Pipe", "P2", "B", "C")
    _add(net, "Pipe", "P3", "C", "B")  # C 变双连；A-C?——构造悬空 D
    net.add_node("D")  # 悬空：无元件相连
    kinds = {i["kind"] for i in lint_network(net)}
    assert "dangling" in kinds
    assert "dead_end" not in kinds  # B/C 均为双连，无死腔
    net2 = _net(A={"pressure": 300000.0}, B={})
    _add(net2, "Pipe", "P1", "A", "B")  # B 单连非边界 -> 死腔
    assert "dead_end" in {i["kind"] for i in lint_network(net2)}


def test_lint_bc_conflict_and_multi_t0():
    net = _net(A={"pressure": 1e5, "total_pressure": 1.2e5,
                  "total_temperature": 800.0},
               B={"total_temperature": 900.0}, C={})
    _add(net, "Pipe", "P1", "A", "C")
    _add(net, "Pipe", "P2", "B", "C")
    kinds = {i["kind"] for i in lint_network(net)}
    assert "bc_conflict" in kinds
    assert "multi_t0" in kinds


def test_lint_no_boundary_and_placeholder():
    net = _net(A={}, B={})
    _add(net, "Pipe", "P1", "A", "B")
    assert "no_boundary" in {i["kind"] for i in lint_network(net)}
    net2 = _net(A={"pressure": 3e5}, B={"pressure": 1e5})
    _add(net2, "RibbedChannel", "RC1", "A", "B")  # 默认占位 Dh=1/A=1
    assert "placeholder_geometry" in {i["kind"] for i in lint_network(net2)}


# ------------------------------------------------------------ GUI

@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(qapp):
    from flowturbine.gui.main_window import MainWindow

    win = MainWindow()
    yield win
    win.close()


def _tree_texts(window):
    texts = []
    stack = [window._tree.topLevelItem(i)
             for i in range(window._tree.topLevelItemCount())]
    while stack:
        item = stack.pop()
        texts.append(item.text(0))
        stack.extend(item.child(i) for i in range(item.childCount()))
    return texts


def test_tree_groups_and_marks(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    window._doc.mark_dirty()
    window._action_add_component("Pipe")
    net.components["P-001"].downstream = "B"  # 直接连到 B
    # 模拟求解结果：倒灌标记
    window._last_results = {"components": {"P-001": {"flow_rate": -0.02}},
                            "choked": []}
    window._rebuild_tree()
    texts = _tree_texts(window)
    assert any(t.startswith("Pipe (") for t in texts)  # 按类型分组
    assert "P-001 ⇄倒灌" in texts
    window._last_results = None
    window._rebuild_tree()
    assert "P-001 ⇄倒灌" not in _tree_texts(window)


def test_tree_recursive_selection_sync(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    window._doc.mark_dirty()
    window._action_add_component("Pipe")
    net.components["P-001"].downstream = "B"
    window._doc.mark_dirty()
    # 树 -> 属性面板（分组头下的元件）
    item = window._find_tree_item(("component", "P-001"))
    assert item is not None
    window._tree.setCurrentItem(item)
    assert window._property._comp.component_id == "P-001"
    # 画布 -> 树
    window._on_canvas_selection("component", "P-001")
    assert window._tree.currentItem() is item


def test_export_csv(window, tmp_path):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._last_results = {"components": {"P1": {"flow_rate": 0.01,
                                                  "mass_flow": 0.012}},
                            "node_pressures": {"A": 299999.0, "B": 286000.0},
                            "converged": True, "iterations": 5,
                            "residual": 1e-12}
    window._results.set_results(window._last_results, net)
    out = tmp_path / "r.csv"
    assert window._results.export_csv(str(out)) == str(out)
    text = out.read_text(encoding="utf-8-sig")
    assert "# 节点气动参数" in text and "# 元件气动参数" in text
    assert "A" in text and "P1" in text
    assert window._results.export_csv(str(out))  # 二次导出覆盖成功


def test_lock_and_grid_snap(window):
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._doc.mark_dirty()
    canvas = window._canvas
    item_a = canvas._node_items["A"]
    # 栅格吸附：拖动落点取整到 10 px
    item_a.setPos(123, 47)
    canvas.commit_node_position(item_a)
    assert net.nodes["A"]["x"] == 120
    assert net.nodes["A"]["y"] == 50
    # 锁定：自动布局保留位置（其余节点重新布局）；文档重建后取新图元
    net.nodes["A"]["locked"] = True
    canvas.auto_layout()
    assert net.nodes["A"]["x"] == 120
    assert net.nodes["A"]["y"] == 50
    assert net.nodes["B"].get("x") != 120  # B 被重新布局
    # 锁定节点禁用拖动（重建后的新图元）
    item_a = canvas._node_items["A"]
    item_b = canvas._node_items["B"]
    movable = item_a.GraphicsItemFlag.ItemIsMovable
    assert not (item_a.flags() & movable)
    assert item_b.flags() & movable


def test_first_run_fills_aero_columns(window):
    """首跑结果表即填满气动列（曾因 set_aero 顺序颠倒全为空）。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    node_table = window._results._node_table
    assert node_table.rowCount() == 2
    assert node_table.item(0, 2).text()  # 总压列非空


def test_result_detail_follows_selection(window):
    """右侧“当前对象”随树/画布选中同步，显示该对象结果。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    tabs = window._results._tabs
    # 选中节点 -> 详情页且标题为节点 A
    window._tree.setCurrentItem(window._find_tree_item(("node", "A")))
    assert tabs.currentIndex() == 0
    assert "节点 A" in window._results._detail_table.item(0, 0).text()
    assert window._results._detail_table.rowCount() == 5
    # 选中元件 -> 12 项指标 + 标题
    window._tree.setCurrentItem(
        window._find_tree_item(("component", "P1")))
    assert "元件 P1" in window._results._detail_table.item(0, 0).text()
    assert window._results._detail_table.rowCount() == 13


def test_result_table_row_click_jumps_and_keeps_tab(window):
    """总表行点击联动选中，同时保留总表页便于连续浏览。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    tabs = window._results._tabs
    tabs.setCurrentIndex(2)  # 全部元件
    window._results._comp_table.cellClicked.emit(0, 0)
    assert tabs.currentIndex() == 2  # 不跳回详情页
    assert window._property._comp.component_id == "P1"
    assert window._results._detail_kind == "component"
    assert window._results._detail_id == "P1"


def test_side_panel_tabs_property_and_results(window):
    """属性/结果为同一右侧停靠内的分页，而非上下两个停靠栏。"""
    area = window.dockWidgetArea(window._side_dock)
    assert area == Qt.DockWidgetArea.RightDockWidgetArea
    assert window._side_tabs.count() == 2
    assert window._side_tabs.widget(0) is window._property_scroll
    assert window._side_tabs.widget(1) is window._results
    # 两个旧别名指向同一容器，视图菜单不会重复列出
    assert window._prop_dock is window._result_dock is window._side_dock


def test_run_switches_to_result_tab(window):
    """F5 求解后自动切到结果页；之后树选中不抢右侧页签。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    _add(net, "Pipe", "P1", "A", "B")
    window._doc.mark_dirty()
    window._show_property_tab()
    window._action_run(quiet=True)
    assert window._side_tabs.currentWidget() is window._results
    # 在结果页内选另一个对象：保持结果页，仅刷新详情
    window._tree.setCurrentItem(window._find_tree_item(("node", "B")))
    assert window._side_tabs.currentWidget() is window._results
    assert "节点 B" in window._results._detail_table.item(0, 0).text()
    # 新增元件需要编辑参数：自动回到属性页
    window._action_add_node()
    assert window._side_tabs.currentWidget() is window._property_scroll


def test_export_csv_no_results_message(window, monkeypatch):
    """未求解点导出：弹窗提示而非无反应。"""
    shown = []
    monkeypatch.setattr(
        "flowturbine.gui.main_window.QMessageBox.information",
        lambda *a, **k: shown.append(True))
    window._last_results = None
    window._results.clear_results()
    window._action_export_csv()
    assert shown


# ------------------------------------------------------------ 参数复制

def test_copy_params_to_same_type(window, monkeypatch):
    """参数复制：一个元件的全部参数覆盖到其余同类型元件。

    不改 ID/上下游；其他类型元件不受影响；面板未应用的输入先提交
    再复制；显式给定标记与旋转参数一并复制。
    """
    from PySide6.QtWidgets import QMessageBox

    from flowturbine.core.components import Pipe, RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_node("C")
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4}
    rc1 = RibbedChannel("RC1", "A", "B", eD=0.0625, pe=8.0,
                        heat_perimeter=0.01, **kw)
    rc1.r_in = 0.1  # 旋转参数为动态属性，构造后设置
    rc1.r_out = 0.3
    net.add_component(rc1)
    net.add_component(RibbedChannel("RC2", "B", "C", **kw))
    net.add_component(RibbedChannel("RC3", "A", "C", **kw))
    net.add_component(Pipe("P1", "A", "B", length=3.0, diameter=0.02))

    window._property.show_component("RC1")
    wall = window._property._param_editors["wall_temperature"][0]
    wall.setText("676.85")  # 界面单位 ℃（= 950 K），未点“应用修改”
    for radio in window._property._param_radios.values():  # 默认全不选
        radio.setChecked(True)
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.question",
        staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes))
    window._property._copy_params_to_same_type()

    for cid in ("RC2", "RC3"):
        comp = net.components[cid]
        assert comp.wall_temperature == pytest.approx(950.0)
        assert comp.eD == pytest.approx(0.0625)
        assert comp.pe == pytest.approx(8.0)
        assert comp.heat_perimeter == pytest.approx(0.01)
        assert comp._heat_perimeter_explicit is True  # 显式标记随参数复制
        assert comp.r_in == pytest.approx(0.1)
        assert comp.r_out == pytest.approx(0.3)
    assert net.components["RC2"].upstream == "B"  # 连接保持不变
    assert net.components["RC2"].downstream == "C"
    assert net.components["RC3"].upstream == "A"
    assert net.components["RC3"].downstream == "C"
    assert net.components["P1"].length == pytest.approx(3.0)  # 异类不受影响
    assert window._property.has_pending_changes() is False
    assert window._property._comp.component_id == "RC1"


def test_copy_params_cancel_keeps_targets(window, monkeypatch):
    """确认对话框选“否”：目标元件参数保持不变。"""
    from PySide6.QtWidgets import QMessageBox

    from flowturbine.core.components import RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4}
    net.add_component(RibbedChannel("RC1", "A", "B", eD=0.0625, **kw))
    net.add_component(RibbedChannel("RC2", "A", "B", **kw))
    window._property.show_component("RC1")
    for radio in window._property._param_radios.values():
        radio.setChecked(True)  # 默认全不选，此处全部勾选以命中确认框
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.question",
        staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.No))
    window._property._copy_params_to_same_type()
    assert net.components["RC2"].eD == pytest.approx(0.05)  # 仍为默认值


def test_copy_selected_params_only(window, monkeypatch):
    """参数前圆点决定复制范围：勾选的复制，未勾选的保留目标自身值。"""
    from PySide6.QtWidgets import QMessageBox

    from flowturbine.core.components import RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4}
    rc1 = RibbedChannel("RC1", "A", "B", eD=0.0625, pe=8.0, **kw)
    rc1.r_in = 0.1
    rc1.r_out = 0.3
    net.add_component(rc1)
    net.add_component(RibbedChannel("RC2", "A", "B", **kw))

    window._property.show_component("RC1")
    prop = window._property
    radios = prop._param_radios
    assert not any(r.isChecked() for r in radios.values())  # 默认全不选
    # 只复制 wall_temperature 与 r_out
    for name, radio in radios.items():
        radio.setChecked(name in ("wall_temperature", "r_out"))
    prop._param_editors["wall_temperature"][0].setText("676.85")  # = 950 K
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    prop._copy_params_to_same_type()

    rc2 = net.components["RC2"]
    assert rc2.wall_temperature == pytest.approx(950.0)  # 勾选：已复制
    assert rc2.r_out == pytest.approx(0.3)               # 勾选：已复制
    assert rc2.eD == pytest.approx(0.05)                 # 未勾选：保留默认
    assert rc2.pe == pytest.approx(10.0)                 # 未勾选：保留默认
    assert getattr(rc2, "r_in", None) is None            # 未勾选：保留原状态

    # 全部取消勾选：提示不执行（复制后面板已重建，取最新圆点）
    shown = []
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.information",
        lambda *a, **k: shown.append(True))
    for radio in prop._param_radios.values():
        radio.setChecked(False)
    prop._copy_params_to_same_type()
    assert shown
    assert net.components["RC2"].wall_temperature == pytest.approx(950.0)


def test_copy_params_no_other_same_type(window, monkeypatch):
    """没有其他同类元件：弹窗提示且不修改任何对象。"""
    from flowturbine.core.components import Pipe

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=3.0, diameter=0.02))
    window._property.show_component("P1")
    shown = []
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.information",
        lambda *a, **k: shown.append(True))
    window._property._copy_params_to_same_type()
    assert shown
    assert net.components["P1"].length == pytest.approx(3.0)


# ---------------------------------------- 拖动保留结果 + 结果档案

def test_no_duplicate_apply_buttons(window):
    """反复切换元件页/概览页不残留旧的“应用修改”按钮。

    元件页按钮行是嵌套布局：面板清理若不递归销毁，每次重建都会
    多出一组按钮（回归：概览页出现两个“应用修改”）。
    """
    from PySide6.QtWidgets import QAbstractButton, QApplication

    from flowturbine.core.components import Pipe

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=1.0, diameter=0.02))

    def apply_buttons():
        return [b for b in window._property.findChildren(QAbstractButton)
                if b.text() == "应用修改"
                and b.isVisibleTo(window._property)]

    window._property.show_component("P1")
    window._property.show_component("P1")
    window._property.show_overview()
    QApplication.processEvents()
    assert apply_buttons() == []  # 概览页不残留任何“应用修改”
    window._property.show_component("P1")
    QApplication.processEvents()
    assert len(apply_buttons()) == 1  # 元件页有且只有一组


def test_ui_units_bar_and_celsius(window):
    """界面单位换算回归：输入/显示用 bar 与 ℃，存储仍是 Pa 与 K。"""
    from flowturbine.gui.widgets.topology_canvas import (
        _node_tooltip,
    )

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.nodes["A"]["total_temperature"] = 800.0
    window._property.show_node("A")
    assert window._property._edit_pressure.text() == "3"      # 3 bar
    assert window._property._edit_t0.text() == "526.85"       # 526.85 ℃
    window._property._edit_pressure.setText("4")
    window._property._edit_t0.setText("100")
    window._property._apply_node()
    assert net.nodes["A"]["pressure"] == pytest.approx(4e5)
    assert net.nodes["A"]["total_temperature"] == pytest.approx(373.15)

    # 工质温度同样以 ℃ 输入
    window._property.show_fluid()
    assert window._property._edit_fluid_temp.text() == "20"  # 293.15 K
    window._property._edit_fluid_temp.setText("60")
    window._property._apply_fluid()
    assert window._doc.fluid.temperature == pytest.approx(333.15)

    # 结果表与画布标注使用工程单位
    headers = [window._results._node_table.horizontalHeaderItem(i).text()
               for i in range(5)]
    assert headers == ["节点", "静压 [bar]", "总压 [bar]",
                       "静温 [℃]", "总温 [℃]"]
    tip = _node_tooltip("A", net.nodes["A"])
    assert "静压边界: 4 bar" in tip
    assert "总温边界: 100 ℃" in tip


def _solve_simple(window):
    from flowturbine.core.components import Pipe

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", inflow=-0.001)
    net.add_component(Pipe("P1", "A", "B", length=50, diameter=0.05,
                           roughness=4.6e-5))
    window._doc.mark_dirty()
    window._action_run(quiet=True)


def test_node_move_keeps_results(window, tmp_path):
    """拖动节点只改布局元数据：标脏保存，结果表/画布标注/快照保留。"""
    import json

    _solve_simple(window)
    assert window._last_results is not None
    item = window._canvas._node_items["B"]
    item.setPos(500.0, -300.0)
    window._canvas.commit_node_position(item)
    assert window._doc.dirty is True
    assert window._last_results is not None  # 结果未失效
    assert window._results._node_table.rowCount() == 2  # 表格未被清空
    assert "P1" in window._canvas._comp_items  # 画布流量标注仍在
    path = tmp_path / "moved.json"
    window._doc.path = str(path)
    assert window._action_save() is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["nodes"]["B"]["x"] == pytest.approx(500.0)
    assert "results" in data  # 保存时结果随工程保留


def test_auto_layout_keeps_results(window):
    """自动布局同理：只改布局，不使结果失效。"""
    _solve_simple(window)
    window._canvas.auto_layout()
    assert window._doc.dirty is True
    assert window._last_results is not None
    assert window._results._comp_table.rowCount() == 1


def test_history_auto_saved_per_run(window, tmp_path):
    """每次求解自动存档；相同参数去重；随工程保存与重开恢复。"""
    import json

    _solve_simple(window)
    assert len(window._doc.results_history) == 1
    assert window._results._history_combo.count() == 1
    window._doc.network.components["P1"].length = 10.0
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    assert len(window._doc.results_history) == 2
    window._action_run(quiet=True)  # 相同参数重复计算：去重不新增
    assert len(window._doc.results_history) == 2
    assert window._results._history_combo.count() == 2

    path = tmp_path / "hist.json"
    window._doc.path = str(path)
    assert window._action_save() is True
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["results_history"]) == 2

    from flowturbine.gui.main_window import MainWindow
    win2 = MainWindow()
    try:
        win2._doc.open_project(str(path))
        assert len(win2._doc.results_history) == 2
        assert win2._results._history_combo.count() == 2
        assert win2._results._history_combo.isEnabled()
    finally:
        win2.close()


def test_history_view_and_delete(window, tmp_path, monkeypatch):
    """下拉框切换查看历史结果；删除条目后档案与文件同步。"""
    import json

    from PySide6.QtWidgets import QMessageBox

    _solve_simple(window)
    dp1 = window._last_results["components"]["P1"]["pressure_drop"]
    window._doc.network.components["P1"].length = 10.0
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    dp2 = window._last_results["components"]["P1"]["pressure_drop"]
    assert dp1 != pytest.approx(dp2)  # 管长 5 倍变化，压降显著不同
    # 切到第一条：显示旧参数下的结果
    window._results._history_combo.setCurrentIndex(0)
    assert window._last_results["components"]["P1"]["pressure_drop"] == \
        pytest.approx(dp1)
    # 删除当前选中的历史条目
    monkeypatch.setattr(
        "flowturbine.gui.main_window.QMessageBox.question",
        staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    window._results._history_delete_btn.click()
    assert len(window._doc.results_history) == 1
    assert window._results._history_combo.count() == 1
    assert window._doc.dirty is True
    path = tmp_path / "hist_del.json"
    window._doc.path = str(path)
    window._action_save()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["results_history"]) == 1


def test_spinbox_wheel_disabled(window):
    """微调框禁用滚轮：滚动浏览面板不误改参数。"""
    window._action_add_component("Pipe")
    window._property.show_component("P-001")
    spins = window._property.findChildren(QDoubleSpinBox)
    assert spins

    class _FakeWheel:
        def __init__(self):
            self.ignored = False

        def ignore(self):
            self.ignored = True

    ev = _FakeWheel()
    spins[0].wheelEvent(ev)
    assert ev.ignored  # wheelEvent 直接 ignore，不消费、不改值


def test_copy_paste_component(window):
    """复制元件参数（含旋转属性），粘贴以选中节点为上游连续应用。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    window._doc.mark_dirty()
    window._action_add_component("Orifice")
    comp = net.components["F-001"]
    comp.downstream = "B"
    comp.Cd = 0.7
    comp.diameter = 0.003
    comp.r_in = 0.2
    comp.r_out = 0.35
    comp.coriolis_k = 0.5
    window._doc.mark_dirty()
    # 选中元件 -> 复制
    window._tree.setCurrentItem(
        window._find_tree_item(("component", "F-001")))
    window._action_copy()
    assert window._comp_clipboard["params"]["Cd"] == 0.7
    assert window._comp_clipboard["rotation"]["r_out"] == 0.35
    # 未选中节点时沿用原上游
    window._tree.clearSelection()
    window._action_paste()
    p2 = net.components["F-002"]
    assert p2.upstream == "A" and p2.Cd == 0.7
    assert p2.r_in == 0.2 and p2.coriolis_k == 0.5
    assert p2.downstream != "B"  # 新下游节点
    # 选中节点 B -> 连续粘贴：相同孔径参数批量应用
    window._tree.setCurrentItem(window._find_tree_item(("node", "B")))
    window._action_paste()
    p3 = net.components["F-003"]
    assert p3.upstream == "B"
    assert p3.diameter == comp.diameter and p3.Cd == 0.7


def test_paste_empty_clipboard(window):
    """空剪贴板粘贴：状态栏提示，不崩溃、不建元件。"""
    window._comp_clipboard = None
    n_before = len(window._doc.network.components)
    window._action_paste()
    assert len(window._doc.network.components) == n_before


def test_lock_persist_roundtrip(window, tmp_path):
    from flowturbine.io.project_io import load_project, save_project

    net = window._doc.network
    net.add_node("A", pressure=300000, x=10.0, y=20.0, locked=True)
    path = str(tmp_path / "p.json")
    save_project(net, window._doc.fluid, path)
    net2, _fluid = load_project(path)
    assert net2.nodes["A"].get("locked") is True
    assert net2.nodes["A"]["x"] == 10.0


# ------------------------------------------------------------ 修改后自动应用

def _enable_auto_apply(prop):
    """打开“修改后自动应用”开关（先归零保证从已知状态开始）。"""
    from PySide6.QtCore import QSettings

    QSettings("FlowTurbine", "FlowTurbine").remove("property/auto_apply")
    chk = prop._auto_chk
    chk.setChecked(False)
    chk.setChecked(True)
    return chk


def _disable_auto_apply(chk) -> None:
    from PySide6.QtCore import QSettings

    chk.setChecked(False)
    QSettings("FlowTurbine", "FlowTurbine").remove("property/auto_apply")


def test_auto_apply_component_param(window, qapp):
    """开启自动应用：微调框输入完成（回车/焦点离开）即生效，无需点按钮。

    自动应用不重建表单：控件保持存活（焦点/交互不被打断），仅刷新标题。
    """
    from flowturbine.core.components import Pipe

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=3.0, diameter=0.02))
    window._property.show_component("P1")
    prop = window._property
    chk = _enable_auto_apply(prop)
    try:
        length = prop._param_editors["length"][0]
        length.setValue(5.0)              # 改值 -> 标记未应用
        assert prop.has_pending_changes()
        assert net.components["P1"].length == pytest.approx(3.0)
        length.editingFinished.emit()     # 模拟回车/焦点离开
        qapp.processEvents()              # 队列化的自动应用执行
        assert net.components["P1"].length == pytest.approx(5.0)
        assert not prop.has_pending_changes()
        assert prop._param_editors["length"][0] is length  # 表单未重建
        assert prop._box.title() == "Pipe P1"
    finally:
        _disable_auto_apply(chk)


def test_auto_apply_wall_temperature_line_edit(window, qapp):
    """QLineEdit 路径：壁温 ℃ 输入完成后自动提交（自动转 K 存储）。"""
    from flowturbine.core.components import RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4}
    net.add_component(RibbedChannel("RC1", "A", "B", **kw))
    window._property.show_component("RC1")
    prop = window._property
    chk = _enable_auto_apply(prop)
    try:
        wall = prop._param_editors["wall_temperature"][0]
        wall.setText("676.85")            # ℃（= 950 K）
        wall.editingFinished.emit()
        qapp.processEvents()
        assert net.components["RC1"].wall_temperature == pytest.approx(950.0)
        assert not prop.has_pending_changes()
    finally:
        _disable_auto_apply(chk)


def test_auto_apply_invalid_input_stays_pending(window, qapp, monkeypatch):
    """自动应用校验失败：静默保持未应用（无弹窗），点按钮才提示。"""
    from PySide6.QtWidgets import QMessageBox

    from flowturbine.core.components import RibbedChannel

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4}
    net.add_component(RibbedChannel("RC1", "A", "B", wall_temperature=950.0,
                                    **kw))
    window._property.show_component("RC1")
    prop = window._property
    chk = _enable_auto_apply(prop)
    shown = []
    monkeypatch.setattr(
        "flowturbine.gui.widgets.property_panel.QMessageBox.warning",
        lambda *a, **k: shown.append(True))
    try:
        wall = prop._param_editors["wall_temperature"][0]
        wall.setText("abc")               # 非法数值
        wall.editingFinished.emit()
        qapp.processEvents()
        # 未生效、无弹窗、保持未应用（用户点按钮可查看错误）
        assert net.components["RC1"].wall_temperature == pytest.approx(950.0)
        assert prop.has_pending_changes()
        assert not shown
        prop._apply_component()           # 手动应用：弹出校验错误
        assert shown
        assert prop.has_pending_changes()
    finally:
        _disable_auto_apply(chk)


def test_auto_apply_node_boundary(window, qapp):
    """节点页同样自动应用：静压边界输入完成即写入网络。"""
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    window._property.show_node("B")
    prop = window._property
    chk = _enable_auto_apply(prop)
    try:
        prop._edit_pressure.setText("2.5")   # bar
        prop._edit_pressure.editingFinished.emit()
        qapp.processEvents()
        assert net.nodes["B"]["pressure"] == pytest.approx(2.5e5)
        assert not prop.has_pending_changes()
        assert prop._box.title() == "节点 B"   # 表单未重建
    finally:
        _disable_auto_apply(chk)


def test_auto_apply_setting_persisted(qapp):
    """开关状态经 QSettings 持久化：新面板实例（重启）保持上次选择。"""
    from PySide6.QtCore import QSettings

    from flowturbine.gui.document import ProjectDocument
    from flowturbine.gui.widgets.property_panel import PropertyPanel

    QSettings("FlowTurbine", "FlowTurbine").remove("property/auto_apply")
    panel = PropertyPanel(ProjectDocument())
    chk = panel._auto_chk
    assert not chk.isChecked()             # 默认关闭
    try:
        chk.setChecked(True)
        assert QSettings("FlowTurbine", "FlowTurbine").value(
            "property/auto_apply", False, bool)
        panel2 = PropertyPanel(ProjectDocument())
        assert panel2._auto_chk.isChecked()  # 新实例读到持久化状态
        panel2._auto_chk.setChecked(False)
        assert not QSettings("FlowTurbine", "FlowTurbine").value(
            "property/auto_apply", False, bool)
    finally:
        _disable_auto_apply(chk)
