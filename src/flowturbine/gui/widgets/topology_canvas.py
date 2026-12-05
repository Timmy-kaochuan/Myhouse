"""管网拓扑画布：节点-元件示意图（QGraphicsView）。

- 节点为圆形图元，可拖动；拖动落点写回 net.nodes[nid]["x"/"y"]，
  随工程文件一并持久化（solver 忽略未知键，无损往返）。
- 元件按物理功能绘制符号（弯头=弯弧、阀门=蝶阀形、泵=泵壳等，
  P&ID 惯例），连线上绘制 upstream -> downstream 流向箭头，
  支持点选。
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

from flowturbine.io.project_io import _PARAM_ALIASES

_RADIUS = 10  # 节点半径 [px]

_TYPE_COLORS = {
    "Pipe": "#37474F",
    "RibbedChannel": "#00838F",
    "Valve": "#1565C0",
    "Pump": "#C62828",
    "Orifice": "#6A1B9A",
    "Elbow": "#EF6C00",
    "Tee": "#EF6C00",
    "Reducer": "#EF6C00",
    "Entrance": "#EF6C00",
    "Exit": "#EF6C00",
}
_HIGHLIGHT = QColor("#FFB300")
_EDGE = QColor("#263238")


def _node_tooltip(node_id: str, props: dict) -> str:
    lines = [f"节点 {node_id}"]
    if props.get("pressure") is not None:
        lines.append(f"压力边界: {props['pressure']:.4g} Pa")
    if props.get("inflow") is not None:
        lines.append(f"外部注入: {props['inflow']:.4g} m³/s")
    return "\n".join(lines)


def _comp_tooltip(comp) -> str:
    cls = type(comp)
    lines = [f"{cls.__name__} {comp.component_id}",
             f"{comp.upstream} -> {comp.downstream}"]
    aliases = _PARAM_ALIASES.get(cls.__name__, {})
    for pname in inspect_params(cls):
        value = getattr(comp, aliases.get(pname, pname), "?")
        lines.append(f"{pname} = {value:g}" if isinstance(value, (int, float))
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
        self.setZValue(3)
        label = QGraphicsSimpleTextItem(node_id, self)
        label.setPos(-label.boundingRect().width() / 2, _RADIUS + 2)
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
    """元件图元：连线 + 流向箭头 + 按类型绘制的功能符号，可选中。

    符号画在连线中点、随连线方向旋转（局部坐标 +x = 流动方向）。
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
        self.update_line()

    def apply_selected_style(self, selected: bool) -> None:
        color = (_HIGHLIGHT if selected
                 else QColor(_TYPE_COLORS.get(self.type_name, "#37474F")))
        self.label.setBrush(QBrush(color))
        self.update()

    def _pen(self, color: QColor, width: float) -> QPen:
        pen = QPen(color, width, Qt.PenStyle.DashLine if self.isSelected()
                   else Qt.PenStyle.SolidLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        return pen

    # ------------------------------------------------------------ 几何

    def update_line(self) -> None:
        self.prepareGeometryChange()
        mid_x = (self.up_item.pos().x() + self.down_item.pos().x()) / 2
        mid_y = (self.up_item.pos().y() + self.down_item.pos().y()) / 2
        self.label.setPos(mid_x - self.label.boundingRect().width() / 2,
                          mid_y - 20)
        self.update()

    def boundingRect(self) -> QRectF:
        p1, p2 = self.up_item.pos(), self.down_item.pos()
        return QRectF(p1, p2).normalized().adjusted(-24, -38, 24, 20)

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
        p1, p2 = self.up_item.pos(), self.down_item.pos()

        # 主连线
        painter.setPen(self._pen(color, 2.5))
        painter.drawLine(p1, p2)
        # 流向箭头（upstream -> downstream）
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
            for x in (-12, -4, 4, 12):
                painter.drawLine(QPointF(x, -4), QPointF(x, 4))
        elif t == "Valve":
            # 阀门：蝶阀对三角
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([
                QPointF(-16, -8), QPointF(-16, 8), QPointF(0, 0)]))
            painter.drawPolygon(QPolygonF([
                QPointF(16, -8), QPointF(16, 8), QPointF(0, 0)]))
        elif t == "Pump":
            # 泵：泵壳圆 + 指向流动方向的叶轮三角
            painter.setBrush(QBrush(QColor("white")))
            painter.drawEllipse(QPointF(0, 0), 11, 11)
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([
                QPointF(9, 0), QPointF(-3, -6), QPointF(-3, 6)]))
        elif t == "Orifice":
            # 孔板：中间收口的两道横挡
            painter.setBrush(QBrush(QColor("white")))
            painter.drawRect(QRectF(-6, -9, 12, 18))
            painter.setPen(self._pen(color, 3))
            painter.drawLine(QPointF(-6, -9), QPointF(-6, 9))
            painter.drawLine(QPointF(6, -9), QPointF(6, 9))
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
            # 三通：向上支管
            painter.drawLine(QPointF(0, 6), QPointF(0, -14))
            painter.drawLine(QPointF(-6, -14), QPointF(6, -14))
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


class TopologyCanvas(QGraphicsView):
    """拓扑视图：监听文档变更全量重建，处理画布交互。"""

    selection_changed = Signal(str, str)  # (kind, obj_id) 选中时发出
    blank_clicked = Signal()              # 点击空白处

    def __init__(self, doc, parent=None) -> None:
        super().__init__(parent)
        self._doc = doc
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self._node_items: dict[str, NodeItem] = {}
        self._comp_items: dict[str, ComponentItem] = {}
        self._selection: tuple[str, str] | None = None
        doc.changed.connect(self.rebuild)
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
            up = self._node_items[comp.upstream]
            down = self._node_items[comp.downstream]
            item = ComponentItem(self, comp, up, down)
            self._scene.addItem(item)
            self._comp_items[comp.component_id] = item
        self._scene.setSceneRect(
            self._scene.itemsBoundingRect().adjusted(-60, -60, 60, 60))
        self._restore_selection()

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
        """节点拖动时实时刷新相连元件连线与标签。"""
        for comp_id, comp in self._doc.network.components.items():
            if comp.upstream == node_id or comp.downstream == node_id:
                item = self._comp_items.get(comp_id)
                if item is not None:
                    item.update_line()

    def commit_node_position(self, node_item: NodeItem) -> None:
        """拖动结束：把节点位置写回文档并标脏（触发重建）。"""
        props = self._doc.network.nodes.get(node_item.node_id)
        if props is None:
            return
        x, y = node_item.pos().x(), node_item.pos().y()
        if props.get("x") != x or props.get("y") != y:
            props["x"], props["y"] = x, y
            self._doc.mark_dirty()

    def auto_layout(self) -> None:
        """清除所有节点坐标，触发自动圆环布局。"""
        for props in self._doc.network.nodes.values():
            props.pop("x", None)
            props.pop("y", None)
        self._doc.mark_dirty()

    def mousePressEvent(self, event) -> None:
        if self.itemAt(event.position().toPoint()) is None:
            self._scene.clearSelection()
            self._selection = None
            self.blank_clicked.emit()
        super().mousePressEvent(event)

    def wheelEvent(self, event) -> None:
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.scale(factor, factor)
