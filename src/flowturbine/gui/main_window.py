"""FlowTurbine 主窗口：工程管理、管网建模、仿真运行与结果查看。"""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QStyle,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
)

from flowturbine.core.aero import compute_aero, is_gas
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.solver import ThermalSolver
from flowturbine.gui.document import ProjectDocument
from flowturbine.gui.widgets.property_panel import (
    PropertyPanel,
    default_component_params,
)
from flowturbine.gui.widgets.result_panel import ResultPanel
from flowturbine.gui.widgets.topology_canvas import TopologyCanvas
from flowturbine.io.project_io import COMPONENT_TYPES

_FILE_FILTER = "FlowTurbine 工程 (*.json)"

# 建模菜单项：类型名 -> (菜单文字, 元件 ID 前缀)
_COMPONENT_ACTIONS = [
    ("Pipe", "添加管道(&P)", "P"),
    ("RibbedChannel", "添加冷却通道(&C)", "RC"),
    ("Valve", "添加阀门(&V)", "V"),
    ("Pump", "添加泵(&U)", "PU"),
    ("Orifice", "添加气膜孔/孔板(&O)", "F"),
    ("Elbow", "添加弯头(&E)", "E"),
    ("Tee", "添加三通(&T)", "T"),
    ("Reducer", "添加变径管(&R)", "R"),
    ("Entrance", "添加入口(&N)", "EN"),
    ("Exit", "添加出口(&X)", "EX"),
]


