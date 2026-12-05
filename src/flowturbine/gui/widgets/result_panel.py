"""结果面板：稳态求解结果的表格展示（节点压力 + 元件结果）+ CSV 导出。"""

import csv

from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

_REVERSE_FLOW = QBrush(QColor("#DC2626"))  # 倒灌（负流量）提示色


def _fmt(value) -> str:
    return "" if value is None else f"{value:.5g}"


class ResultPanel(QWidget):
    """仿真结果视图：状态行 + 两个结果表。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self._status = QLabel("尚未运行仿真。通过“仿真 → 运行稳态仿真”计算。")
        self._status.setWordWrap(True)
        layout.addWidget(self._status)

        self._tabs = QTabWidget()
        self._node_table = self._make_table(
            ["节点", "静压 [Pa]", "总压 [Pa]", "静温 [K]", "总温 [K]"])
        self._comp_table = self._make_table(
            ["元件", "类型", "流量 [m³/s]", "质量流量 [kg/s]", "流速 [m/s]",
             "Ma", "静压降 [Pa]", "离心增压 [Pa]", "总压降 [Pa]",
             "静温入 [K]", "静温出 [K]", "总温入 [K]", "总温出 [K]"])
        self._tabs.addTab(self._node_table, "节点气动参数")
        self._tabs.addTab(self._comp_table, "元件气动参数")
        self._aero = None
        layout.addWidget(self._tabs)

    @staticmethod
    def _make_table(headers: list[str]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        return table

    def clear_results(self) -> None:
        """清空结果表（模型变更后旧结果失效）。"""
        self._node_table.setRowCount(0)
        self._comp_table.setRowCount(0)
        self._status.setText("模型已修改，结果已失效。请重新运行仿真。")

    def set_results(self, results: dict, network) -> None:
        """填充求解结果。network 用于显示元件类型名。气动参数由
        set_aero 单独填充（节点/元件的总温总压静温静压）。"""
        state = "收敛" if results.get("converged") else "未收敛"
        self._status.setText(
            f"稳态求解{state}：迭代 {results.get('iterations', '-')} 次，"
            f"最大节点残差 {results.get('residual', 0.0):.3g} m³/s"
            + (f"，外层松弛 {results.get('outer_passes', 1)} 轮"
               if results.get("outer_passes", 1) > 1 else ""))

        node_ps = results.get("node_pressures", {})
        self._node_table.setRowCount(len(node_ps))
        aero_n = (self._aero or {}).get("nodes", {})
        for row, (nid, p) in enumerate(node_ps.items()):
            self._node_table.setItem(row, 0, QTableWidgetItem(nid))
            self._node_table.setItem(row, 1, QTableWidgetItem(_fmt(p)))
            ai = aero_n.get(nid, {})
            self._node_table.setItem(row, 2, QTableWidgetItem(_fmt(ai.get("P0"))))
            self._node_table.setItem(row, 3, QTableWidgetItem(_fmt(ai.get("T_s"))))
            self._node_table.setItem(row, 4, QTableWidgetItem(_fmt(ai.get("T0"))))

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
            self._comp_table.setItem(row, 6,
                                     QTableWidgetItem(_fmt(info.get("pressure_drop"))))
            self._comp_table.setItem(row, 7,
                                     QTableWidgetItem(_fmt(info.get("dp_rotation", 0.0))))
            self._comp_table.setItem(row, 8, QTableWidgetItem(_fmt(ai.get("dp0"))))
            self._comp_table.setItem(row, 9, QTableWidgetItem(_fmt(ai.get("T_in"))))
            self._comp_table.setItem(row, 10, QTableWidgetItem(_fmt(ai.get("T_out"))))
            self._comp_table.setItem(row, 11, QTableWidgetItem(_fmt(ai.get("T0_in"))))
            self._comp_table.setItem(row, 12, QTableWidgetItem(_fmt(ai.get("T0_out"))))

    def set_aero(self, aero: dict | None) -> None:
        """挂载气动量后处理结果（compute_aero 输出），下次 set_results 使用。"""
        self._aero = aero

    def export_csv(self, path: str | None = None) -> str | None:
        """导出结果表为 CSV（节点 + 元件两段，UTF-8 BOM 兼容 Excel）。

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
