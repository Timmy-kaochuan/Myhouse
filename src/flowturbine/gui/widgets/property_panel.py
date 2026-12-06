"""属性面板：按选中对象（节点/元件/工质）动态生成编辑表单。

元件编辑通过元件类的构造签名自省生成参数控件，保存时重建元件对象；
参数名与属性名不一致（管件 diameter -> d_ref）沿用 project_io 的别名表。
"""

from __future__ import annotations

import inspect
import types

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from flowturbine.core.fluid import Fluid
from flowturbine.io.project_io import _AUTO_OPTIONAL, _PARAM_ALIASES

_SKIP = {"self", "component_id", "upstream", "downstream"}

_UNITS = {
    "length": "m", "diameter": "m", "d_ref": "m", "d_upstream": "m",
    "d_downstream": "m", "roughness": "m", "kv": "m³/h @1bar",
    "opening": "0~1", "shutoff_head": "m", "rated_flow": "m³/s",
    "rated_head": "m", "speed": "0~1", "efficiency": "0~1",
    "rc": "×D", "angle": "°", "K": "-", "Cd": "-", "count": "个",
    "hydraulic_diameter": "m", "flow_area": "m²", "eD": "-", "pe": "-",
    "aspect": "-", "n_ribbed_walls": "个", "wall_temperature": "K",
    "heat_perimeter": "m", "correlation": "-",
}

# 构造函数无默认值的数值参数（新建元件时的 GUI 兜底值）
_REQUIRED_DEFAULTS: dict[str, float] = {
    "length": 1.0, "diameter": 0.05, "roughness": 4.6e-5, "kv": 10.0,
    "shutoff_head": 20.0, "rated_flow": 1e-3, "rated_head": 15.0,
    "d_ref": 0.05, "d_upstream": 0.05, "d_downstream": 0.025,
}

# 工质下拉框常用选项（CoolProp 名称）：叶片冷却空气侧 + 液体侧
_COMMON_FLUIDS = [
    "Air", "Nitrogen", "CarbonDioxide", "Helium", "Argon",
    "Water", "R134a",
]

# “留空=自动计算”的可选参数标记定义在 project_io._AUTO_OPTIONAL，
# 保存/加载与属性面板共用同一份约定。
_OPTIONAL_HINTS = {
    "wall_temperature": "留空 = 绝热",
    "heat_perimeter": "留空 = 按截面自动计算",
    "fd": "留空 = 自动估算",
    "angle": "留空 = 骤缩（无锥角）",
}


def _param_specs(cls: type) -> list[tuple[str, object, object]]:
    """元件构造参数 [(名称, 默认值, 注解)]，跳过连接性参数。"""
    specs = []
    params = list(inspect.signature(cls.__init__).parameters.values())
    for p in params[1:]:
        if p.name in _SKIP:
            continue
        specs.append((p.name, p.default, p.annotation))
    return specs


def default_component_params(cls: type) -> dict:
    """新建元件时的默认参数：签名默认值优先，必需参数用兜底值。"""
    params = {}
    for name, default, annotation in _param_specs(cls):
        if default is inspect.Parameter.empty:
            if name in _REQUIRED_DEFAULTS:
                params[name] = _REQUIRED_DEFAULTS[name]
            elif isinstance(annotation, types.UnionType):
                params[name] = None
            elif annotation is bool:
                params[name] = False
            else:
                params[name] = 1.0
        else:
            params[name] = default
    return params


class _NoWheelSpinBox(QDoubleSpinBox):
    """禁止滚轮改值：面板滚动浏览时鼠标划过微调框不再误改参数。"""

    def wheelEvent(self, event) -> None:
        event.ignore()


class _NoWheelComboBox(QComboBox):
    """同上：滚轮不再切换下拉选项（工质/换热公式等）。"""

    def wheelEvent(self, event) -> None:
        event.ignore()


def _make_editor(default: object, annotation: object):
    """按参数类型创建编辑控件，返回 (控件, 取值函数)。"""
    if annotation is bool:
        box = QCheckBox()
        box.setChecked(bool(default))
        return box, box.isChecked
    if annotation is str:
        edit = QLineEdit()
        if default is not inspect.Parameter.empty and default is not None:
            edit.setText(str(default))
        return edit, edit.text
    if isinstance(annotation, types.UnionType):  # float | None
        edit = QLineEdit()
        edit.setPlaceholderText("留空 = 自动/默认")
        if default is not inspect.Parameter.empty and default is not None:
            edit.setText(f"{default:.6g}")
        return edit, (lambda: None if not edit.text().strip()
                      else float(edit.text()))
    spin = _NoWheelSpinBox()
    spin.setRange(-1e12, 1e12)
    spin.setDecimals(6)
    if isinstance(default, (int, float)) and not isinstance(default, bool):
        spin.setValue(float(default))
    return spin, spin.value