class MainWindow(QMainWindow):
    """主窗口：Flowmaster 式停靠布局——中央拓扑画布，左侧模型树、
    右侧属性面板、底部仿真结果，顶部工具栏。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("FlowTurbine")
        self.resize(1280, 840)

        self._doc = ProjectDocument(self)
        self._doc.changed.connect(self._on_doc_changed)

        self._tree = QTreeWidget()
        self._tree.setHeaderLabels(["对象", "ID / 类型"])
        self._tree.setColumnWidth(0, 120)
        self._tree.itemSelectionChanged.connect(self._on_tree_selection)

        self._property = PropertyPanel(self._doc)
        self._property_scroll = QScrollArea()
        self._property_scroll.setWidgetResizable(True)
        self._property_scroll.setWidget(self._property)

        self._canvas = TopologyCanvas(self._doc)
        self._canvas.selection_changed.connect(self._on_canvas_selection)
        self._canvas.blank_clicked.connect(self._on_canvas_blank)
        self._results = ResultPanel()

        # Flowmaster 式布局：中央画布 + 左模型树 + 右属性 + 底部结果
        self.setCentralWidget(self._canvas)
        self._build_docks()
        self._build_toolbar()

        self._build_menus()
        self._on_doc_changed()

    # ------------------------------------------------------------ 布局构建

    def _build_docks(self) -> None:
        """停靠窗口：左（模型树）、右（属性）、下（仿真结果）。"""
        self._tree_dock = QDockWidget("模型浏览器", self)
        self._tree_dock.setObjectName("dockModelTree")
        self._tree_dock.setWidget(self._tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                           self._tree_dock)

        self._prop_dock = QDockWidget("属性面板", self)
        self._prop_dock.setObjectName("dockProperty")
        self._prop_dock.setWidget(self._property_scroll)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self._prop_dock)

        self._result_dock = QDockWidget("仿真结果", self)
        self._result_dock.setObjectName("dockResults")
        self._result_dock.setWidget(self._results)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea,
                           self._result_dock)

        features = (QDockWidget.DockWidgetFeature.DockWidgetMovable
                    | QDockWidget.DockWidgetFeature.DockWidgetClosable
                    | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        for dock in (self._tree_dock, self._prop_dock, self._result_dock):
            dock.setFeatures(features)
        self.resizeDocks([self._tree_dock, self._prop_dock], [260, 320],
                         Qt.Orientation.Horizontal)
        self.resizeDocks([self._result_dock], [220],
                         Qt.Orientation.Vertical)

    def _build_toolbar(self) -> None:
        """主工具栏：文件 | 建模 | 仿真（图标取自系统样式）。"""
        tb = QToolBar("主工具栏", self)
        tb.setObjectName("mainToolbar")
        tb.setIconSize(QSize(16, 16))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setMovable(False)
        self.addToolBar(tb)
        style = self.style()

        def act(text, slot, icon=None):
            action = QAction(icon, text, self) if icon else QAction(text, self)
            action.triggered.connect(slot)
            return action

        tb.addAction(act("新建", self._action_new,
                         style.standardIcon(
                             QStyle.StandardPixmap.SP_FileDialogNewFolder)))
        tb.addAction(act("打开", self._action_open,
                         style.standardIcon(
                             QStyle.StandardPixmap.SP_DialogOpenButton)))
        tb.addAction(act("保存", self._action_save,
                         style.standardIcon(
                             QStyle.StandardPixmap.SP_DialogSaveButton)))
        tb.addSeparator()
        tb.addAction(act("添加节点", self._action_add_node))

        comp_btn = QToolButton()
        comp_btn.setText("添加元件")
        comp_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        comp_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        comp_menu = QMenu(comp_btn)
        for type_name, text, _prefix in _COMPONENT_ACTIONS:
            item = comp_menu.addAction(text)
            item.triggered.connect(
                lambda _=False, name=type_name: self._action_add_component(name))
        comp_btn.setMenu(comp_menu)
        tb.addWidget(comp_btn)

        tb.addAction(act("删除选中", self._action_delete))
        tb.addAction(act("自动布局", self._canvas.auto_layout))
        tb.addSeparator()
        tb.addAction(act("工质设置", self._action_fluid))
        run_act = act("运行仿真", lambda: self._action_run(),
                      style.standardIcon(QStyle.StandardPixmap.SP_MediaPlay))
        run_font = run_act.font()
        run_font.setBold(True)
        run_act.setFont(run_font)
        tb.addAction(run_act)

    # ------------------------------------------------------------ 菜单/工具栏

    def _build_menus(self) -> None:
        m_file = self.menuBar().addMenu("文件(&F)")
        act_new = m_file.addAction("新建工程(&N)")
        act_new.setShortcut("Ctrl+N")
        act_new.triggered.connect(self._action_new)
        act_open = m_file.addAction("打开工程(&O)…")
        act_open.setShortcut("Ctrl+O")
        act_open.triggered.connect(self._action_open)
        act_save = m_file.addAction("保存工程(&S)")
        act_save.setShortcut("Ctrl+S")
        act_save.triggered.connect(self._action_save)
        act_save_as = m_file.addAction("工程另存为(&A)…")
        act_save_as.setShortcut("Ctrl+Shift+S")
        act_save_as.triggered.connect(self._action_save_as)
        m_file.addSeparator()
        act_exit = m_file.addAction("退出(&X)")
        act_exit.triggered.connect(self.close)

        m_model = self.menuBar().addMenu("建模(&M)")
        act_node = m_model.addAction("添加节点(&D)")
        act_node.setShortcut("Ctrl+D")
        act_node.triggered.connect(self._action_add_node)
        m_model.addSeparator()
        for type_name, text, _prefix in _COMPONENT_ACTIONS:
            act = m_model.addAction(text)
            act.triggered.connect(
                lambda _=False, name=type_name: self._action_add_component(name))

        m_del = m_model.addAction("删除选中对象(&L)")
        m_del.setShortcut("Del")
        m_del.triggered.connect(self._action_delete)
        m_layout = m_model.addAction("自动布局(&A)")
        m_layout.setShortcut("Ctrl+L")
        m_layout.triggered.connect(self._canvas.auto_layout)

        m_run = self.menuBar().addMenu("仿真(&S)")
        act_fluid = m_run.addAction("工质设置…(&F)")
        act_fluid.triggered.connect(self._action_fluid)
        m_run.addSeparator()
        act_solve = m_run.addAction("运行稳态仿真(&R)")
        act_solve.setShortcut("F5")
        act_solve.triggered.connect(self._action_run)

        m_view = self.menuBar().addMenu("视图(&V)")
        for dock in (self._tree_dock, self._prop_dock, self._result_dock):
            m_view.addAction(dock.toggleViewAction())

        m_help = self.menuBar().addMenu("帮助(&H)")
        act_about = m_help.addAction("关于(&A)")
        act_about.triggered.connect(
            lambda: QMessageBox.about(
                self, "关于 FlowTurbine",
                "FlowTurbine 0.1.0\n流体管网/系统仿真桌面软件\n\n"
                "自研节点法求解内核，工质物性由 CoolProp 提供。"))

    # ------------------------------------------------------------ 视图刷新

    def _on_doc_changed(self) -> None:
        """文档变更：重建元件树、更新标题与状态栏。"""
        self._rebuild_tree()
        title = "FlowTurbine"
        if self._doc.path:
            title += f" - {os.path.basename(self._doc.path)}"
        if self._doc.dirty:
            title += " *"
        self.setWindowTitle(title)
        fluid = self._doc.fluid
        self.statusBar().showMessage(
            f"节点 {len(self._doc.network.nodes)} | "
            f"元件 {len(self._doc.network.components)} | "
            f"工质 {fluid.name} @ {fluid.temperature:.1f} K")

    def _rebuild_tree(self) -> None:
        tree = self._tree
        current = tree.currentItem()
        current_data = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        tree.blockSignals(True)
        tree.clear()
        nodes_root = QTreeWidgetItem(["节点", ""])
        comps_root = QTreeWidgetItem(["元件", ""])
        for nid, props in self._doc.network.nodes.items():
            tags = []
            if props.get("pressure") is not None:
                tags.append("P")
            if props.get("inflow") is not None:
                tags.append("Q")
            child = QTreeWidgetItem([nid, "/".join(tags)])
            child.setData(0, Qt.ItemDataRole.UserRole, ("node", nid))
            nodes_root.addChild(child)
        for cid, comp in self._doc.network.components.items():
            child = QTreeWidgetItem([cid, type(comp).__name__])
            child.setData(0, Qt.ItemDataRole.UserRole, ("component", cid))
            comps_root.addChild(child)
        tree.addTopLevelItem(nodes_root)
        tree.addTopLevelItem(comps_root)
        nodes_root.setExpanded(True)
        comps_root.setExpanded(True)
        # 保留重建前的选中对象（按存储的 kind/id 匹配）
        if current_data is not None:
            for i in range(tree.topLevelItemCount()):
                root = tree.topLevelItem(i)
                for j in range(root.childCount()):
                    child = root.child(j)
                    if child.data(0, Qt.ItemDataRole.UserRole) == current_data:
                        tree.setCurrentItem(child)
                        break
        tree.blockSignals(False)

    def _on_tree_selection(self) -> None:
        item = self._tree.currentItem()
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if data is None:
            return
        kind, obj_id = data
        if kind == "node":
            self._property.show_node(obj_id)
        else:
            self._property.show_component(obj_id)
        self._canvas.sync_selection(kind, obj_id)

    def _on_canvas_selection(self, kind: str, obj_id: str) -> None:
        """画布选中 -> 树选中（进而联动属性面板）。"""
        for i in range(self._tree.topLevelItemCount()):
            root = self._tree.topLevelItem(i)
            for j in range(root.childCount()):
                child = root.child(j)
                if child.data(0, Qt.ItemDataRole.UserRole) == (kind, obj_id):
                    self._tree.setCurrentItem(child)
                    return

    def _on_canvas_blank(self) -> None:
        """点击画布空白：取消选中，属性面板回到概览。"""
        self._tree.clearSelection()
        self._property.show_overview()

    # ------------------------------------------------------------ 文件操作

    def _confirm_discard(self) -> bool:
        """有未保存修改时询问用户；返回是否可以继续（丢弃/已保存）。"""
        if not self._doc.dirty:
            return True
        ret = QMessageBox.question(
            self, "未保存的修改", "当前工程有未保存的修改，是否保存？",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel)
        if ret == QMessageBox.StandardButton.Save:
            return self._action_save()
        return ret == QMessageBox.StandardButton.Discard

    def _action_new(self) -> None:
        if not self._confirm_discard():
            return
        self._doc.new_project()
        self._property.show_overview()
        self._results.clear_results()
        self._canvas.set_results(None)

    def _action_open(self) -> None:
        if not self._confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, "打开工程", "", _FILE_FILTER)
        if not path:
            return
        try:
            self._doc.open_project(path)
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：任何失败都弹窗而非崩溃
            QMessageBox.critical(self, "打开失败", str(exc))
            return
        self._property.show_overview()
        self._results.clear_results()
        self._canvas.set_results(None)
        self._canvas.fit_all()

    def _action_save(self) -> bool:
        if self._doc.path is None:
            return self._action_save_as()
        try:
            self._doc.save_project()
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：任何失败都弹窗而非崩溃
            QMessageBox.critical(self, "保存失败", str(exc))
            return False
        return True

    def _action_save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(
            self, "工程另存为", "project.json", _FILE_FILTER)
        if not path:
            return False
        try:
            self._doc.save_project(path)
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：任何失败都弹窗而非崩溃
            QMessageBox.critical(self, "保存失败", str(exc))
            return False
        return True

    # ------------------------------------------------------------ 建模操作

    def _selected_node_id(self) -> str | None:
        item = self._tree.currentItem()
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        return data[1] if data and data[0] == "node" else None

    def _unique_node_id(self, prefix: str = "N") -> str:
        i = 1
        while f"{prefix}-{i:03d}" in self._doc.network.nodes:
            i += 1
        return f"{prefix}-{i:03d}"

    def _unique_component_id(self, prefix: str) -> str:
        i = 1
        while f"{prefix}-{i:03d}" in self._doc.network.components:
            i += 1
        return f"{prefix}-{i:03d}"

    def _action_add_node(self) -> None:
        nid = self._unique_node_id()
        self._doc.network.add_node(nid)
        self._doc.mark_dirty()
        self._property.show_node(nid)

    def _action_add_component(self, type_name: str) -> None:
        cls = COMPONENT_TYPES[type_name]
        prefix = next(p for t, _x, p in _COMPONENT_ACTIONS if t == type_name)
        cid = self._unique_component_id(prefix)
        upstream = (self._selected_node_id()
                    or next(iter(self._doc.network.nodes), None)
                    or self._unique_node_id())
        comp = cls(cid, upstream, self._unique_node_id(),
                   **default_component_params(cls))
        self._doc.network.add_component(comp)
        self._doc.mark_dirty()
        self._property.show_component(cid)

    def _action_delete(self) -> None:
        item = self._tree.currentItem()
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        if data is None:
            return
        kind, obj_id = data
        net = self._doc.network
        if kind == "node":
            if any(c.upstream == obj_id or c.downstream == obj_id
                   for c in net.components.values()):
                QMessageBox.warning(
                    self, "无法删除",
                    f"节点 {obj_id} 仍被元件引用，请先删除相关元件。")
                return
            del net.nodes[obj_id]
        else:
            del net.components[obj_id]
        self._doc.mark_dirty()
        self._property.show_overview()

    # ------------------------------------------------------------ 仿真

    def _action_fluid(self) -> None:
        """工质设置：表单画在属性面板中，面板被关闭时先把它显示出来。"""
        self._prop_dock.show()
        self._prop_dock.raise_()
        self._property.show_fluid()

    def _action_run(self, quiet: bool = False) -> None:
        """运行稳态仿真；quiet=True 时不弹错误对话框（供测试使用）。"""
        try:
            results = SteadySolver(self._doc.network, self._doc.fluid).solve()
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：求解异常弹窗提示
            self._results.clear_results()
            self._canvas.set_results(None)
            self.statusBar().showMessage(f"仿真失败：{exc}")
            if not quiet:
                QMessageBox.critical(self, "仿真失败", str(exc))
            return
        self._results.set_results(results, self._doc.network)
        self._result_dock.show()
        self._result_dock.raise_()
        self._canvas.fit_all()
        # 温度场（尽力而为）：无热边界/环网时按绝热处理——全场温度
        # 等于工质温度（绝热无功流动中总温守恒、静温随流速微降）
        node_t = None
        t0_nodes = {n: float(props["total_temperature"])
                    for n, props in self._doc.network.nodes.items()
                    if props.get("total_temperature") is not None}
        inlet_t = self._doc.fluid.temperature
        if len(t0_nodes) == 1:
            inlet_t = next(iter(t0_nodes.values()))  # 单一总温源：以其为进口总温
        note = ""
        try:
            thermal = ThermalSolver(
                self._doc.network, self._doc.fluid.name,
                inlet_temperature=inlet_t).solve()
            if thermal.converged:
                node_t = thermal.node_temperatures
            else:
                note = "；温度场未收敛，按绝热处理"
        except Exception:  # noqa: BLE001  温度场标注失败不阻断稳态结果
            note = "；无热边界，按绝热处理"
        if node_t is None and not is_gas(self._doc.fluid):
            # 液体绝热：全场温度=工质温度；气体绝热交给 compute_aero
            # 按 T0−动温 计算当地静温（准一维可压缩）
            node_t = {nid: inlet_t for nid in self._doc.network.nodes}
        aero = compute_aero(self._doc.network, results, self._doc.fluid,
                            node_temperatures=node_t)
        self._results.set_aero(aero)
        self._canvas.set_results(results, node_t,
                                 density=self._doc.fluid.density,
                                 aero=aero)
        state = "收敛" if results["converged"] else "未收敛"
        unit = "kg/s" if results.get("compressible") else "m³/s"
        extra = ""
        if results.get("compressible"):
            extra = "（可压缩）"
            if results.get("choked"):
                extra += f"，壅塞孔板: {', '.join(results['choked'])}"
        self.statusBar().showMessage(
            f"仿真{state}{extra}：{results['iterations']} 次迭代，"
            f"残差 {results['residual']:.3g} {unit}" + note)
