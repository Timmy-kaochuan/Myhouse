"""结果面板：当前对象详情 + 节点/元件总表 + CSV 导出。

布局位于右侧属性面板下方：选中节点/元件时“当前对象”页同步显示
该对象的气动结果；“全部节点/全部元件”页保留全网对比与导出能力。
"""

import csv

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from flowturbine.gui.units import k_to_c, pa_to_bar

_REVERSE_FLOW = QBrush(QColor("#DC2626"))  # 倒灌（负流量）提示色

_NODE_HEADERS = ["节点", "静压 [bar]", "总压 [bar]", "静温 [℃]", "总温 [℃]"]
_COMP_HEADERS = ["元件", "类型", "流量 [m³/s]", "质量流量 [kg/s]",
                 "流速 [m/s]", "Ma", "静压降 [bar]", "离心增压 [bar]",
                 "总压降 [bar]", "静温入 [℃]", "静温出 [℃]",
                 "总温入 [℃]", "总温出 [℃]"]


def _fmt(value) -> str:
    return "" if value is None else f"{value:.5g}"


class ResultPanel(QWidget):
    """仿真结果视图：状态行 + 当前对象详情 + 两个全网总表。"""

    # 总表中点击某行：(kind, object_id)，主窗口据此联动模型树/画布
    object_selected = Signal(str, str)
    # 历史结果下拉框切换/删除请求，主窗口据此切换显示或删除档案条目
    history_selected = Signal(int)
    history_delete_requested = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self._status = QLabel("尚未运行仿真。通过“仿真 → 运行稳态仿真”计算。")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        # 历史结果条：随工程自动保存的各次计算结果，可切换查看与删除
        bar = QWidget()
        h = QHBoxLayout(bar)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(QLabel("保存的结果"))
        self._history_combo = QComboBox()
        self._history_combo.setEnabled(False)
        self._history_combo.currentIndexChanged.connect(
            self.history_selected.emit)
        self._history_combo.setToolTip(
            "随工程自动保存的各次计算结果；选择即可查看。\n"
            "各条目对应保存时的模型参数，可能与当前模型不同。")
        h.addWidget(self._history_combo, 1)
        self._history_delete_btn = QPushButton("删除当前")
        self._history_delete_btn.setEnabled(False)
        self._history_delete_btn.setToolTip("删除当前选中的保存结果")
        self._history_delete_btn.clicked.connect(self._on_delete_clicked)
        h.addWidget(self._history_delete_btn)
        layout.addWidget(bar)

        self._results_data: dict | None = None
        self._network = None
        self._aero: dict | None = None
        self._detail_kind: str | None = None
        self._detail_id: str | None = None

        self._tabs = QTabWidget()
        self._detail_table = self._make_table(["参数", "数值"])
        self._detail_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        self._detail_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        self._detail_table.itemClicked.connect(self._on_detail_clicked)

        self._node_table = self._make_table(_NODE_HEADERS)
        self._comp_table = self._make_table(_COMP_HEADERS)
        self._node_table.cellClicked.connect(
            lambda row, _col: self._emit_row_selection("node", row))
        self._comp_table.cellClicked.connect(
            lambda row, _col: self._emit_row_selection("component", row))

        self._tabs.addTab(self._detail_table, "当前对象")
        self._tabs.addTab(self._node_table, "全部节点")
        self._tabs.addTab(self._comp_table, "全部元件")
        layout.addWidget(self._tabs)
        self._render_detail_placeholder()

    @staticmethod
    def _make_table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        return table

    # ------------------------------------------------------------ 当前对象

    def show_object(self, kind: str | None, obj_id: str | None,
                    focus: bool = True) -> None:
        """显示选中节点/元件的结果；kind=None 时回到未选中提示。

        focus=True 切到“当前对象”页（树/画布选中）；从总表跳来时
        focus=False，保留用户正在浏览的总表页。
        """
        self._detail_kind, self._detail_id = kind, obj_id
        if focus:
            self._tabs.setCurrentIndex(0)
        self._render_detail()

    def _render_detail_placeholder(self, text: str = "在模型树或画布中选择对象") -> None:
        self._detail_table.setRowCount(1)
        item = QTableWidgetItem(text)
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self._detail_table.setItem(0, 0, item)
        self._detail_table.setSpan(0, 0, 1, 2)

    def _render_detail(self) -> None:
        kind, oid = self._detail_kind, self._detail_id
        if kind is None or oid is None:
            self._render_detail_placeholder()
            return
        if self._results_data is None:
            self._render_detail_placeholder(
                f"{kind} {oid}：尚无结果，请先运行仿真")
            return

        rows: list[tuple[str, object, bool]] = []  # (指标名, 值, 是否倒灌)
        aero = self._aero or {}
        if kind == "node":
            info = self._results_data.get("node_pressures", {}).get(oid)
            if info is None:
                self._render_detail_placeholder(f"节点 {oid} 不在结果中")
                return
            ai = aero.get("nodes", {}).get(oid, {})
            rows = [
                ("静压 [bar]", pa_to_bar(info), False),
                ("总压 P0 [bar]", pa_to_bar(ai.get("P0")), False),
                ("静温 T [℃]", k_to_c(ai.get("T_s")), False),
                ("总温 T0 [℃]", k_to_c(ai.get("T0")), False),
            ]
        else:
            info = self._results_data.get("components", {}).get(oid)
            if info is None:
                self._render_detail_placeholder(f"元件 {oid} 不在结果中")
                return
            ai = aero.get("components", {}).get(oid, {})
            comp = (self._network.components.get(oid)
                    if self._network is not None else None)
            type_name = type(comp).__name__ if comp is not None else ""
            q = info.get("flow_rate")
            rows = [
                ("类型", type_name, False),
                ("流量 Q [m³/s]", q, q is not None and q < 0),
                ("质量流量 [kg/s]", info.get("mass_flow"),
                 (info.get("mass_flow") or 0) < 0),
                ("流速 [m/s]", info.get("velocity"), False),
                ("马赫数 Ma", ai.get("Ma"), False),
                ("静压降 [bar]", pa_to_bar(info.get("pressure_drop")), False),
                ("离心增压 [bar]", pa_to_bar(info.get("dp_rotation", 0.0)), False),
                ("总压降 [bar]", pa_to_bar(ai.get("dp0")), False),
                ("静温入口 [℃]", k_to_c(ai.get("T_in")), False),
                ("静温出口 [℃]", k_to_c(ai.get("T_out")), False),
                ("总温入口 [℃]", k_to_c(ai.get("T0_in")), False),
                ("总温出口 [℃]", k_to_c(ai.get("T0_out")), False),
            ]

        self._detail_table.clearSpans()
        self._detail_table.setRowCount(len(rows) + 1)
        title = QTableWidgetItem(
            f"{'节点' if kind == 'node' else '元件'} {oid}")
        title.setForeground(QBrush(QColor("#1D4ED8")))
        f = title.font()
        f.setBold(True)
        title.setFont(f)
        title.setFlags(title.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self._detail_table.setItem(0, 0, title)
        self._detail_table.setSpan(0, 0, 1, 2)
        for r, (name, value, reverse) in enumerate(rows, start=1):
            name_item = QTableWidgetItem(name)
            name_item.setFlags(name_item.flags()
                               & ~Qt.ItemFlag.ItemIsSelectable)
            value_text = _fmt(value) if not isinstance(value, str) else value
            value_item = QTableWidgetItem(value_text)
            if reverse:
                value_item.setForeground(_REVERSE_FLOW)
            self._detail_table.setItem(r, 0, name_item)
            self._detail_table.setItem(r, 1, value_item)

    def _on_detail_clicked(self, _item) -> None:
        """详情表仅展示，不触发跳转（保留接口便于后续扩展）。"""

    def _emit_row_selection(self, kind: str, row: int) -> None:
        """总表行点击 -> 取该行首列 ID -> 通知主窗口联动。"""
        table = self._node_table if kind == "node" else self._comp_table
        item = table.item(row, 0)
        if item is None:
            return
        self.object_selected.emit(kind, item.text())

    # ------------------------------------------------------------ 数据渲染

    def clear_results(self) -> None:
        """清空结果：数据表、缓存与详情一并重置，避免旧行仍可点击。"""
        self._results_data = None
        self._aero = None
        self._node_table.setRowCount(0)
        self._comp_table.setRowCount(0)
        self._status.setText("模型已修改，结果已失效。请重新运行仿真。")
        self._render_detail_placeholder(
            "模型已修改，旧结果已失效；请重新运行仿真")

    def set_results(self, results: dict, network,
                    restored: bool = False) -> None:
        """填充求解结果。network 用于显示元件类型名。气动参数由
        set_aero 单独填充（节点/元件的总温总压静温静压）。
        restored=True 表示数据来自工程文件快照而非本次求解。"""
        self._results_data = results
        self._network = network
        state = "收敛" if results.get("converged") else "未收敛"
        prefix = "已从工程文件恢复上次结果" if restored else "稳态求解"
        unit = "" if restored else (
            " kg/s" if results.get("compressible") else " m³/s")
        self._status.setText(
            f"{prefix}：{state}，迭代 {results.get('iterations', '-')} 次，"
            f"最大节点残差 {results.get('residual', 0.0):.3g}{unit}"
            + (f"，外层松弛 {results.get('outer_passes', 1)} 轮"
               if results.get("outer_passes", 1) > 1 else ""))

        node_ps = results.get("node_pressures", {})
        self._node_table.setRowCount(len(node_ps))
        aero_n = (self._aero or {}).get("nodes", {})
        for row, (nid, p) in enumerate(node_ps.items()):
            self._node_table.setItem(row, 0, QTableWidgetItem(nid))
            self._node_table.setItem(row, 1,
                                     QTableWidgetItem(_fmt(pa_to_bar(p))))
            ai = aero_n.get(nid, {})
            self._node_table.setItem(
                row, 2, QTableWidgetItem(_fmt(pa_to_bar(ai.get("P0")))))
            self._node_table.setItem(
                row, 3, QTableWidgetItem(_fmt(k_to_c(ai.get("T_s")))))
            self._node_table.setItem(
                row, 4, QTableWidgetItem(_fmt(k_to_c(ai.get("T0")))))

        comps = results.get("components", {})
        self._comp_table.setRowCount(len(comps))
        aero_c = (self._aero or {}).get("components", {})
        for row, (cid, info) in enumerate(comps.items()):
            comp = network.components.get(cid)
            type_name = type(comp).__name__ if comp is not None else ""
            ai = aero_c.get(cid, {})
            self._comp_table.setItem(row, 0, QTableWidgetItem(cid))
            self._comp_table.setItem(row, 1, QTableWidgetItem(type_name))
            q = info.get("flow_rate")
            flow_item = QTableWidgetItem(_fmt(q))
            if q is not None and q < 0:
                flow_item.setText(_fmt(q) + "（倒灌）")  # 实际流向与建模方向相反
                flow_item.setForeground(_REVERSE_FLOW)
            self._comp_table.setItem(row, 2, flow_item)
            m_item = QTableWidgetItem(_fmt(info.get("mass_flow")))
            if (info.get("mass_flow") or 0.0) < 0:
                m_item.setForeground(_REVERSE_FLOW)
            self._comp_table.setItem(row, 3, m_item)
            self._comp_table.setItem(row, 4, QTableWidgetItem(_fmt(info.get("velocity"))))
            self._comp_table.setItem(row, 5, QTableWidgetItem(_fmt(ai.get("Ma"))))
            self._comp_table.setItem(
                row, 6,
                QTableWidgetItem(_fmt(pa_to_bar(info.get("pressure_drop")))))
            self._comp_table.setItem(
                row, 7,
                QTableWidgetItem(_fmt(pa_to_bar(info.get("dp_rotation", 0.0)))))
            self._comp_table.setItem(
                row, 8, QTableWidgetItem(_fmt(pa_to_bar(ai.get("dp0")))))
            self._comp_table.setItem(
                row, 9, QTableWidgetItem(_fmt(k_to_c(ai.get("T_in")))))
            self._comp_table.setItem(
                row, 10, QTableWidgetItem(_fmt(k_to_c(ai.get("T_out")))))
            self._comp_table.setItem(
                row, 11, QTableWidgetItem(_fmt(k_to_c(ai.get("T0_in")))))
            self._comp_table.setItem(
                row, 12, QTableWidgetItem(_fmt(k_to_c(ai.get("T0_out")))))
        # 重新求解后详情页同步刷新（保持当前选中对象）
        self._render_detail()

    def set_aero(self, aero: dict | None) -> None:
        """挂载气动量后处理结果（compute_aero 输出），下次 set_results 使用。"""
        self._aero = aero

    # ------------------------------------------------------------ 历史结果

    def set_history(self, entries: list[tuple[str, str]],
                    select_index: int = -1) -> None:
        """刷新历史结果下拉框（程序化刷新期间不发切换信号）。

        entries 为 [(显示文本, 提示文本)]；select_index>=0 时同步
        选中对应条目（不发切换请求，显示由调用方负责）。
        """
        combo = self._history_combo
        combo.blockSignals(True)
        combo.clear()
        for text, tip in entries:
            combo.addItem(text)
            combo.setItemData(combo.count() - 1, tip,
                              Qt.ItemDataRole.ToolTipRole)
        has = bool(entries)
        combo.setEnabled(has)
        self._history_delete_btn.setEnabled(has)
        if 0 <= select_index < combo.count():
            combo.setCurrentIndex(select_index)
        combo.blockSignals(False)

    def _on_delete_clicked(self) -> None:
        if self._history_combo.isEnabled() and self._history_combo.count():
            self.history_delete_requested.emit(
                self._history_combo.currentIndex())

    def export_csv(self, path: str | None = None) -> str | None:
        """导出全网结果为 CSV（节点 + 元件两段，UTF-8 BOM 兼容 Excel）。

        path=None 弹保存对话框；返回写入路径（取消则 None）。
        """
        if self._node_table.rowCount() == 0:
            return None
        if path is None:
            path, _ = QFileDialog.getSaveFileName(
                self, "导出结果 CSV", "results.csv", "CSV (*.csv)")
            if not path:
                return None
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            for table, title in ((self._node_table, "节点气动参数"),
                                 (self._comp_table, "元件气动参数")):
                writer.writerow([f"# {title}"])
                writer.writerow([table.horizontalHeaderItem(c).text()
                                 for c in range(table.columnCount())])
                for r in range(table.rowCount()):
                    writer.writerow([
                        table.item(r, c).text() if table.item(r, c) else ""
                        for c in range(table.columnCount())])
                writer.writerow([])
        return path