class PropertyPanel(QWidget):
    """属性面板：显示并编辑当前选中对象，应用修改后发出 modified。"""

    modified = Signal()

    def __init__(self, doc, parent=None) -> None:
        super().__init__(parent)
        self._doc = doc
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(4, 4, 4, 4)
        self.show_overview()

    # ------------------------------------------------------------ 视图构建

    def _clear(self) -> None:
        self._mode = None
        self._pending = False
        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()          # 立即隐藏，避免延迟删除前叠显
                w.deleteLater()   # 保持子级，不脱离父级（否则会闪出顶层窗口）

    def _add_stretch(self) -> None:
        self._layout.addStretch(1)

    # ------------------------------------------------------------ 未应用编辑

    def _begin_form(self, mode: str, widgets) -> None:
        """记录当前表单模式，并监听用户是否改动过任何输入控件。

        必须在 setText/setValue 回填完成后调用，避免把程序化回填误判
        为用户编辑。只有真正改动过，保存/求解前才自动提交，避免重建
        元件并把未变化的结果误判为失效。
        """
        self._mode = mode
        self._pending = False
        for widget in widgets:
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._mark_pending)
            elif isinstance(widget, QComboBox):
                widget.currentTextChanged.connect(self._mark_pending)
            elif isinstance(widget, QDoubleSpinBox):
                widget.valueChanged.connect(self._mark_pending)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._mark_pending)

    def _mark_pending(self, *_args) -> None:
        self._pending = True

    def has_pending_changes(self) -> bool:
        """当前属性页是否有尚未点击“应用修改”的输入。"""
        return bool(getattr(self, "_pending", False))

    def apply_pending(self) -> bool:
        """保存/求解前自动提交未应用的表单；无改动时不做任何事。

        返回 False 表示输入校验失败，调用方应中止保存或求解。
        """
        if not self.has_pending_changes():
            return True
        handler = {
            "node": self._apply_node,
            "component": self._apply_component,
            "fluid": self._apply_fluid,
        }.get(getattr(self, "_mode", None))
        if handler is None:
            self._pending = False
            return True
        return bool(handler())

    def show_overview(self) -> None:
        self._clear()
        box = QGroupBox("工程概览")
        form = QFormLayout(box)
        form.addRow("工质：", QLabel(f"{self._doc.fluid.name}"
                                     f" @ {self._doc.fluid.temperature:.2f} K"))
        form.addRow("节点数：", QLabel(str(len(self._doc.network.nodes))))
        form.addRow("元件数：", QLabel(str(len(self._doc.network.components))))
        hint = QLabel("在左侧树中选择节点或元件以编辑属性；\n"
                      "通过“建模”菜单添加节点与元件，\n"
                      "“仿真”菜单运行稳态计算。")
        hint.setWordWrap(True)
        self._layout.addWidget(box)
        self._layout.addWidget(hint)
        self._add_stretch()

    # ------------------------------------------------------------ 节点

    def _set_node_lock(self, node_id: str, on: bool) -> None:
        """锁定节点位置：拖动禁用、自动布局跳过（随工程文件持久化）。

        锁定属于布局元数据：标脏保存但不使仿真结果失效。
        """
        props = self._doc.network.nodes.get(node_id)
        if props is None:
            return
        props["locked"] = bool(on)
        self._doc.mark_meta_dirty()

    def show_node(self, node_id: str) -> None:
        self._clear()
        self._node_id = node_id
        props = self._doc.network.nodes[node_id]
        box = QGroupBox(f"节点 {node_id}")
        form = QFormLayout(box)
        self._edit_node_id = QLineEdit(node_id)
        form.addRow("节点 ID", self._edit_node_id)
        self._edit_pressure = QLineEdit()
        self._edit_pressure.setPlaceholderText("留空 = 内部节点")
        if props.get("pressure") is not None:
            self._edit_pressure.setText(f"{props['pressure']:.6g}")
        form.addRow("静压边界 [Pa]", self._edit_pressure)
        self._edit_p0 = QLineEdit()
        self._edit_p0.setPlaceholderText("留空 = 不指定")
        if props.get("total_pressure") is not None:
            self._edit_p0.setText(f"{props['total_pressure']:.6g}")
        form.addRow("总压边界 [Pa]", self._edit_p0)
        self._edit_t0 = QLineEdit()
        self._edit_t0.setPlaceholderText("留空 = 不指定")
        if props.get("total_temperature") is not None:
            self._edit_t0.setText(f"{props['total_temperature']:.6g}")
        form.addRow("总温边界 [K]", self._edit_t0)
        self._edit_inflow = QLineEdit()
        self._edit_inflow.setPlaceholderText("留空 = 无外部注入")
        if props.get("inflow") is not None:
            self._edit_inflow.setText(f"{props['inflow']:.6g}")
        form.addRow("外部注入 [m³/s]", self._edit_inflow)
        chk_lock = QCheckBox("锁定位置（拖动禁用，自动布局跳过）")
        chk_lock.setChecked(bool(props.get("locked")))
        chk_lock.toggled.connect(
            lambda on, nid=node_id: self._set_node_lock(nid, on))
        form.addRow("", chk_lock)
        note = QLabel("inflow 正值 = 注入源，负值 = 需求/分流（体积流量）。"
                      "总压边界与静压边界二选一（同时填写时静压优先）；"
                      "总温边界作进口总温（单一总温源时生效）。")
        note.setWordWrap(True)
        btn = QPushButton("应用修改")
        btn.clicked.connect(self._apply_node)
        self._layout.addWidget(box)
        self._layout.addWidget(note)
        self._layout.addWidget(btn)
        self._add_stretch()
        self._begin_form("node", (
            self._edit_node_id, self._edit_pressure, self._edit_p0,
            self._edit_t0, self._edit_inflow))

    def _apply_node(self) -> bool:
        net = self._doc.network
        old = self._node_id
        new = self._edit_node_id.text().strip()
        if not new:
            QMessageBox.warning(self, "无效", "节点 ID 不能为空")
            return False
        if new != old and new in net.nodes:
            QMessageBox.warning(self, "重名", f"节点 {new} 已存在")
            return False
        # 保留压力/注入以外的键（画布布局坐标 x/y 等）
        old_props = net.nodes.get(old, {})
        props: dict = {k: v for k, v in old_props.items()
                       if k not in ("pressure", "inflow",
                                    "total_pressure", "total_temperature")}
        try:
            if text := self._edit_pressure.text().strip():
                props["pressure"] = float(text)
            if text := self._edit_p0.text().strip():
                props["total_pressure"] = float(text)
            if text := self._edit_t0.text().strip():
                props["total_temperature"] = float(text)
            if text := self._edit_inflow.text().strip():
                props["inflow"] = float(text)
        except ValueError:
            QMessageBox.warning(self, "无效", "压力/总温/注入须为数字")
            return False
        rebuilt = {new if k == old else k: props if k == old else v
                   for k, v in net.nodes.items()}
        net.nodes.clear()
        net.nodes.update(rebuilt)
        if new != old:
            for comp in net.components.values():
                if comp.upstream == old:
                    comp.upstream = new
                if comp.downstream == old:
                    comp.downstream = new
        self._doc.mark_dirty()
        self.show_node(new)
        return True

    # ------------------------------------------------------------ 元件

    def show_component(self, comp_id: str) -> None:
        self._clear()
        comp = self._doc.network.components[comp_id]
        self._comp = comp
        self._cls = type(comp)
        box = QGroupBox(f"{self._cls.__name__} {comp_id}")
        form = QFormLayout(box)
        self._edit_comp_id = QLineEdit(comp_id)
        form.addRow("元件 ID", self._edit_comp_id)
        self._edit_up = QLineEdit(comp.upstream)
        self._edit_down = QLineEdit(comp.downstream)
        form.addRow("上游节点", self._edit_up)
        form.addRow("下游节点", self._edit_down)
        self._param_editors: dict[str, tuple] = {}
        aliases = _PARAM_ALIASES.get(self._cls.__name__, {})
        for name, default, annotation in _param_specs(self._cls):
            widget, getter = _make_editor(default, annotation)
            if isinstance(widget, QLineEdit) and name in _OPTIONAL_HINTS:
                widget.setPlaceholderText(_OPTIONAL_HINTS[name])
            current = getattr(comp, aliases.get(name, name), None)
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(current))
            elif isinstance(widget, QDoubleSpinBox):
                if current is not None:
                    widget.setValue(float(current))
            elif annotation is str and current is not None:
                widget.setText(str(current))
            elif isinstance(widget, QLineEdit) and current is not None:
                # float|None 可选参数：用户显式设置过的值必须回填，
                # 否则“应用修改”后看似被清空，再应用还会丢失。
                # fd/heat_perimeter 这类自动估算值例外：继续留空，
                # 仅在占位文字中显示当前自动值，保证几何变化后可重算。
                explicit_attr = _AUTO_OPTIONAL.get(name)
                if explicit_attr is not None and not getattr(
                        comp, explicit_attr, False):
                    widget.setPlaceholderText(
                        f"留空 = 自动（当前 {float(current):.6g}）")
                else:
                    widget.setText(f"{float(current):.6g}")
            unit = _UNITS.get(name)
            label = f"{name} [{unit}]" if unit else name
            form.addRow(label, widget)
            self._param_editors[name] = (widget, getter)

        # 旋转效应组（动态属性，不进构造函数）
        rot_box = QGroupBox("旋转效应")
        rot_form = QFormLayout(rot_box)
        self._edit_r_in = QLineEdit()
        self._edit_r_in.setPlaceholderText("留空 = 不参与")
        if getattr(comp, "r_in", None) is not None:
            self._edit_r_in.setText(f"{comp.r_in:.6g}")
        rot_form.addRow("进口半径 r_in [m]", self._edit_r_in)
        self._edit_r_out = QLineEdit()
        self._edit_r_out.setPlaceholderText("留空 = 不参与")
        if getattr(comp, "r_out", None) is not None:
            self._edit_r_out.setText(f"{comp.r_out:.6g}")
        rot_form.addRow("出口半径 r_out [m]", self._edit_r_out)
        k_cor = getattr(comp, "coriolis_k", None)
        self._edit_cor = QLineEdit(
            f"{(1.0 if k_cor is None else k_cor):.6g}")
        self._edit_cor.setPlaceholderText("默认 1.0")
        rot_form.addRow("科氏系数 coriolis_k [-]", self._edit_cor)
        rot_note = QLabel("离心增压 = ½ρω²(r_out²−r_in²)，外流为正驱动；"
                          "科氏摩擦乘子 M = 1+k·(ωD_h/w)，孔板不适用。")
        rot_note.setWordWrap(True)

        note = QLabel("修改连接（上下游节点）会自动创建未注册的节点。")
        note.setWordWrap(True)
        btn = QPushButton("应用修改")
        btn.clicked.connect(self._apply_component)
        btn_copy = QPushButton("参数复制到同类元件")
        btn_copy.setToolTip(
            "将本元件的全部参数（不含 ID 与上下游连接）覆盖应用到\n"
            "所有同类型元件；自动估算值（如 fd）不会被复制成硬编码。")
        btn_copy.clicked.connect(self._copy_params_to_same_type)
        btn_row = QHBoxLayout()
        btn_row.addWidget(btn)
        btn_row.addWidget(btn_copy)
        self._layout.addWidget(box)
        self._layout.addWidget(rot_box)
        self._layout.addWidget(rot_note)
        self._layout.addWidget(note)
        self._layout.addLayout(btn_row)
        self._add_stretch()
        editors = [self._edit_comp_id, self._edit_up, self._edit_down,
                   self._edit_r_in, self._edit_r_out, self._edit_cor]
        editors += [w for w, _getter in self._param_editors.values()]
        self._begin_form("component", editors)

    def _apply_component(self) -> bool:
        net = self._doc.network
        old = self._comp.component_id
        new = self._edit_comp_id.text().strip()
        up = self._edit_up.text().strip()
        down = self._edit_down.text().strip()
        if not (new and up and down):
            QMessageBox.warning(self, "无效", "元件 ID 与上下游节点不能为空")
            return False
        if new != old and new in net.components:
            QMessageBox.warning(self, "重名", f"元件 {new} 已存在")
            return False
        params: dict = {}
        try:
            for name, (_w, getter) in self._param_editors.items():
                params[name] = getter()
        except ValueError:
            QMessageBox.warning(self, "无效", "数值参数格式错误")
            return False
        try:
            new_comp = self._cls(new, up, down, **params)
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "参数错误", str(exc))
            return False
        try:
            for key, edit in (("r_in", self._edit_r_in),
                              ("r_out", self._edit_r_out),
                              ("coriolis_k", self._edit_cor)):
                text = edit.text().strip()
                if text:
                    setattr(new_comp, key, float(text))
                else:
                    setattr(new_comp, key, None)
        except ValueError:
            QMessageBox.warning(self, "无效", "旋转参数须为数字")
            return False
        rebuilt = {new if k == old else k: new_comp if k == old else v
                   for k, v in net.components.items()}
        net.components.clear()
        net.components.update(rebuilt)
        net.add_component(new_comp)  # 确保上下游节点已注册
        self._doc.mark_dirty()
        self.show_component(new)
        return True

    def _copy_params_to_same_type(self) -> None:
        """将当前元件的全部参数覆盖应用到所有同类型元件。

        复制构造参数、旋转参数与“显式给定”标记；元件 ID 与上下游
        连接保持不变。自动估算值（fd/heat_perimeter）未显式给定时
        不复制硬编码，目标元件按各自几何重新估算。
        """
        # 面板里有未应用的输入先提交：保证复制的是当前所见
        if not self.apply_pending():
            return
        net = self._doc.network
        src = self._comp
        cls = self._cls
        targets = [c for c in net.components.values()
                   if type(c) is cls and c.component_id != src.component_id]
        if not targets:
            QMessageBox.information(
                self, "参数复制", f"没有其他 {cls.__name__} 元件可接收参数。")
            return
        aliases = _PARAM_ALIASES.get(cls.__name__, {})
        params: dict = {}
        for name, _default, _annotation in _param_specs(cls):
            attr = aliases.get(name, name)
            if hasattr(src, attr):
                params[name] = getattr(src, attr)
        rotation = {k: getattr(src, k) for k in
                    ("r_in", "r_out", "coriolis_k")
                    if getattr(src, k, None) is not None}
        explicit = {}
        for name, flag in _AUTO_OPTIONAL.items():
            if name in params and hasattr(src, flag):
                explicit[name] = bool(getattr(src, flag))
                if not explicit[name]:
                    params[name] = None  # 自动值不复制成硬编码
        ret = QMessageBox.question(
            self, "参数复制",
            f"将 {src.component_id} 的全部参数应用到其余 {len(targets)} 个"
            f"{cls.__name__} 元件？\n（元件 ID 与上下游连接保持不变）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        rebuilt: dict = {}
        try:
            for t in targets:
                new_t = cls(t.component_id, t.upstream, t.downstream, **params)
                for key, value in rotation.items():
                    setattr(new_t, key, value)
                for name, is_explicit in explicit.items():
                    flag = _AUTO_OPTIONAL.get(name)
                    if flag and hasattr(new_t, flag):
                        setattr(new_t, flag, is_explicit)
                rebuilt[t.component_id] = new_t
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "参数复制失败", str(exc))
            return
        net.components.update(rebuilt)  # 覆盖已有键：顺序与节点注册不变
        self._doc.mark_dirty()
        self.show_component(src.component_id)

    # ------------------------------------------------------------ 工质

    def show_fluid(self) -> None:
        self._clear()
        fluid = self._doc.fluid
        box = QGroupBox("工质")
        form = QFormLayout(box)
        self._edit_fluid_name = _NoWheelComboBox()
        self._edit_fluid_name.addItems(_COMMON_FLUIDS)
        if fluid.name not in _COMMON_FLUIDS:  # 兼容旧工程的自定义工质
            self._edit_fluid_name.addItem(fluid.name)
        self._edit_fluid_name.setCurrentText(fluid.name)
        form.addRow("工质", self._edit_fluid_name)
        self._edit_fluid_temp = QLineEdit(f"{fluid.temperature:.4g}")
        form.addRow("温度 [K]", self._edit_fluid_temp)
        rpm = getattr(self._doc.network, "rpm", 0.0)
        self._edit_rpm = QLineEdit(f"{rpm:.6g}")
        self._edit_rpm.setPlaceholderText("0 = 静止（不启用旋转效应）")
        form.addRow("转速 [r/min]", self._edit_rpm)
        note = QLabel("下拉选择常用工质，物性由 CoolProp 计算。\n"
                      "转速启用后，填写了内/外半径的元件计入离心增压，"
                      "管道/肋化通道计入科氏力摩擦乘子。")
        note.setWordWrap(True)
        btn = QPushButton("应用修改")
        btn.clicked.connect(self._apply_fluid)
        self._layout.addWidget(box)
        self._layout.addWidget(note)
        self._layout.addWidget(btn)
        self._add_stretch()
        self._begin_form("fluid", (
            self._edit_fluid_name, self._edit_fluid_temp, self._edit_rpm))

    def _apply_fluid(self) -> bool:
        name = self._edit_fluid_name.currentText().strip()
        try:
            temperature = float(self._edit_fluid_temp.text())
            rpm = float(self._edit_rpm.text().strip() or 0.0)
        except ValueError:
            QMessageBox.warning(self, "无效", "温度/转速须为数字")
            return False
        try:
            fluid = Fluid(name, temperature=temperature)
            _ = fluid.density  # 触发 CoolProp 校验流体名
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：CoolProp 异常弹窗提示
            QMessageBox.warning(self, "工质无效", f"CoolProp 无法计算物性：{exc}")
            return False
        self._doc.fluid = fluid
        self._doc.network.rpm = rpm
        self._doc.mark_dirty()
        self.show_fluid()
        return True
