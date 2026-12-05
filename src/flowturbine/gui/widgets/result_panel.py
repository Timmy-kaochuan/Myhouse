"""结果面板：稳态求解结果的表格展示（节点压力 + 元件结果）。"""

from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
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
        self._node_table = self._make_table(["节点", "压力 [Pa]", "压力 [kPa]"])
        self._comp_table = self._make_table(
            ["元件", "类型", "流量 [m³/s]", "流速 [m/s]",
             "压降 [Pa]", "压降 [kPa]"])
        self._tabs.addTab(self._node_table, "节点压力")
        self._tabs.addTab(self._comp_table, "元件结果")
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
        """填充求解结果。network 用于显示元件类型名。"""
        state = "收敛" if results.get("converged") else "未收敛"
        self._status.setText(
            f"稳态求解{state}：迭代 {results.get('iterations', '-')} 次，"
            f"最大节点残差 {results.get('residual', 0.0):.3g} m³/s")

        node_ps = results.get("node_pressures", {})
        self._node_table.setRowCount(len(node_ps))
        for row, (nid, p) in enumerate(node_ps.items()):
            self._node_table.setItem(row, 0, QTableWidgetItem(nid))
            self._node_table.setItem(row, 1, QTableWidgetItem(_fmt(p)))
            self._node_table.setItem(row, 2, QTableWidgetItem(_fmt(p / 1e3)))

        comps = results.get("components", {})
        self._comp_table.setRowCount(len(comps))
        for row, (cid, info) in enumerate(comps.items()):
            comp = network.components.get(cid)
            type_name = type(comp).__name__ if comp is not None else ""
            self._comp_table.setItem(row, 0, QTableWidgetItem(cid))
            self._comp_table.setItem(row, 1, QTableWidgetItem(type_name))
            q = info.get("flow_rate")
            flow_item = QTableWidgetItem(_fmt(q))
            if q is not None and q < 0:
                flow_item.setText(_fmt(q) + "（倒灌）")  # 实际流向与建模方向相反
                flow_item.setForeground(_REVERSE_FLOW)
            self._comp_table.setItem(row, 2, flow_item)
            self._comp_table.setItem(row, 3, QTableWidgetItem(_fmt(info.get("velocity"))))
            self._comp_table.setItem(row, 4, QTableWidgetItem(_fmt(info.get("pressure_drop"))))
            self._comp_table.setItem(row, 5,
                                     QTableWidgetItem(_fmt(info.get("pressure_drop", 0) / 1e3)))
