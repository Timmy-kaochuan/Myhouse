"""管网拓扑画布：节点-元件示意图（QGraphicsView）。

- 节点为圆形图元，可拖动；拖动落点写回 net.nodes[nid]["x"/"y"]，
  随工程文件一并持久化（solver 忽略未知键，无损往返）。
- 元件按 ISO/P&ID 惯例绘制功能符号（弯头=四分之一圆弧、阀门=对三角、
  泵=圆内流向三角、孔板=双竖杠收口、三通=T 型+汇流点等），符号骑在
  管线上、线宽统一；两端节点圆缘处绘制端口小方块，连线吸附端口，
  连线上绘制 upstream -> downstream 流向箭头，支持点选。
- 求解后结果直接上图：元件下方标注 ṁ/Δp、节点下方标注温度
  （品牌蓝小字），见 TopologyCanvas.set_results()。
- 与元件树/属性面板双向联动：画布选中 -> 树/属性面板；树选中 -> 画布高亮。
- 无坐标的节点自动做圆环布局。
"""

import inspect
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
)

from flowturbine.gui.units import k_to_c, pa_to_bar
from flowturbine.io.project_io import _PARAM_ALIASES

_RADIUS = 10    # 节点半径 [px]
_PORT_SIZE = 5  # 元件端口方块边长 [px]
_BRAND = QColor("#2563EB")  # 品牌蓝：结果标注文字
_REVERSE = QColor("#DC2626")  # 倒灌：负流量标注与箭头提示

# 各符号在局部坐标（+x=流向）下的（沿流向半长, 横向半高），用于标注避让
_GLYPH_EXTENT = {
    "Pipe": (0, 0),
    "RibbedChannel": (18, 7),
    "InternalDuct": (18, 7),
    "Valve": (16, 8),
    "Pump": (18, 18),
    "Orifice": (6, 9),
    "Elbow": (15, 15),
    "Tee": (6, 14),
    "Reducer": (18, 10),
    "Entrance": (18, 10),
    "Exit": (18, 10),
}

_TYPE_COLORS = {
    "Pipe": "#37474F",
    "RibbedChannel": "#00838F",
    "InternalDuct": "#00695C",
    "Valve": "#1565C0",
    "Pump": "#C62828",
    "Orifice": "#6A1B9A",
    "Elbow": "#EF6C00",
    "Tee": "#EF6C00",
    "Reducer": "#EF6C00",
    "Entrance": "#EF6C00",
    "Exit": "#EF6C00",
    "FlowSource": "#DB2777",
    "PressureSource": "#9D174D",
}
_HIGHLIGHT = QColor("#FFB300")
_EDGE = QColor("#263238")


def _node_tooltip(node_id: str, props: dict) -> str:
    lines = [f"节点 {node_id}"]
    if props.get("pressure") is not None:
        lines.append(f"静压边界: {pa_to_bar(props['pressure']):.4g} bar")
    if props.get("total_pressure") is not None:
        lines.append(f"总压边界: {pa_to_bar(props['total_pressure']):.4g} bar")
    if props.get("total_temperature") is not None:
        lines.append(f"总温边界: {k_to_c(props['total_temperature']):.4g} ℃")
    if props.get("inflow") is not None:
        lines.append(f"外部注入: {props['inflow']:.4g} m³/s")
    return "\n".join(lines)


def _comp_tooltip(comp) -> str:
    cls = type(comp)
    if getattr(comp, "single_port", False):
        conn = f"{comp.upstream}（单端口源）"
    else:
        conn = f"{comp.upstream} -> {comp.downstream}"
    lines = [f"{cls.__name__} {comp.component_id}", conn]
    aliases = _PARAM_ALIASES.get(cls.__name__, {})
    for pname in inspect_params(cls):
        value = getattr(comp, aliases.get(pname, pname), "?")
        if pname == "wall_temperature" and isinstance(value, (int, float)):
            lines.append(f"{pname} = {k_to_c(value):g} ℃")  # 存储 K，显示 ℃
        else:
            lines.append(f"{pname} = {value:g}"
                         if isinstance(value, (int, float))
                         else f"{pname} = {value}")
    return "\n".join(lines)


