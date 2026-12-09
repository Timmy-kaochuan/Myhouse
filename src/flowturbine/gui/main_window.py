"""FlowTurbine 主窗口：工程管理、管网建模、仿真运行与结果查看。"""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QBrush, QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDockWidget,
    QFileDialog,
    QLabel,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QStyle,
    QTabWidget,
    QToolBar,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from flowturbine.core.aero import compute_aero, is_gas
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.solver import ThermalSolver
from flowturbine.core.topology_lint import lint_network
from flowturbine.gui.document import ProjectDocument
from flowturbine.gui.widgets.property_panel import (
    PropertyPanel,
    _param_specs,
    default_component_params,
)
from flowturbine.gui.widgets.result_panel import ResultPanel
from flowturbine.gui.widgets.topology_canvas import TopologyCanvas
from flowturbine.io.project_io import (
    _AUTO_OPTIONAL,
    _PARAM_ALIASES,
    COMPONENT_TYPES,
)

_FILE_FILTER = "FlowTurbine 工程 (*.json)"

# 建模菜单项：类型名 -> (菜单文字, 元件 ID 前缀)
_COMPONENT_ACTIONS = [
    ("Pipe", "添加管道(&P)", "P"),
    ("RibbedChannel", "添加冷却通道(&C)", "RC"),
    ("InternalDuct", "添加内部导管(&D)", "D"),
    ("Valve", "添加阀门(&V)", "V"),
    ("Pump", "添加泵(&U)", "PU"),
    ("Orifice", "添加气膜孔/孔板(&O)", "F"),
    ("Elbow", "添加弯头(&E)", "E"),
    ("Tee", "添加三通(&T)", "T"),
    ("Reducer", "添加变径管(&R)", "R"),
    ("Entrance", "添加入口(&N)", "EN"),
    ("Exit", "添加出口(&X)", "EX"),
    ("FlowSource", "添加流量源(&S)", "FS"),
    ("PressureSource", "添加压力源(&B)", "PS"),
]


