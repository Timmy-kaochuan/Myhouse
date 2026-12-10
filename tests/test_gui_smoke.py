"""GUI 冒烟测试：offscreen 平台下实例化主窗口并走通建模→仿真流程。"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from flowturbine.core.components import Pipe, Valve
from flowturbine.io.project_io import COMPONENT_TYPES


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


def test_model_menu_uses_labeled_sections(window):
    """建模菜单仅用带标题的分割线区分元件库与元件操作，不建子菜单。"""
    model_menu = next(
        action.menu() for action in window.menuBar().actions()
        if action.text().startswith("建模"))
    actions = model_menu.actions()
    texts = [action.text().replace("&", "") for action in actions]
    operation_index = texts.index("元件操作")

    assert texts[0] == "元件库" and actions[0].isSeparator()
    assert actions[operation_index].isSeparator()
    assert texts.index("添加节点(D)") < operation_index
    assert texts.index("添加冷却通道(C)") < operation_index
    operation_texts = texts[operation_index + 1:]
    assert operation_texts[:4] == ["删除选中对象(L)", "复制元件(C)",
                                   "粘贴元件(P)", "自动布局(A)"]
    assert all(action.menu() is None for action in actions)


def test_toolbar_keeps_only_high_frequency_actions(window):
    """低频建模按钮已从工具栏移除，但菜单动作/快捷键仍保留。"""
    from PySide6.QtWidgets import QToolBar

    tb = window.findChild(QToolBar, "mainToolbar")
    assert tb is not None
    texts = [a.text() for a in tb.actions()]
    for removed in ("删除选中", "复制元件", "粘贴元件", "自动布局",
                    "栅格吸附", "导出CSV"):
        assert removed not in texts
    # 菜单中仍可执行（功能未删，只是不占工具栏）
    menu_texts = [a.text() for top in window.menuBar().actions() if top.menu()
                  for a in top.menu().actions()]
    assert any("删除选中对象" in t for t in menu_texts)
    assert any("复制元件" in t for t in menu_texts)
    assert any("粘贴元件" in t for t in menu_texts)
    assert any("自动布局" in t for t in menu_texts)
    assert any("栅格吸附" in t for t in menu_texts)
    assert any("导出结果 CSV" in t for t in menu_texts)
    # 吸附开关仍可用且默认开启
    assert window._snap_action.isChecked() is True
    window._snap_action.setChecked(False)
    assert window._canvas._grid_snap is False
    window._snap_action.setChecked(True)
    # 工具栏可隐藏，并能从“视图”菜单恢复（需先 show，未显示窗口的
    # 工具栏可见性尚未由 Qt 初始化）
    window.show()
    QApplication.processEvents()
    toggle = window._toolbar.toggleViewAction()
    assert toggle.text() == "主工具栏"
    assert toggle.isChecked() is True
    toggle.trigger()
    assert toggle.isChecked() is False and window._toolbar.isHidden()
    toggle.trigger()
    assert toggle.isChecked() is True and not window._toolbar.isHidden()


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
    window._property._edit_pressure.setText("2.5")  # 界面单位 bar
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


def test_optional_float_roundtrip_keeps_value(window):
    """bug 复现：壁温输入 -> 应用 -> 输入框不得变空；再次应用不丢值。

    所有 float|None 字段（wall_temperature/heat_perimeter/angle）
    共用可选文本框，回填必须覆盖该分支。
    """
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=1.0, diameter=0.02))
    prop = window._property
    prop.show_component("P1")
    widget, _getter = prop._param_editors["wall_temperature"]
    assert widget.text().strip() == ""  # 初始 None=绝热
    widget.setText("676.85")  # 界面单位 ℃（= 950 K）
    prop._apply_component()
    assert net.components["P1"].wall_temperature == pytest.approx(950.0)
    # 重建表单后必须回填，而不是“数值消失”
    widget2, _ = prop._param_editors["wall_temperature"]
    assert widget2.text().strip() == "676.85"
    # 不修改直接再应用：不得把已设置的壁温覆盖成 None
    prop._apply_component()
    assert net.components["P1"].wall_temperature == pytest.approx(950.0)


def test_save_applies_pending_wall_temperature(window, tmp_path):
    """只填写壁温、未点“应用修改”就保存时，JSON 不能仍是 null。"""
    import json

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=1.0, diameter=0.02))
    prop = window._property
    prop.show_component("P1")
    assert prop.has_pending_changes() is False
    widget, _getter = prop._param_editors["wall_temperature"]
    widget.setText("576.85")  # 界面单位 ℃（= 850 K）
    assert prop.has_pending_changes() is True

    path = tmp_path / "pending_wall.json"
    window._doc.path = str(path)
    assert window._action_save() is True

    assert net.components["P1"].wall_temperature == pytest.approx(850.0)
    assert prop.has_pending_changes() is False
    widget2, _ = prop._param_editors["wall_temperature"]
    assert widget2.text() == "576.85"
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    saved = {item["component_id"]: item for item in data["components"]}
    assert saved["P1"]["params"]["wall_temperature"] == pytest.approx(850.0)


def test_auto_optional_fd_stays_auto(window, tmp_path):
    """fd 自动估算值不回填为硬编码；显式值回填，且两种状态可持久化。"""
    from flowturbine.core.components import Elbow
    from flowturbine.io.project_io import load_project, save_project

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Elbow("E1", "A", "B", diameter=0.05))
    net.add_component(Elbow("E2", "A", "B", diameter=0.05))
    prop = window._property
    prop.show_component("E1")
    fd_edit = prop._param_editors["fd"][0]
    assert fd_edit.text() == ""
    assert "自动" in fd_edit.placeholderText()
    fd_edit.setText("0.017")
    prop._apply_component()
    assert net.components["E1"].fd == pytest.approx(0.017)
    fd_edit2 = prop._param_editors["fd"][0]
    assert fd_edit2.text() == "0.017"
    prop._apply_component()
    assert net.components["E1"].fd == pytest.approx(0.017)
    # E2 保持自动；保存/加载后显式标记不丢失
    path = str(tmp_path / "fd.json")
    save_project(net, window._doc.fluid, path)
    net2, _ = load_project(path)
    assert net2.components["E1"]._fd_explicit is True
    assert net2.components["E2"]._fd_explicit is False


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


def test_gui_shows_final_thermal_coupled_hydraulics(window):
    """界面结果取热-水力耦合最终解，不丢弃 ThermalSolver.hydraulic。

    强换热+孔板场景下初始流场与最终流场可达数个百分点；若显示初值，
    用户会误以为“再点一次求解才更准”。
    """
    from flowturbine.core.components import Orifice, RibbedChannel
    from flowturbine.core.fluid import Fluid
    from flowturbine.core.thermal.solver import ThermalSolver

    net = window._doc.network
    window._doc.fluid = Fluid("Air", 700.0, 1.5e6)
    net.add_node("s", pressure=1.5e6, total_temperature=700.0)
    net.add_node("j")
    net.add_node("a", pressure=1.0e5)
    net.add_node("b", pressure=1.0e5)
    kw = {"length": 0.2, "hydraulic_diameter": 0.01, "flow_area": 1e-4,
          "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0}
    net.add_component(RibbedChannel("R1", "s", "j",
                                    wall_temperature=950.0, **kw))
    net.add_component(Orifice("F1", "j", "a", diameter=0.001,
                              Cd=0.7, count=20))
    net.add_component(RibbedChannel("R2", "j", "b",
                                    wall_temperature=800.0, **kw))
    window._action_run(quiet=True)
    shown = window._last_results
    assert shown is not None and shown["converged"]
    # 独立复算同一耦合过程，显示值必须等于最终热耦合水力解
    th = ThermalSolver(net, "Air", inlet_temperature=700.0,
                       reference_pressure=1.35e6, segments=20).solve()
    assert th.converged
    for cid in ("R1", "F1", "R2"):
        assert shown["components"][cid]["mass_flow"] == pytest.approx(
            th.hydraulic["components"][cid]["mass_flow"], rel=1e-7)
    assert "热耦合" in window.statusBar().currentMessage()
    assert "kg/s" in window._results._status.text()


def test_save_keeps_results_and_reopen_restores(window, tmp_path):
    """保存不清空结果；结果随工程持久化，重开恢复表格/画布/详情。"""
    import json

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B", pressure=100000)
    net.add_component(Pipe("P1", "A", "B", length=1.0, diameter=0.02))
    window._doc.mark_dirty()
    window._action_run(quiet=True)
    assert window._last_results is not None
    q_before = dict(window._last_results["components"]["P1"])
    path = str(tmp_path / "with_results.json")
    window._doc.path = path  # 绕过保存对话框，走真实保存动作
    assert window._action_save() is True
    # 关键回归：保存不是模型修改，结果与画布标注必须仍在
    assert window._last_results is not None
    assert window._results._comp_table.rowCount() == 1
    assert window._results._node_table.rowCount() == 2
    assert "P1" in window._canvas._comp_items
    assert window._doc.dirty is False
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    assert data["results"]["hydro"]["components"]["P1"]["flow_rate"] == \
        pytest.approx(q_before["flow_rate"])

    # 模拟关闭后重开：新窗口打开同一文件，无需求解即有结果
    from flowturbine.gui.main_window import MainWindow
    window2 = MainWindow()
    try:
        snapshot = window2._doc.open_project(path)
        assert snapshot is not None
        assert window2._last_results is not None
        assert window2._results._comp_table.rowCount() == 1
        assert window2._results._node_table.rowCount() == 2
        assert window2._results._aero is not None
        assert window2._canvas._result_payload[0] is not None
        assert window2._last_results["components"]["P1"]["flow_rate"] == \
            pytest.approx(q_before["flow_rate"])
        # 详情页可直接显示恢复结果
        window2._tree.setCurrentItem(
            window2._find_tree_item(("component", "P1")))
        assert "元件 P1" in window2._results._detail_table.item(0, 0).text()
    finally:
        window2.close()


def test_open_legacy_project_without_results(window, tmp_path):
    """旧工程无 results 段：正常打开，不伪造结果。"""
    path = str(tmp_path / "legacy.json")
    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(Pipe("P1", "A", "B", length=1.0, diameter=0.02))
    from flowturbine.io.project_io import save_project
    save_project(net, window._doc.fluid, path)  # 不带 results
    assert window._doc.open_project(path) is None
    assert window._last_results is None
    assert window._results._comp_table.rowCount() == 0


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


def test_canvas_drag_node_with_source_keeps_lines_attached(window):
    """拖动挂了源元件的节点时连线必须跟随（源元件无 update_line 回归）。

    源元件是节点子图元、随节点自动移动；若把 SourceItem 也当连线元件
    调用 update_line，会抛 AttributeError 中断 itemChange——连线停在
    旧位置，画面上表现为“节点拖走了、线没跟上/断线”。
    """
    from flowturbine.core.components import PressureSource

    net = window._doc.network
    net.add_node("A", pressure=300000)
    net.add_node("B")
    net.add_component(PressureSource("PS-001", "A", pressure=300000))
    net.add_component(Pipe("P1", "A", "B", length=10, diameter=0.05))
    window._doc.mark_dirty()

    canvas = window._canvas
    canvas._node_items["A"].setPos(-300.0, 0.0)  # 旧实现此处抛 AttributeError
    pipe_rect = canvas._comp_items["P1"].boundingRect()
    assert pipe_rect.left() < -200.0  # 包围盒已随节点新位置更新


def test_property_edit_preserves_layout(window):
    net = window._doc.network
    net.add_node("A", pressure=100000)
    net.nodes["A"]["x"], net.nodes["A"]["y"] = 123.0, 456.0
    window._property.show_node("A")
    window._property._edit_pressure.setText("1.5")  # 界面单位 bar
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


def test_canvas_result_annotations(qapp):
    """求解后画布挂 ṁ/Δp 与节点温度标注；新建工程时同步清除。"""
    from flowturbine.gui.main_window import MainWindow

    win = MainWindow()
    try:
        net = win._doc.network
        net.add_node("A", pressure=300000)
        net.add_node("B", inflow=-0.001)
        net.add_component(Pipe("P1", "A", "B", length=50, diameter=0.05,
                               roughness=4.6e-5))
        win._doc.mark_dirty()
        win._action_run(quiet=True)
        canvas = win._canvas
        item = canvas._comp_items["P1"]
        assert item._result_text.isVisible()
        text = item._result_text.text()
        assert "ṁ" in text and ("kg/s" in text or "g/s" in text) and "Δp" in text
        assert "℃" in canvas._node_items["A"]._temp_text.text()
        assert "℃" in canvas._node_items["B"]._temp_text.text()

        win._doc.dirty = False
        win._action_new()
        assert canvas._comp_items == {}
        assert not win._results._comp_table.rowCount()
    finally:
        win._doc.dirty = False
        win.close()


def test_canvas_reverse_flow_annotation(qapp):
    """负流量（倒灌）：标注追加“倒灌”转警示红，箭头翻转，表格同步标记。"""
    from flowturbine.gui.main_window import MainWindow

    win = MainWindow()
    try:
        net = win._doc.network
        net.add_node("A", pressure=300000)
        net.add_node("B", pressure=310000)  # 下游压力更高 -> 倒灌
        net.add_component(Pipe("P1", "A", "B", length=50, diameter=0.05,
                               roughness=4.6e-5))
        win._doc.mark_dirty()
        win._action_run(quiet=True)
        canvas = win._canvas
        item = canvas._comp_items["P1"]
        assert item._result_text.isVisible()
        assert item._reverse_flow
        assert "倒灌" in item._result_text.text()
        cell = win._results._comp_table.item(0, 2)
        assert "倒灌" in cell.text()

        # 清除结果后恢复正向默认样式
        canvas.set_results(None)
        assert not item._reverse_flow
        assert not item._result_text.isVisible()
    finally:
        win._doc.dirty = False
        win.close()


def test_canvas_renders_all_glyphs_with_results(qapp):
    """10 类元件符号 + 端口方块离屏渲染冒烟，结果标注全部上图。"""
    from flowturbine.gui.main_window import MainWindow

    win = MainWindow()
    try:
        net = win._doc.network
        n = 11
        for i in range(1, n + 1):
            nid = f"N{i}"
            if i == 1:
                net.add_node(nid, pressure=500000)
            elif i == n:
                net.add_node(nid, pressure=101325)
            else:
                net.add_node(nid)
            net.nodes[nid]["x"] = 60 + (i - 1) * 110
            net.nodes[nid]["y"] = 200 if i % 2 else 140
        chain = [
            ("Entrance", "EN1", {"diameter": 0.05}),
            ("Elbow", "E1", {"diameter": 0.05, "angle": 90.0}),
            ("Pipe", "P1", {"length": 2.0, "diameter": 0.05}),
            ("RibbedChannel", "RC1",
             {"length": 0.3, "hydraulic_diameter": 0.012, "flow_area": 1.5e-4}),
            ("Valve", "V1", {"kv": 10.0}),
            ("Pump", "PU1",
             {"shutoff_head": 30.0, "rated_flow": 0.01, "rated_head": 20.0}),
            ("Orifice", "F1", {"diameter": 0.004, "Cd": 0.7, "count": 5}),
            ("Tee", "T1", {"diameter": 0.05}),
            ("Reducer", "R1", {"d_upstream": 0.05, "d_downstream": 0.03}),
            ("Exit", "EX1", {"diameter": 0.03}),
        ]
        for i, (cls_name, cid, kwargs) in enumerate(chain, start=1):
            cls = COMPONENT_TYPES[cls_name]
            net.add_component(cls(cid, f"N{i}", f"N{i + 1}", **kwargs))
        win._doc.mark_dirty()
        win._action_run(quiet=True)

        canvas = win._canvas
        assert set(canvas._comp_items) == {cid for _t, cid, _k in chain}
        for item in canvas._comp_items.values():
            assert item._result_text.isVisible()
        for item in canvas._node_items.values():
            assert item._temp_text.isVisible()

        from PySide6.QtGui import QColor, QImage, QPainter

        img = QImage(1400, 400, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(QColor("white"))
        painter = QPainter(img)
        canvas._scene.render(painter)
        painter.end()
        assert not img.isNull()
    finally:
        win._doc.dirty = False
        win.close()


def test_fluid_action_reveals_closed_property_dock(window):
    """属性面板停靠窗被关闭后，工质设置仍会显示面板并载入工质表单。"""
    window._prop_dock.close()
    assert window._prop_dock.isHidden()
    window._action_fluid()
    assert not window._prop_dock.isHidden()
    assert window._property._edit_fluid_name.currentText() == "Water"