def inspect_params(cls: type) -> list[str]:
    """元件构造参数名（跳过连接性参数），与属性面板约定一致。"""
    skip = {"self", "component_id", "upstream", "downstream"}
    return [p.name for p in
            list(inspect.signature(cls.__init__).parameters.values())[1:]
            if p.name not in skip]


class NodeItem(QGraphicsEllipseItem):
    """节点图元：圆形 + 标签，可拖动、可选中。"""

    def __init__(self, canvas: "TopologyCanvas", node_id: str, props: dict,
                 x: float, y: float) -> None:
        super().__init__(-_RADIUS, -_RADIUS, 2 * _RADIUS, 2 * _RADIUS)
        self.canvas = canvas
        self.node_id = node_id
        self.setBrush(QBrush(QColor(self._fill(props))))
        self.apply_selected_style(False)
        self.setToolTip(_node_tooltip(node_id, props))
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsMovable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        if props.get("locked"):  # 锁定节点：禁用拖动（位置受保护）
            self.setFlags(self.flags()
                          & ~QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
            self.setToolTip(self.toolTip() + "\n（已锁定）")
        self.setZValue(3)
        label = QGraphicsSimpleTextItem(node_id, self)
        label.setPos(-label.boundingRect().width() / 2, _RADIUS + 2)
        self._temp_text = QGraphicsSimpleTextItem(self)  # 求解温度标注
        font = self._temp_text.font()
        font.setPointSize(8)
        self._temp_text.setFont(font)
        self._temp_text.setBrush(QBrush(_BRAND))
        self._temp_text.hide()
        self.setPos(x, y)

    @staticmethod
    def _fill(props: dict) -> str:
        if props.get("pressure") is not None:
            return "#64B5F6"   # 压力边界：蓝
        if props.get("inflow") is not None:
            return "#81C784"   # 注入/需求：绿
        return "#FFFFFF"       # 内部节点：白

    def apply_selected_style(self, selected: bool) -> None:
        self.setPen(QPen(_HIGHLIGHT if selected else _EDGE,
                         3 if selected else 1.5))

    def set_temperature(self, t_s: float | None,
                        t0: float | None = None) -> None:
        """挂/清除节点温度标注（品牌蓝小字，位于节点标签下方）。

        显示总温 T0（气动关注量），与静温相差明显时第二行补充静温。
        """
        if t_s is None and t0 is None:
            self._temp_text.hide()
            return
        lines = []
        if t0 is not None:
            lines.append(f"T0 {k_to_c(t0):.5g} ℃")
        if t_s is not None and (t0 is None or abs(t0 - t_s) > 0.5):
            lines.append(f"T {k_to_c(t_s):.4g} ℃")
        if not lines:
            lines.append(f"T {t_s:.4g} K")
        self._temp_text.setText("\n".join(lines))
        self._temp_text.setPos(-self._temp_text.boundingRect().width() / 2,
                               _RADIUS + 15)
        self._temp_text.show()

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.canvas.update_connected_lines(self.node_id)
        elif change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.apply_selected_style(bool(value))
            if value:
                self.canvas.on_item_selected("node", self.node_id)
        return super().itemChange(change, value)

    def mouseReleaseEvent(self, event) -> None:
        super().mouseReleaseEvent(event)
        self.canvas.commit_node_position(self)


class ComponentItem(QGraphicsItem):
    """元件图元：端口方块 + 连线 + 流向箭头 + 功能符号 + 结果标注。

    符号画在连线中点、随连线方向旋转（局部坐标 +x = 流动方向）；
    端口方块位于两端节点圆缘处，连线吸附端口；求解后经 set_result()
    在符号下方挂 ṁ/Δp 标注（品牌蓝小字）。
    """

    _GLYPH_HALF = 20  # 符号在流动方向上的最大半长 [px]

    def __init__(self, canvas: "TopologyCanvas", comp,
                 up_item: NodeItem, down_item: NodeItem) -> None:
        super().__init__()
        self.canvas = canvas
        self.comp = comp
        self.up_item = up_item
        self.down_item = down_item
        self.type_name = type(comp).__name__
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(1)
        self.setToolTip(_comp_tooltip(comp))
        self.label = QGraphicsSimpleTextItem(comp.component_id, self)
        self.label.setBrush(QBrush(QColor(
            _TYPE_COLORS.get(self.type_name, "#37474F"))))
        self._result_text = QGraphicsSimpleTextItem(self)  # ṁ/Δp 标注
        font = self._result_text.font()
        font.setPointSize(8)
        self._result_text.setFont(font)
        self._result_text.setBrush(QBrush(_BRAND))
        self._result_text.hide()
        self._reverse_flow = False  # 实际流向与建模方向相反（负流量）
        self.update_line()

    def apply_selected_style(self, selected: bool) -> None:
        color = (_HIGHLIGHT if selected
                 else QColor(_TYPE_COLORS.get(self.type_name, "#37474F")))
        self.label.setBrush(QBrush(color))
        self.update()

    def set_result(self, mass_flow: float | None,
                   pressure_drop: float | None,
                   reverse: bool = False) -> None:
        """挂/清除 ṁ/Δp 结果标注（品牌蓝小字，符号下方）。

        reverse=True 表示实际流向与建模方向相反（负流量，如气膜孔
        倒灌）：标注追加"倒灌"并转为警示红，连线箭头同步翻转。
        """
        self._reverse_flow = bool(reverse and
                                  (mass_flow is not None or
                                   pressure_drop is not None))
        if mass_flow is None and pressure_drop is None:
            self._reverse_flow = False
            self._result_text.hide()
            self._place_labels()
            self.update()
            return
        parts = []
        if mass_flow is not None:
            m = abs(mass_flow)
            parts.append(f"ṁ {m:.3g} kg/s" if m >= 0.1
                         else f"ṁ {m * 1e3:.3g} g/s")
        if pressure_drop is not None:
            dp = abs(pressure_drop)
            parts.append(f"Δp {pa_to_bar(dp):.3g} bar")
        if self._reverse_flow:
            parts.append("倒灌")
        self._result_text.setText("  ".join(parts))
        self._result_text.setBrush(
            QBrush(_REVERSE if self._reverse_flow else _BRAND))
        self._result_text.show()
        self._place_labels()
        self.update()

    def _pen(self, color: QColor, width: float) -> QPen:
        pen = QPen(color, width, Qt.PenStyle.DashLine if self.isSelected()
                   else Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        return pen

    # ------------------------------------------------------------ 几何

    def update_line(self) -> None:
        self.prepareGeometryChange()
        self._place_labels()

    def _place_labels(self) -> None:
        """按连线方向避让符号：ID 标签在上，结果标注在下。"""
        mid_x = (self.up_item.pos().x() + self.down_item.pos().x()) / 2
        mid_y = (self.up_item.pos().y() + self.down_item.pos().y()) / 2
        hl, hv = _GLYPH_EXTENT.get(self.type_name, (0, 0))
        theta = math.atan2(self.down_item.pos().y() - self.up_item.pos().y(),
                           self.down_item.pos().x() - self.up_item.pos().x())
        extent = hl * abs(math.sin(theta)) + hv * abs(math.cos(theta))
        self.label.setPos(mid_x - self.label.boundingRect().width() / 2,
                          mid_y - extent - 6
                          - self.label.boundingRect().height())
        if self._result_text.isVisible():
            self._result_text.setPos(
                mid_x - self._result_text.boundingRect().width() / 2,
                mid_y + extent + 6)
        self.update()

    def _ports(self) -> tuple[QPointF, QPointF]:
        """两端端口位置：节点圆缘上、沿连线方向（连线吸附端口）。"""
        p1, p2 = self.up_item.pos(), self.down_item.pos()
        dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
        length = math.hypot(dx, dy)
        if length < 2 * (_RADIUS + _PORT_SIZE):
            return p1, p2  # 过短连线：退回节点圆心
        ux, uy = dx / length, dy / length
        return (QPointF(p1.x() + ux * _RADIUS, p1.y() + uy * _RADIUS),
                QPointF(p2.x() - ux * _RADIUS, p2.y() - uy * _RADIUS))

    def boundingRect(self) -> QRectF:
        p1, p2 = self.up_item.pos(), self.down_item.pos()
        return QRectF(p1, p2).normalized().adjusted(-28, -46, 28, 46)

    def shape(self) -> QPainterPath:
        p1, p2 = self.up_item.pos(), self.down_item.pos()
        path = QPainterPath(p1)
        path.lineTo(p2)
        stroker = QPainterPathStroker()
        stroker.setWidth(18)
        outline = stroker.createStroke(path)
        mid = QPointF((p1.x() + p2.x()) / 2, (p1.y() + p2.y()) / 2)
        outline.addRect(mid.x() - 22, mid.y() - 22, 44, 44)
        return outline

    # ------------------------------------------------------------ 绘制

    def paint(self, painter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = (_HIGHLIGHT if self.isSelected()
                 else QColor(_TYPE_COLORS.get(self.type_name, "#37474F")))
        p1, p2 = self._ports()

        # 主连线（吸附端口）
        painter.setPen(self._pen(color, 2.2))
        painter.drawLine(p1, p2)
        # 端口方块：接口末端可视觉识别
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color))
        half = _PORT_SIZE / 2
        painter.drawRect(QRectF(p1.x() - half, p1.y() - half,
                                _PORT_SIZE, _PORT_SIZE))
        painter.drawRect(QRectF(p2.x() - half, p2.y() - half,
                                _PORT_SIZE, _PORT_SIZE))
        # 流向箭头（upstream -> downstream；倒灌时随实际流向翻转）
        if self._reverse_flow:
            self._draw_flow_arrows(painter, p2, p1, color)
        else:
            self._draw_flow_arrows(painter, p1, p2, color)
        # 功能符号（连线中点，随连线方向旋转）
        painter.save()
        painter.translate((p1.x() + p2.x()) / 2, (p1.y() + p2.y()) / 2)
        painter.rotate(math.degrees(math.atan2(
            p2.y() - p1.y(), p2.x() - p1.x())))
        self._draw_glyph(painter, color)
        painter.restore()

    def _draw_flow_arrows(self, painter, p1, p2, color) -> None:
        dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
        length = math.hypot(dx, dy)
        if length < 28:
            return
        ux, uy = dx / length, dy / length
        fracs = []
        if length >= 28:  # 末端箭头（贴下游节点，任何长度都画）
            fracs.append((length - 13) / length)
        if length >= 2 * (self._GLYPH_HALF + 24):  # 长连线中部再补一支
            fracs.append(0.3)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color))
        for frac in fracs:
            cx, cy = p1.x() + dx * frac, p1.y() + dy * frac
            painter.drawPolygon(QPolygonF([
                QPointF(cx + ux * 7, cy + uy * 7),
                QPointF(cx - ux * 4 - uy * 5, cy - uy * 4 + ux * 5),
                QPointF(cx - ux * 4 + uy * 5, cy - uy * 4 - ux * 5),
            ]))

    def _draw_glyph(self, painter, color) -> None:
        t = self.type_name
        painter.setPen(self._pen(color, 2.2))
        if t == "Pipe":
            return
        if t == "RibbedChannel":
            # 肋化通道：圆角矩形 + 肋位刻线
            painter.setBrush(QBrush(QColor("white")))
            painter.drawRoundedRect(QRectF(-18, -7, 36, 14), 3, 3)
            for x in (-12, -6, 0, 6, 12):
                painter.drawLine(QPointF(x, -4), QPointF(x, 4))
        elif t == "InternalDuct":
            # 内部导管：双壁矩形（壁面导热 + 管内流动）
            painter.setBrush(QBrush(QColor("white")))
            painter.drawRoundedRect(QRectF(-18, -7, 36, 14), 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(-18, -3, 36, 6), 2, 2)
        elif t == "Valve":
            # 阀门：蝶阀对三角
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([
                QPointF(-16, -8), QPointF(-16, 8), QPointF(0, 0)]))
            painter.drawPolygon(QPolygonF([
                QPointF(16, -8), QPointF(16, 8), QPointF(0, 0)]))
        elif t == "Pump":
            # 泵：泵壳圆（r18）+ 实心三角指向流动方向
            painter.setBrush(QBrush(QColor("white")))
            painter.drawEllipse(QPointF(0, 0), 18, 18)
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([
                QPointF(11, 0), QPointF(-7, -9), QPointF(-7, 9)]))
        elif t == "Orifice":
            # 孔板：双竖杠 + 收口喉部
            painter.setBrush(QBrush(QColor("white")))
            painter.drawRect(QRectF(-6, -9, 12, 18))
            painter.setPen(self._pen(color, 3))
            painter.drawLine(QPointF(-6, -9), QPointF(-6, 9))
            painter.drawLine(QPointF(6, -9), QPointF(6, 9))
            painter.setPen(self._pen(color, 2))
            painter.drawLine(QPointF(-6, -4), QPointF(6, -4))
            painter.drawLine(QPointF(-6, 4), QPointF(6, 4))
        elif t == "Elbow":
            # 弯头：弯弧（弯曲角跟随元件 angle 参数）+ 出口箭头
            angle = getattr(self.comp, "angle", 90.0)
            sweep = math.radians(max(10.0, min(angle, 180.0)))
            radius = 15.0
            steps = 18
            path = QPainterPath(QPointF(-radius, 0))
            for i in range(1, steps + 1):
                theta = math.pi - sweep * i / steps
                path.lineTo(QPointF(radius * math.cos(theta),
                                    -radius * math.sin(theta)))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            tip = path.currentPosition()
            tangent = QPointF(math.sin(sweep), -math.cos(sweep))
            painter.setBrush(QBrush(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(QPolygonF([
                tip + tangent * 8,
                tip - tangent * 3 + QPointF(tangent.y(), -tangent.x()) * 5,
                tip - tangent * 3 - QPointF(tangent.y(), -tangent.x()) * 5,
            ]))
        elif t == "Tee":
            # 三通：T 型支管 + 汇流节点实心圆点（r4）
            painter.drawLine(QPointF(0, 6), QPointF(0, -14))
            painter.drawLine(QPointF(-6, -14), QPointF(6, -14))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QPointF(0, 0), 4, 4)
        elif t == "Reducer":
            # 变径管：梯形收口（扩径时反向）
            du = getattr(self.comp, "d_upstream", None)
            dd = getattr(self.comp, "d_ref", None)
            shrink = du is None or dd is None or du >= dd
            big, small = (10, 5) if shrink else (5, 10)
            painter.setBrush(QBrush(QColor("white")))
            painter.drawPolygon(QPolygonF([
                QPointF(-18, -big), QPointF(-18, big),
                QPointF(18, small), QPointF(18, -small)]))
        elif t == "Entrance":
            # 入口：上游法兰 + 喇叭收口（流体自容器进入）
            painter.drawLine(QPointF(-18, -10), QPointF(-18, 10))
            painter.setBrush(QBrush(QColor("white")))
            painter.drawPolygon(QPolygonF([
                QPointF(-18, -10), QPointF(-4, -4),
                QPointF(-4, 4), QPointF(-18, 10)]))
        elif t == "Exit":
            # 出口：下游法兰 + 喇叭开口（排入容器）
            painter.drawLine(QPointF(18, -10), QPointF(18, 10))
            painter.setBrush(QBrush(QColor("white")))
            painter.drawPolygon(QPolygonF([
                QPointF(4, -4), QPointF(18, -10),
                QPointF(18, 10), QPointF(4, 4)]))

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.apply_selected_style(bool(value))
            if value:
                self.canvas.on_item_selected("component", self.comp.component_id)
        return super().itemChange(change, value)


class SourceItem(QGraphicsItem):
    """源元件图元（单端口）：符号块挂靠节点上方，短管嘴连到节点。

    作为 NodeItem 的子图元随节点拖动；选中/结果标注接口与
    ComponentItem 一致（apply_selected_style/set_result），共用
    _comp_items 字典参与结果上图与树/属性面板选中联动。FM 惯例：
    符号方块内标字母（F=流量源，P=压力源），管嘴箭头表注入/抽出。
    """

    _BOX = 34.0   # 符号方块边长 [px]
    _STUB = 16.0  # 管嘴长度 [px]

    def __init__(self, canvas: "TopologyCanvas", comp, node_item: NodeItem):
        super().__init__()
        self.canvas = canvas
        self.comp = comp
        self.type_name = type(comp).__name__
        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(2)
        self.setToolTip(_comp_tooltip(comp))
        self._color = QColor(_TYPE_COLORS.get(self.type_name, "#37474F"))
        self.label = QGraphicsSimpleTextItem(comp.component_id, self)
        self.label.setBrush(QBrush(self._color))
        self._result_text = QGraphicsSimpleTextItem(self)
        font = self._result_text.font()
        font.setPointSize(8)
        self._result_text.setFont(font)
        self._result_text.setBrush(QBrush(_BRAND))
        self._result_text.hide()
        # 流向箭头：流量源按 direction 画（注入指向节点/抽出指向符
        # 号）；压力源流量由网络反算，不画箭头
        self._arrow = None
        if hasattr(comp, "direction"):
            self._arrow = comp.direction == "inject"
        self.setParentItem(node_item)
        y0 = self._box_y0()
        lw = self.label.boundingRect().width()
        lh = self.label.boundingRect().height()
        self.label.setPos(-lw / 2, y0 - lh - 3)
        self._result_text.setPos(
            self._BOX / 2 + 6,
            y0 + self._BOX / 2 - self._result_text.boundingRect().height() / 2)

    def _box_y0(self) -> float:
        """方块上缘 y（局部坐标，原点=节点圆心，向上为负）。"""
        return -(_RADIUS + self._STUB + self._BOX)

    def apply_selected_style(self, selected: bool) -> None:
        color = (_HIGHLIGHT if selected else self._color)
        self.label.setBrush(QBrush(color))
        self.update()

    def set_result(self, mass_flow: float | None,
                   pressure_drop: float | None, reverse: bool = False) -> None:
        """挂/清除 ṁ 结果标注（源无元件压降，Δp 不展示）。"""
        if pressure_drop == 0:
            pressure_drop = None
        if mass_flow is None and pressure_drop is None:
            self._result_text.hide()
            self.update()
            return
        parts = []
        if mass_flow is not None:
            m = abs(mass_flow)
            parts.append(f"ṁ {m:.3g} kg/s" if m >= 0.1
                         else f"ṁ {m * 1e3:.3g} g/s")
        self._result_text.setText("  ".join(parts))
        self._result_text.show()
        self.update()

    def _pen(self, color: QColor, width: float) -> QPen:
        pen = QPen(color, width, Qt.PenStyle.DashLine if self.isSelected()
                   else Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        return pen

    def boundingRect(self) -> QRectF:
        y0 = self._box_y0()
        return QRectF(-self._BOX / 2 - 6, y0 - 22,
                      self._BOX + 90, self._BOX + self._STUB + _RADIUS + 30)

    def shape(self) -> QPainterPath:
        y0 = self._box_y0()
        path = QPainterPath()
        path.addRect(QRectF(-self._BOX / 2 - 4, y0 - 4, self._BOX + 8,
                            self._BOX + self._STUB + _RADIUS + 8))
        return path

    def paint(self, painter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = (_HIGHLIGHT if self.isSelected() else self._color)
        y0 = self._box_y0()
        # 管嘴：节点圆缘 -> 方块底边
        painter.setPen(self._pen(color, 2.2))
        painter.drawLine(QPointF(0, -_RADIUS), QPointF(0, y0 + self._BOX))
        if self._arrow is not None:
            ay = -_RADIUS - self._STUB / 2.0
            d = 4.5 if self._arrow else -4.5
            painter.setBrush(QBrush(color))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawPolygon(QPolygonF([
                QPointF(0, ay + d), QPointF(-4, ay), QPointF(4, ay)]))
        # 符号方块 + 字母（F/P）
        painter.setPen(self._pen(color, 1.6))
        painter.setBrush(QBrush(QColor("#FFFFFF")))
        painter.drawRect(QRectF(-self._BOX / 2, y0, self._BOX, self._BOX))
        letter = {"FlowSource": "F", "PressureSource": "P"}.get(
            self.type_name, "S")
        painter.drawText(QRectF(-self._BOX / 2, y0, self._BOX, self._BOX),
                         Qt.AlignmentFlag.AlignCenter, letter)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.apply_selected_style(bool(value))
            if value:
                self.canvas.on_item_selected("component", self.comp.component_id)
        return super().itemChange(change, value)


class TopologyCanvas(QGraphicsView):
    """拓扑视图：监听文档变更全量重建，处理画布交互。"""

    selection_changed = Signal(str, str)  # (kind, obj_id) 选中时发出
    blank_clicked = Signal()              # 点击空白处

    def __init__(self, doc, parent=None) -> None:
        super().__init__(parent)
        self._doc = doc
        self._grid_snap = True  # 栅格吸附（工具栏可切换）
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self._node_items: dict[str, NodeItem] = {}
        self._comp_items: dict[str, ComponentItem] = {}
        self._selection: tuple[str, str] | None = None
        self._result_payload: tuple = (None, None, None, None)  # (结果, 温度, 密度, 气动量)
        doc.changed.connect(self.rebuild)
        # 布局元数据（拖动/自动布局/锁定）同样重建场景；重建末尾会按
        # _result_payload 重挂结果标注，结果不丢失。
        doc.meta_changed.connect(self.rebuild)
        self.rebuild()

    # ------------------------------------------------------------ 场景重建

    def rebuild(self) -> None:
        """按当前文档重建场景（保留选中）。"""
        self._node_items.clear()
        self._comp_items.clear()
        self._scene.clear()
        net = self._doc.network
        if not net.nodes:
            hint = self._scene.addText(
                "空白工程：通过“建模”菜单添加节点与元件")
            hint.setPos(-hint.boundingRect().width() / 2, -40)
            return
        self._auto_layout(net)
        for nid, props in net.nodes.items():
            item = NodeItem(self, nid, props,
                            props.get("x", 0.0), props.get("y", 0.0))
            self._scene.addItem(item)
            self._node_items[nid] = item
        for comp in net.components.values():
            if getattr(comp, "single_port", False):
                # 源元件（单端口）：符号挂靠节点，作子图元随节点拖动
                item = SourceItem(self, comp, self._node_items[comp.upstream])
                self._comp_items[comp.component_id] = item
                continue
            up = self._node_items[comp.upstream]
            down = self._node_items[comp.downstream]
            item = ComponentItem(self, comp, up, down)
            self._scene.addItem(item)
            self._comp_items[comp.component_id] = item
        self._scene.setSceneRect(
            self._scene.itemsBoundingRect().adjusted(-60, -60, 60, 60))
        self._restore_selection()
        self._apply_results()

    # ------------------------------------------------------------ 结果标注

    def set_results(self, results: dict | None,
                    node_temperatures: dict | None = None,
                    density: float | None = None,
                    aero: dict | None = None) -> None:
        """求解结果上图：元件下方标注 ṁ/Δp，节点下方标注 T0/T。

        results 为 SteadySolver.solve() 返回值；node_temperatures 为
        节点静温 [K]（无则不标注温度，界面标注换算为 ℃）；density
        [kg/m³] 用于把体积流量换算为质量流量；aero 为 compute_aero
        输出（节点 T0）。results=None 清除标注（与结果面板同生命周
        期：新建/打开工程时由主窗口调用）。
        """
        self._result_payload = (results, node_temperatures, density, aero)
        self._apply_results()

    def _apply_results(self) -> None:
        """把当前结果载荷套到场景图元上（场景重建后自动重挂）。"""
        results, temps, density, aero = self._result_payload
        comps = (results or {}).get("components", {})
        for cid, item in self._comp_items.items():
            info = comps.get(cid)
            if info is None:
                item.set_result(None, None)
                continue
            q = info.get("flow_rate")
            m = info.get("mass_flow")
            if m is not None:
                mdot = abs(m)  # 质量流量直接取结果（液体/气体统一）
            else:
                mdot = abs(q) * density if (q is not None and density) else None
            item.set_result(mdot, info.get("pressure_drop"),
                            reverse=bool(q is not None and q < 0))
        aero_n = (aero or {}).get("nodes", {})
        for nid, item in self._node_items.items():
            ai = aero_n.get(nid, {})
            item.set_temperature((temps or {}).get(nid), ai.get("T0"))

    @staticmethod
    def _auto_layout(net) -> None:
        """为缺坐标的节点做圆环布局（已有坐标的保持不动）。"""
        missing = [nid for nid, props in net.nodes.items()
                   if "x" not in props or "y" not in props]
        count = max(len(missing), 1)
        radius = 90 + 12 * count
        for i, nid in enumerate(missing):
            angle = 2 * math.pi * i / count - math.pi / 2
            net.nodes[nid]["x"] = radius * math.cos(angle)
            net.nodes[nid]["y"] = radius * math.sin(angle)

    def _restore_selection(self) -> None:
        if self._selection is None:
            return
        kind, obj_id = self._selection
        item = (self._node_items.get(obj_id) if kind == "node"
                else self._comp_items.get(obj_id))
        if item is not None:
            item.setSelected(True)

    # ------------------------------------------------------------ 画布交互

    def on_item_selected(self, kind: str, obj_id: str) -> None:
        self._selection = (kind, obj_id)
        self.selection_changed.emit(kind, obj_id)

    def sync_selection(self, kind: str, obj_id: str) -> None:
        """树发起的选中：在画布上高亮对应图元。"""
        self._selection = (kind, obj_id)
        item = (self._node_items.get(obj_id) if kind == "node"
                else self._comp_items.get(obj_id))
        if item is not None and not item.isSelected():
            item.setSelected(True)

    def update_connected_lines(self, node_id: str) -> None:
        """节点拖动时实时刷新相连元件连线与标签。

        只处理连线图元：源元件是节点子图元（随节点移动），没有
        update_line；误调会抛 AttributeError 中断 itemChange，导致
        连线停在旧位置（拖动节点后断线）。
        """
        for comp_id, comp in self._doc.network.components.items():
            if comp.upstream == node_id or comp.downstream == node_id:
                item = self._comp_items.get(comp_id)
                if isinstance(item, ComponentItem):
                    item.update_line()

    def set_grid_snap(self, enabled: bool) -> None:
        """栅格吸附开关（10 px 网格，拖动落点取整）。"""
        self._grid_snap = bool(enabled)

    def commit_node_position(self, node_item: NodeItem) -> None:
        """拖动结束：把节点位置写回文档。

        仅布局变化（元数据）：标脏保存但不使仿真结果失效。
        """
        props = self._doc.network.nodes.get(node_item.node_id)
        if props is None:
            return
        x, y = node_item.pos().x(), node_item.pos().y()
        if self._grid_snap:  # 10 px 栅格取整，画布整洁可对齐
            x, y = round(x / 10) * 10, round(y / 10) * 10
            node_item.setPos(x, y)
        if props.get("x") != x or props.get("y") != y:
            props["x"], props["y"] = x, y
            self._doc.mark_meta_dirty()

    def auto_layout(self) -> None:
        """清除节点坐标触发自动圆环布局；锁定节点保留位置。

        同样仅布局变化：标脏保存但不使仿真结果失效。
        """
        for props in self._doc.network.nodes.values():
            if props.get("locked"):
                continue
            props.pop("x", None)
            props.pop("y", None)
        self._doc.mark_meta_dirty()

    def fit_all(self) -> None:
        """视野适配全部内容（求解/打开工程后调用，Flowmaster 惯例）。"""
        if self._scene.items():
            self.fitInView(self._scene.sceneRect(),
                           Qt.AspectRatioMode.KeepAspectRatio)

    def mousePressEvent(self, event) -> None:
        if self.itemAt(event.position().toPoint()) is None:
            self._scene.clearSelection()
            self._selection = None
            self.blank_clicked.emit()
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)