class MainWindow(QMainWindow):
    """主窗口：Flowmaster 式停靠布局——中央拓扑画布，左侧模型树、
    右侧属性面板、底部仿真结果，顶部工具栏。"""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("FlowTurbine")
        self.resize(1280, 840)

        self._last_results = None  # 最近一次求解结果（供模型树状态标记）
        self._last_aero = None     # 气动后处理（随结果快照保存）
        self._last_node_t = None   # 温度场（画布节点标注）
        self._comp_clipboard = None  # 元件复制剪贴板（参数+旋转属性）
        self._doc = ProjectDocument(self)
        self._doc.changed.connect(self._on_doc_changed)
        self._doc.meta_changed.connect(self._on_doc_meta_changed)
        self._doc.saved.connect(self._on_doc_saved)
        self._doc.results_loaded.connect(self._restore_results)
        self._doc.results_loaded.connect(self._on_results_loaded_refresh)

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
        self._results.object_selected.connect(self._on_result_row_selected)
        self._results.history_selected.connect(self._on_history_selected)
        self._results.history_delete_requested.connect(
            self._on_history_delete)

        # Flowmaster 式布局：中央画布 + 左模型树 + 右侧属性/结果分页
        self.setCentralWidget(self._canvas)
        self._build_docks()
        self._build_toolbar()

        self._build_menus()
        self._on_doc_changed()

    # ------------------------------------------------------------ 布局构建

    def _build_docks(self) -> None:
        """停靠窗口：左模型树 + 右侧“属性/仿真结果”分页。

        属性表单较长，结果表也需要完整高度，因此二者用外层 QTabWidget
        切换，而不是上下分栏；结果页内部再分当前对象/全部节点/元件。
        """
        self._tree_dock = QDockWidget("模型浏览器", self)
        self._tree_dock.setObjectName("dockModelTree")
        self._tree_dock.setWidget(self._tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea,
                           self._tree_dock)

        self._side_tabs = QTabWidget()
        self._side_tabs.setDocumentMode(True)
        self._side_tabs.addTab(self._property_scroll, "属性")
        self._side_tabs.addTab(self._results, "仿真结果")

        self._side_dock = QDockWidget("属性 / 仿真结果", self)
        self._side_dock.setObjectName("dockSidePanel")
        self._side_dock.setWidget(self._side_tabs)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea,
                           self._side_dock)
        # 兼容旧测试/旧代码的别名：原两个 dock 现在指向同一分页容器
        self._prop_dock = self._side_dock
        self._result_dock = self._side_dock

        features = (QDockWidget.DockWidgetFeature.DockWidgetMovable
                    | QDockWidget.DockWidgetFeature.DockWidgetClosable
                    | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        for dock in (self._tree_dock, self._side_dock):
            dock.setFeatures(features)
        self.resizeDocks([self._tree_dock, self._side_dock], [260, 420],
                         Qt.Orientation.Horizontal)

    def _show_property_tab(self) -> None:
        """切到属性页；侧栏被关闭时重新打开。"""
        self._side_dock.show()
        self._side_dock.raise_()
        self._side_tabs.setCurrentWidget(self._property_scroll)

    def _show_result_tab(self) -> None:
        """切到仿真结果页；侧栏被关闭时重新打开。"""
        self._side_dock.show()
        self._side_dock.raise_()
        self._side_tabs.setCurrentWidget(self._results)

    def _build_toolbar(self) -> None:
        """主工具栏：文件 | 建模 | 仿真（图标取自系统样式）。"""
        tb = QToolBar("主工具栏", self)
        tb.setObjectName("mainToolbar")
        tb.setIconSize(QSize(16, 16))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        tb.setMovable(False)
        self.addToolBar(tb)
        self._toolbar = tb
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

        # 栅格吸附默认开启；开关收进“视图”菜单，不占工具栏
        snap_act = QAction("栅格吸附", self)
        snap_act.setCheckable(True)
        snap_act.setChecked(True)
        snap_act.toggled.connect(self._canvas.set_grid_snap)
        self._snap_action = snap_act
        tb.addAction(act("拓扑校验", self._action_lint,
                         style.standardIcon(
                             QStyle.StandardPixmap.SP_DialogApplyButton)))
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
        m_model.addSection("元件库")
        act_node = m_model.addAction("添加节点(&D)")
        act_node.setShortcut("Ctrl+D")
        act_node.triggered.connect(self._action_add_node)
        for type_name, text, _prefix in _COMPONENT_ACTIONS:
            act = m_model.addAction(text)
            act.triggered.connect(
                lambda _=False, name=type_name: self._action_add_component(name))

        m_model.addSection("元件操作")
        m_del = m_model.addAction("删除选中对象(&L)")
        m_del.setShortcut("Del")
        m_del.triggered.connect(self._action_delete)
        m_copy = m_model.addAction("复制元件(&C)")
        m_copy.setShortcut("Ctrl+C")
        m_copy.triggered.connect(self._action_copy)
        m_paste = m_model.addAction("粘贴元件(&P)")
        m_paste.setShortcut("Ctrl+V")
        m_paste.triggered.connect(self._action_paste)
        m_layout = m_model.addAction("自动布局(&A)")
        m_layout.setShortcut("Ctrl+L")
        m_layout.triggered.connect(self._canvas.auto_layout)

        m_run = self.menuBar().addMenu("仿真(&S)")
        act_fluid = m_run.addAction("工质设置…(&F)")
        act_fluid.triggered.connect(self._action_fluid)
        m_lint = m_run.addAction("拓扑校验(&L)")
        m_lint.setShortcut("Ctrl+K")
        m_lint.triggered.connect(self._action_lint)
        m_export = m_run.addAction("导出结果 CSV(&E)…")
        m_export.setShortcut("Ctrl+E")
        m_export.triggered.connect(self._action_export_csv)
        m_run.addSeparator()
        act_solve = m_run.addAction("运行稳态仿真(&R)")
        act_solve.setShortcut("F5")
        act_solve.triggered.connect(self._action_run)

        m_view = self.menuBar().addMenu("视图(&V)")
        # 工具栏隐藏/显示：隐藏后仍可从本菜单恢复
        toolbar_toggle = self._toolbar.toggleViewAction()
        toolbar_toggle.setText("主工具栏")
        m_view.addAction(toolbar_toggle)
        m_view.addSeparator()
        m_view.addAction(self._tree_dock.toggleViewAction())
        m_view.addAction(self._side_dock.toggleViewAction())
        m_view.addSeparator()
        act_prop = m_view.addAction("属性页")
        act_prop.setShortcut("F6")
        act_prop.triggered.connect(self._show_property_tab)
        act_res = m_view.addAction("仿真结果页")
        act_res.setShortcut("F7")
        act_res.triggered.connect(self._show_result_tab)
        m_view.addSeparator()
        m_view.addAction(self._snap_action)

        m_help = self.menuBar().addMenu("帮助(&H)")
        act_about = m_help.addAction("关于(&A)")
        act_about.triggered.connect(
            lambda: QMessageBox.about(
                self, "关于 FlowTurbine",
                "FlowTurbine 0.1.0\n流体管网/系统仿真桌面软件\n\n"
                "自研节点法求解内核，工质物性由 CoolProp 提供。"))

    # ------------------------------------------------------------ 视图刷新

    def _on_doc_saved(self) -> None:
        """保存完成：仅更新标题 dirty 标记，绝不能清空仿真结果。"""
        self._update_title()
        self.statusBar().showMessage(
            f"已保存到 {self._doc.path}"
            + ("（含仿真结果）" if self._last_results is not None else ""))

    def _update_title(self) -> None:
        title = "FlowTurbine"
        if self._doc.path:
            title += f" - {os.path.basename(self._doc.path)}"
        if self._doc.dirty:
            title += " *"
        self.setWindowTitle(title)

    def _on_doc_changed(self) -> None:
        """文档变更：模型失效，清除旧结果标记，重建元件树。"""
        had_results = self._last_results is not None
        self._last_results = None
        self._last_aero = None
        self._last_node_t = None
        if had_results:
            # 旧结果与新模型不再对应：表格、详情、点击命中一并清空
            self._results.clear_results()
            self._canvas.set_results(None)
        self._rebuild_tree()
        self._update_title()
        fluid = self._doc.fluid
        self.statusBar().showMessage(
            f"节点 {len(self._doc.network.nodes)} | "
            f"元件 {len(self._doc.network.components)} | "
            f"工质 {fluid.name} @ {fluid.temperature:.1f} K")

    def _on_doc_meta_changed(self) -> None:
        """位置/锁定/结果档案变化：仅刷新标题，结果与各视图保持。"""
        self._update_title()

    def _rebuild_tree(self) -> None:
        tree = self._tree
        current = tree.currentItem()
        current_data = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        tree.blockSignals(True)
        tree.clear()

        results = self._last_results
        comps_res = (results or {}).get("components", {})
        choked = set((results or {}).get("choked", []))

        nodes_root = QTreeWidgetItem(["节点", ""])
        for nid, props in self._doc.network.nodes.items():
            tags = []
            if props.get("pressure") is not None:
                tags.append("P")
            if props.get("total_pressure") is not None:
                tags.append("P0")
            if props.get("inflow") is not None:
                tags.append("Q")
            if props.get("locked"):
                tags.append("锁")
            child = QTreeWidgetItem([nid, "/".join(tags)])
            child.setData(0, Qt.ItemDataRole.UserRole, ("node", nid))
            nodes_root.addChild(child)

        comps_root = QTreeWidgetItem(["元件", ""])
        groups: dict[str, list] = {}
        for cid, comp in self._doc.network.components.items():
            groups.setdefault(type(comp).__name__, []).append(cid)
        for type_name, cids in groups.items():
            header = QTreeWidgetItem(
                [f"{type_name} ({len(cids)})", ""])
            header.setFirstColumnSpanned(True)
            comps_root.addChild(header)
            for cid in cids:
                marks, brush = self._comp_marks(
                    cid, self._doc.network.components[cid],
                    comps_res, choked)
                child = QTreeWidgetItem([cid + marks, type_name])
                child.setData(0, Qt.ItemDataRole.UserRole,
                              ("component", cid))
                if brush is not None:
                    child.setForeground(0, brush)
                header.addChild(child)
        tree.addTopLevelItem(nodes_root)
        tree.addTopLevelItem(comps_root)
        nodes_root.setExpanded(True)
        comps_root.setExpanded(True)
        # 保留重建前的选中对象（按存储的 kind/id 匹配）
        if current_data is not None:
            match = self._find_tree_item(current_data)
            if match is not None:
                tree.setCurrentItem(match)
        tree.blockSignals(False)

    @staticmethod
    def _comp_marks(cid: str, comp, comps_res: dict, choked: set):
        """模型树元件状态标记：倒灌（红）/壅塞（橙）/占位几何（琥珀）。"""
        info = comps_res.get(cid, {})
        q = info.get("flow_rate")
        if q is not None and q < 0:
            return " ⇄倒灌", QBrush(QColor("#DC2626"))
        if cid in choked:
            return " ⚠壅塞", QBrush(QColor("#EA580C"))
        if (type(comp).__name__ == "RibbedChannel"
                and getattr(comp, "hydraulic_diameter", None) == 1.0
                and getattr(comp, "area", None) == 1.0):
            return " ⚠占位", QBrush(QColor("#D97706"))
        return "", None

    def _find_tree_item(self, data):
        """按 (kind, id) 递归查找树节点（分组头下钻两层以上）。"""
        stack = [self._tree.topLevelItem(i)
                 for i in range(self._tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.data(0, Qt.ItemDataRole.UserRole) == data:
                return item
            stack.extend(item.child(i)
                         for i in range(item.childCount()))
        return None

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
        self._results.show_object(kind, obj_id)
        self._canvas.sync_selection(kind, obj_id)

    def _on_result_row_selected(self, kind: str, obj_id: str) -> None:
        """总表点击行 -> 跳转并选中对应对象（保留总表当前页）。"""
        self._jump_to(kind, obj_id, focus=False)

    def _on_canvas_selection(self, kind: str, obj_id: str) -> None:
        """画布选中 -> 树选中（进而联动属性面板）。"""
        item = self._find_tree_item((kind, obj_id))
        if item is not None:
            self._tree.setCurrentItem(item)

    def _on_canvas_blank(self) -> None:
        """点击画布空白：取消选中，属性面板回到概览。"""
        self._tree.clearSelection()
        self._property.show_overview()
        self._results.show_object(None, None)

    # ------------------------------------------------------------ 文件操作

    def _confirm_discard(self) -> bool:
        """有未保存修改时询问用户；返回是否可以继续（丢弃/已保存）。"""
        # 输入框里尚未生效的内容也是修改：先尝试提交，
        # 否则新建/打开工程会把这些输入静默丢弃。
        if not self._commit_property_edits():
            return False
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
        self._refresh_history_combo()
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
        # 结果清理/恢复由 doc.changed 与 doc.results_loaded 负责；
        # 此处不能再无条件 clear_results，否则会抹掉刚载入的快照。
        self._results.show_object(None, None)
        self._canvas.fit_all()

    def _commit_property_edits(self) -> bool:
        """保存/求解前自动提交属性页尚未生效的输入。

        兜底路径：正常情况下修改在输入完成时即已自动保存（无需按钮）；
        此处处理校验失败后遗留的未生效输入，避免界面上能看到值而
        JSON 中仍是旧值（如 null）。
        """
        if not self._property.has_pending_changes():
            return True
        if self._property.apply_pending():
            self.statusBar().showMessage(
                "已提交属性面板中尚未生效的修改。", 4000)
            return True
        return False

    def _action_save(self) -> bool:
        if not self._commit_property_edits():
            return False
        if self._doc.path is None:
            return self._action_save_as()
        try:
            self._doc.save_project(results=self._result_snapshot(),
                                   results_history=self._doc.results_history)
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：任何失败都弹窗而非崩溃
            QMessageBox.critical(self, "保存失败", str(exc))
            return False
        return True

    def _action_save_as(self) -> bool:
        if not self._commit_property_edits():
            return False
        path, _ = QFileDialog.getSaveFileName(
            self, "工程另存为", "project.json", _FILE_FILTER)
        if not path:
            return False
        try:
            self._doc.save_project(path, results=self._result_snapshot(),
                                   results_history=self._doc.results_history)
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：任何失败都弹窗而非崩溃
            QMessageBox.critical(self, "保存失败", str(exc))
            return False
        return True

    # ------------------------------------------------------------ 结果快照

    def _result_snapshot(self) -> dict | None:
        """当前结果的可序列化快照；未求解/已失效时返回 None。"""
        if self._last_results is None:
            return None
        return {
            "hydro": self._last_results,
            "aero": self._last_aero,
            "node_temperatures": self._last_node_t,
        }

    def _restore_results(self, snapshot: dict) -> None:
        """打开工程后恢复随文件保存的结果（不重新求解）。

        仅恢复仍存在于当前拓扑中的对象，避免旧文件缺项导致表格异常；
        结果页显示“已从工程文件恢复”，模型树同步倒灌/壅塞标记。
        """
        hydro = snapshot.get("hydro")
        if not isinstance(hydro, dict):
            return
        net = self._doc.network
        # 过滤已不存在的节点/元件，保持数据与当前网络一致
        hydro = dict(hydro)
        hydro["node_pressures"] = {
            n: p for n, p in hydro.get("node_pressures", {}).items()
            if n in net.nodes}
        hydro["components"] = {
            c: info for c, info in hydro.get("components", {}).items()
            if c in net.components}
        aero = snapshot.get("aero")
        node_t = snapshot.get("node_temperatures")
        self._last_results = hydro
        self._last_aero = aero
        self._last_node_t = node_t if isinstance(node_t, dict) else None
        self._results.set_aero(aero)
        self._results.set_results(hydro, net, restored=True)
        self._canvas.set_results(hydro, self._last_node_t,
                                 density=self._doc.fluid.density, aero=aero)
        self._rebuild_tree()
        self._show_result_tab()
        self.statusBar().showMessage(
            "已从工程文件恢复上次仿真结果（修改模型后需重新求解）。", 8000)

    # ------------------------------------------------------------ 结果档案

    def _on_results_loaded_refresh(self, _snapshot) -> None:
        """打开工程附带结果：同步历史下拉框并选中当前显示的条目。"""
        self._refresh_history_combo(match_active=True)

    def _refresh_history_combo(self, select_last: bool = False,
                               match_active: bool = False) -> None:
        """按当前结果档案刷新下拉框。

        select_last：选中最新一条（求解后）。match_active：选中与当前
        显示快照相同的条目（打开工程后）；两者均不发切换请求。
        """
        hist = self._doc.results_history
        entries = [(e["name"], f"保存时间：{e['time']}") for e in hist]
        select = -1
        if select_last and hist:
            select = len(hist) - 1
        elif match_active and self._doc.saved_results is not None:
            for i, e in enumerate(hist):
                if e["results"] == self._doc.saved_results:
                    select = i
                    break
        self._results.set_history(entries, select_index=select)

    def _on_history_selected(self, index: int) -> None:
        """下拉框选择历史结果：切换显示该次计算的快照。"""
        if not (0 <= index < len(self._doc.results_history)):
            return
        entry = self._doc.results_history[index]
        self._restore_results(entry["results"])
        # 恢复过程不发 combo 信号：回选保持下拉框显示当前条目
        combo = self._results._history_combo
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)
        self.statusBar().showMessage(
            f"已切换到保存的结果 {entry['name']}"
            "（对应保存时的模型参数，可能与当前模型不同）。", 8000)

    def _on_history_delete(self, index: int) -> None:
        """删除按钮：确认后从结果档案中移除该条（保存后持久化）。"""
        if not (0 <= index < len(self._doc.results_history)):
            return
        name = self._doc.results_history[index]["name"]
        ret = QMessageBox.question(
            self, "删除结果", f"删除保存的结果“{name}”？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        self._doc.delete_history_entry(index)
        self._refresh_history_combo()
        self.statusBar().showMessage(f"已删除保存的结果 {name}。")

    # ------------------------------------------------------------ 建模操作

    def _selected_node_id(self) -> str | None:
        item = self._tree.currentItem()
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        return data[1] if data and data[0] == "node" else None

    def _selected_component_id(self) -> str | None:
        item = self._tree.currentItem()
        data = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        return data[1] if data and data[0] == "component" else None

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
        self._show_property_tab()
        self._property.show_node(nid)

    def _action_add_component(self, type_name: str) -> None:
        cls = COMPONENT_TYPES[type_name]
        prefix = next(p for t, _x, p in _COMPONENT_ACTIONS if t == type_name)
        cid = self._unique_component_id(prefix)
        upstream = (self._selected_node_id()
                    or next(iter(self._doc.network.nodes), None)
                    or self._unique_node_id())
        if getattr(cls, "single_port", False):
            # 源元件（单端口）：挂在选中节点（或首个节点）上，无下游
            comp = cls(cid, upstream, **default_component_params(cls))
        else:
            comp = cls(cid, upstream, self._unique_node_id(),
                       **default_component_params(cls))
        self._doc.network.add_component(comp)
        self._doc.mark_dirty()
        self._show_property_tab()
        self._property.show_component(cid)

    def _action_copy(self) -> None:
        """复制选中元件：构造参数 + 旋转属性存入应用内剪贴板。"""
        cid = self._selected_component_id()
        if cid is None:
            self.statusBar().showMessage("请先在树或画布中选中一个元件再复制。")
            return
        comp = self._doc.network.components[cid]
        cls = type(comp)
        aliases = _PARAM_ALIASES.get(cls.__name__, {})
        params = {}
        for name, _default, _annotation in _param_specs(cls):
            attr = aliases.get(name, name)
            if hasattr(comp, attr):
                params[name] = getattr(comp, attr)
        rotation = {k: getattr(comp, k) for k in
                    ("r_in", "r_out", "coriolis_k")
                    if getattr(comp, k, None) is not None}
        explicit = {}
        for name, flag in _AUTO_OPTIONAL.items():
            if name in params and hasattr(comp, flag):
                explicit[name] = bool(getattr(comp, flag))
                if not explicit[name]:
                    # 自动值不复制成硬编码：粘贴后按新元件几何重算
                    params[name] = None
        self._comp_clipboard = {"type_name": cls.__name__,
                                "params": params, "rotation": rotation,
                                "explicit": explicit,
                                "upstream": comp.upstream}
        self.statusBar().showMessage(
            f"已复制 {cls.__name__} {cid}：选中目标节点后粘贴（Ctrl+V）"
            "可连续应用相同参数。")

    def _action_paste(self) -> None:
        """粘贴元件：以当前选中节点为上游（未选中则用原元件上游），
        下游自动新建节点；连续粘贴即批量应用相同参数。"""
        if self._comp_clipboard is None:
            self.statusBar().showMessage("剪贴板为空：请先复制一个元件（Ctrl+C）。")
            return
        clip = self._comp_clipboard
        cls = COMPONENT_TYPES[clip["type_name"]]
        prefix = next((p for t, _x, p in _COMPONENT_ACTIONS
                       if t == clip["type_name"]), "X")
        cid = self._unique_component_id(prefix)
        upstream = (self._selected_node_id() or clip["upstream"]
                    or next(iter(self._doc.network.nodes), None))
        if upstream not in self._doc.network.nodes:
            upstream = self._unique_node_id()
        try:
            if getattr(cls, "single_port", False):
                comp = cls(cid, upstream, **clip["params"])
            else:
                comp = cls(cid, upstream, self._unique_node_id(),
                           **clip["params"])
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "粘贴失败", str(exc))
            return
        for key, value in clip["rotation"].items():
            setattr(comp, key, value)
        for name, is_explicit in clip.get("explicit", {}).items():
            flag = _AUTO_OPTIONAL.get(name)
            if flag and hasattr(comp, flag):
                setattr(comp, flag, is_explicit)
        self._doc.network.add_component(comp)
        self._doc.mark_dirty()
        self._show_property_tab()
        self._property.show_component(cid)
        self._on_canvas_selection("component", cid)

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
        """工质设置：表单画在属性页中，自动切到该页。"""
        self._show_property_tab()
        self._property.show_fluid()

    def _action_lint(self) -> None:
        """拓扑校验：悬空节点/死腔/边界冲突/占位几何等，双击跳转。"""
        issues = lint_network(self._doc.network)
        dlg = QDialog(self)
        dlg.setWindowTitle("拓扑校验")
        layout = QVBoxLayout(dlg)
        if issues:
            layout.addWidget(QLabel(
                f"发现 {len(issues)} 个问题（双击条目跳转到对象）："))
        else:
            layout.addWidget(QLabel("校验通过：未发现问题。"))
        lst = QListWidget()
        lst.setMinimumSize(560, 320)
        for issue in issues:
            icon = "⛔" if issue["level"] == "error" else "⚠"
            lst.addItem(f"{icon} [{issue['kind']}] {issue['message']}")
            lst.item(lst.count() - 1).setData(
                Qt.ItemDataRole.UserRole, issue["target"])
        lst.itemDoubleClicked.connect(
            lambda item: self._jump_to(
                item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(lst)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        dlg.exec()

    def _jump_to(self, target, obj_id: str | None = None,
                 focus: bool = True) -> None:
        """跳转到目标对象：树/画布/属性/结果详情同步选中。

        支持两种调用：_jump_to("N-001")（自动判别类型，校验对话框用）
        或 _jump_to("component", "P-001", focus=False)（结果总表行
        点击用，focus=False 时不把总表页切走）。
        """
        if obj_id is None:
            if target is None:
                return
            obj_id = target
            kind = ("node" if obj_id in self._doc.network.nodes
                    else "component")
        else:
            kind = target
        item = self._find_tree_item((kind, obj_id))
        if item is not None:
            # 阻断树信号：下方已显式刷新属性/详情，避免递归联动把
            # 用户正在浏览的“全部节点/元件”页强行切到“当前对象”
            self._tree.blockSignals(True)
            self._tree.setCurrentItem(item)
            self._tree.blockSignals(False)
        if focus:
            # 校验问题跳转：直接展示可编辑的属性页；结果总表行点击
            # (focus=False) 则留在结果页连续巡检。
            self._show_property_tab()
        if kind == "node":
            self._property.show_node(obj_id)
        else:
            self._property.show_component(obj_id)
        self._results.show_object(kind, obj_id, focus=focus)
        self._canvas.sync_selection(kind, obj_id)

    def _action_export_csv(self) -> None:
        """导出仿真结果 CSV；未求解时弹窗提示（此前仅状态栏小字易被忽略）。"""
        if self._last_results is None:
            QMessageBox.information(
                self, "导出结果",
                "暂无可导出的仿真结果，请先运行仿真。\n"
                "注意：修改模型或拖动节点后旧结果会失效，需重新求解。")
            return
        path = self._results.export_csv()
        if path:
            self.statusBar().showMessage(f"结果已导出：{path}")

    def _action_run(self, quiet: bool = False) -> None:
        """运行稳态仿真；quiet=True 时不弹错误对话框（供测试使用）。"""
        if not self._commit_property_edits():
            return
        try:
            results = SteadySolver(self._doc.network, self._doc.fluid).solve()
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：求解异常弹窗提示
            self._results.clear_results()
            self._canvas.set_results(None)
            self.statusBar().showMessage(f"仿真失败：{exc}")
            if not quiet:
                QMessageBox.critical(self, "仿真失败", str(exc))
            return
        self._show_result_tab()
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
        element_t = None
        thermal_passes = None
        try:
            thermal = ThermalSolver(
                self._doc.network, self._doc.fluid.name,
                inlet_temperature=inlet_t).solve()
            if thermal.converged:
                # 显示热-水力交替迭代收敛后的最终流场，而不是换热前的
                # 初始流场（强换热时孔板流量可差几个百分点）。否则用户
                # 再点一次仿真只是借热启动看到另一版初值，易误以为
                # “多算一次精度更高”。
                results = thermal.hydraulic
                thermal_passes = thermal.outer_iterations
                node_t = thermal.node_temperatures
                # 元件级进出口温度（沿流向、含换热温升、倒灌方向正确）
                element_t = {cid: (row["t_in"], row["t_out"])
                             for cid, row in thermal.components.items()
                             if "t_in" in row}
            else:
                note = "；温度场未收敛，按绝热处理"
        except Exception:  # noqa: BLE001  温度场标注失败不阻断稳态结果
            note = "；无热边界，按绝热处理"
        if node_t is None and not is_gas(self._doc.fluid):
            # 液体绝热：全场温度=工质温度；气体绝热交给 compute_aero
            # 按 T0−动温 计算当地静温（准一维可压缩）
            node_t = {nid: inlet_t for nid in self._doc.network.nodes}
        aero = compute_aero(self._doc.network, results, self._doc.fluid,
                            node_temperatures=node_t,
                            element_temperatures=element_t)
        # 先挂气动量再渲染：set_results 一次性填全节点/元件表
        # （此前顺序颠倒，首跑总压/总温/马赫列全为空）
        self._results.set_aero(aero)
        self._results.set_results(results, self._doc.network)
        self._canvas.set_results(results, node_t,
                                 density=self._doc.fluid.density,
                                 aero=aero)
        self._last_results = results  # 供模型树状态标记（倒灌/壅塞）
        self._last_aero = aero
        self._last_node_t = node_t
        self._rebuild_tree()
        state = "收敛" if results["converged"] else "未收敛"
        unit = "kg/s" if results.get("compressible") else "m³/s"
        extra = ""
        if results.get("compressible"):
            extra = "（可压缩）"
            if results.get("choked"):
                extra += f"，壅塞孔板: {', '.join(results['choked'])}"
        if thermal_passes is not None:
            extra += f"，热耦合 {thermal_passes} 轮"
        self.statusBar().showMessage(
            f"仿真{state}{extra}：{results['iterations']} 次牛顿迭代，"
            f"残差 {results['residual']:.3g} {unit}" + note)
        # 结果档案：本次计算快照自动存档（相同结果去重），随工程保存
        self._doc.add_history_entry(self._result_snapshot())
        self._refresh_history_combo(select_last=True)
