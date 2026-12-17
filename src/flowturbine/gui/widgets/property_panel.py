"""属性面板：按选中对象（节点/元件/工质）动态生成编辑表单。

元件编辑通过元件类的构造签名自省生成参数控件，保存时重建元件对象；
参数名与属性名不一致（管件 diameter -> d_ref）沿用 project_io 的别名表。
"""

from __future__ import annotations

import inspect
import types

from PySide6.QtCore import QTimer, Signal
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
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from flowturbine.core.fluid import Fluid
from flowturbine.gui.units import bar_to_pa, c_to_k, k_to_c, pa_to_bar
from flowturbine.io.project_io import _AUTO_OPTIONAL, _PARAM_ALIASES

_SKIP = {"self", "component_id", "upstream", "downstream"}

_UNITS = {
    "length": "m", "diameter": "m", "d_ref": "m", "d_upstream": "m",
    "d_downstream": "m", "roughness": "m", "kv": "m³/h @1bar",
    "opening": "0~1", "shutoff_head": "m", "rated_flow": "m³/s",
    "rated_head": "m", "speed": "0~1", "efficiency": "0~1",
    "rc": "×D", "angle": "°", "K": "-", "Cd": "-", "count": "个",
    "hydraulic_diameter": "m", "flow_area": "m²", "eD": "-", "pe": "-",
    "aspect": "-", "n_ribbed_walls": "个", "wall_temperature": "℃",
    "heat_perimeter": "m", "correlation": "-",
    "f_turbulent": "-", "loss_coefficient": "-",
    "n_internal": "个", "rotation_radius": "m",
    "rotation_angle": "°", "heat_flux": "W/m²", "t_wall_inner": "℃",
    "t_wall_outer": "℃", "t_gas_external": "℃",
    "h_external": "W/(m²·K)", "wall_thickness": "m",
    "wall_conductivity": "W/(m·K)", "nu_a": "-", "nu_b": "-", "nu_c": "-",
    "mass_flow": "kg/s", "volume_flow": "m³/s", "pressure": "Pa",
    "total_temperature": "℃", "temperature": "℃", "pressure_type": "-",
    "direction": "-", "reference_diameter": "m",
}

# 构造函数无默认值的数值参数（新建元件时的 GUI 兜底值）。
# 注意：键只按参数名匹配，勿加各元件共名参数（如 flow_area），否则
# 会改变其他元件的占位值并破坏占位几何 lint。
_REQUIRED_DEFAULTS: dict[str, float] = {
    "length": 1.0, "diameter": 0.05, "roughness": 4.6e-5, "kv": 10.0,
    "shutoff_head": 20.0, "rated_flow": 1e-3, "rated_head": 15.0,
    "d_ref": 0.05, "d_upstream": 0.05, "d_downstream": 0.025,
}

# 枚举型字符串参数 -> 可选项（属性面板渲染为下拉框）。
# correlation 不在此列：它是动态注册库（支持自定义组），开放输入。
# 孔板 model/K 枚举已随 FM 全对齐移除（2026-12-10，唯一 FM 口径）。
_STRING_CHOICES: dict[str, tuple[str, ...]] = {
    "friction_option": ("colebrook", "fixed", "loss_k"),
    "heat_bc": ("adiabatic", "heat_flux", "wall_inner", "wall_outer",
                "external_gas"),
    "direction": ("inject", "extract"),
    "pressure_type": ("total", "static"),
}

# 以摄氏度显示/编辑、以开尔文存储的温度参数（界面 ℃ -> 存储 K）。
# total_temperature/temperature 为源元件注入温度（气体=总温口径）。
_CELSIUS_PARAMS = {"wall_temperature", "t_wall_inner", "t_wall_outer",
                   "t_gas_external", "total_temperature", "temperature"}

# 联合类型（float | None）参数的占位提示（按参数名定制，缺省为通用文案）
_PLACEHOLDERS: dict[str, str] = {}

# 参数说明（悬停提示）
_TOOLTIPS: dict[str, str] = {
    "heat_bc": "热边界类型（FM 25-782~789）：0 绝热 / 1 壁面热流 "
               "heat_flux / 2 内壁温 t_wall_inner / 3 外壁温 "
               "t_wall_outer / 4 外气温 t_gas_external + 外换热系数 "
               "h_external。固体层按壁厚+导热串联导热。",
    "friction_option": "colebrook = Colebrook-White 近似（层流 64/Re、"
                       "过渡线性插值、湍流 Swamee-Jain）；fixed = 湍流 "
                       "定值 f_turbulent（层流/过渡同 colebrook）；"
                       "loss_k = 总损失系数 K（FM Compressible Flow "
                       "Loss Coefficient，Δp=K·ρv²/2 替代摩擦，需填 "
                       "loss_coefficient）。",
    "loss_coefficient": "总损失系数 K [-]（FM Compressible Flow Loss "
                        "Coefficient）：Δp = K·ρv²/2，替代摩擦模型；"
                        "仅 friction_option=loss_k 时使用，实验/CFD "
                        "给定总损失时填入。",
    "direction": "inject = 向网络注入流量；extract = 从网络抽出流量。",
    "pressure_type": "total = 绝对总压口径（滞止容器，FM 惯例）；"
                     "static = 静压口径。",
    "reference_diameter": "FM Source: Pressure 静压口径 Reference "
                          "Diameter [m]：源给定静压位于该直径截面，"
                          "节点腔室总压 = p_s + ½ρ(Q/A_ref)²（Q 为源"
                          "供给量，求解器自洽），对应 FM 报告节点值 "
                          "= 源给定 + 源臂速度头。仅静压口径生效。",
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
    "t_wall_inner": "仅 BC2=wall_inner 需填写",
    "t_wall_outer": "仅 BC3=wall_outer 需填写",
    "t_gas_external": "仅 BC4=external_gas 需填写",
    "total_temperature": "留空 = 用网络参考总温（气体总温口径）",
    "temperature": "留空 = 用网络进口温度（液体）",
    "reference_diameter": "留空 = 纯静压（节点 = 设定值，无动压自反馈）",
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


def _make_editor(default: object, annotation: object,
                 name: str = ""):
    """按参数类型创建编辑控件，返回 (控件, 取值函数)。"""
    if name in _STRING_CHOICES:
        combo = _NoWheelComboBox()
        for option in _STRING_CHOICES[name]:
            combo.addItem(option)
        if default is not inspect.Parameter.empty and default is not None:
            idx = combo.findText(str(default))
            combo.setCurrentIndex(max(idx, 0))
        if name in _TOOLTIPS:
            combo.setToolTip(_TOOLTIPS[name])
        return combo, combo.currentText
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
        edit.setPlaceholderText(
            _PLACEHOLDERS.get(name, "留空 = 自动/默认"))
        if name in _TOOLTIPS:
            edit.setToolTip(_TOOLTIPS[name])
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
    """属性面板：显示并编辑当前选中对象；修改自动保存，无需应用按钮。"""

    modified = Signal()

    def __init__(self, doc, parent=None) -> None:
        super().__init__(parent)
        self._doc = doc
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(4, 4, 4, 4)
        # 常驻头行：校验错误提示行（_clear 只清头行之后的页面内容）。
        # 修改自动保存始终开启：输入完成（回车/焦点离开/下拉或勾选变化）
        # 即生效，校验失败时在此提示、修改保持未生效。
        self._hint = QLabel("")
        self._hint.setStyleSheet("color: #b3261e;")
        self._hint.setWordWrap(True)
        self._hint.hide()
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 2)
        header.addWidget(self._hint)
        header.addStretch(1)
        self._layout.addLayout(header)
        self._fixed_rows = 1  # 头行占的布局项数（_clear 保留）
        # 复制选择圆点的记忆：(元件类型, 参数名) -> 是否勾选
        self._radio_memory: dict[tuple[str, str], bool] = {}
        self.show_overview()

    # ------------------------------------------------------------ 视图构建

    def _clear(self) -> None:
        self._mode = None
        self._pending = False
        self._param_radios = {}
        self._hint.hide()
        # 保留常驻头行（自动应用开关），只清页面内容
        while self._layout.count() > self._fixed_rows:
            self._discard_item(self._layout.takeAt(self._fixed_rows))

    def _discard_item(self, item) -> None:
        """递归销毁布局项。

        嵌套布局不递归删除的话，其中的控件会留在面板上：每次重建都会
        多出一组控件，概览页也能看到。
        """
        w = item.widget()
        if w is not None:
            w.hide()          # 立即隐藏，避免延迟删除前叠显
            w.deleteLater()   # 保持子级，不脱离父级（否则会闪出顶层窗口）
            return
        sub = item.layout()
        if sub is not None:
            while sub.count():
                self._discard_item(sub.takeAt(0))
            sub.deleteLater()

    def _add_stretch(self) -> None:
        self._layout.addStretch(1)

    # ------------------------------------------------------------ 未应用编辑

    def _begin_form(self, mode: str, widgets) -> None:
        """记录当前表单模式，并监听用户是否改动过任何输入控件。

        必须在 setText/setValue 回填完成后调用，避免把程序化回填误判
        为用户编辑。只有真正改动过，保存/求解前才自动提交，避免重建
        元件并把未变化的结果误判为失效。

        同时把“提交型”信号接到自动保存：QLineEdit/QDoubleSpinBox 用
        editingFinished（回车/焦点离开——避免输入中途按半截值提交），
        QComboBox/QCheckBox 的变化本身就是完整值，直接触发。
        """
        self._mode = mode
        self._pending = False
        for widget in widgets:
            if isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._mark_pending)
                widget.editingFinished.connect(self._schedule_auto_apply)
            elif isinstance(widget, QComboBox):
                widget.currentTextChanged.connect(self._mark_pending)
                widget.currentTextChanged.connect(self._schedule_auto_apply)
            elif isinstance(widget, QDoubleSpinBox):
                widget.valueChanged.connect(self._mark_pending)
                widget.editingFinished.connect(self._schedule_auto_apply)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._mark_pending)
                widget.toggled.connect(self._schedule_auto_apply)

    def _mark_pending(self, *_args) -> None:
        self._pending = True

    def _schedule_auto_apply(self, *_args) -> None:
        """提交型信号触发的自动保存。

        经事件循环队列化执行：不在控件信号调用栈内改网络，同一交互
        中多个控件先后触发只提交一次。
        """
        if not self._pending:
            return
        QTimer.singleShot(0, self._run_auto_apply)

    def _run_auto_apply(self) -> None:
        """执行自动保存：不重建表单，控件与焦点保持不被打断。"""
        if not self._pending:
            return
        if self.apply_pending(rebuild=False):
            self._hint.hide()

    def _form_warning(self, title: str, text: str) -> None:
        """表单校验提示：显示在面板头部提示行（不打断输入）。"""
        self._hint.setText(f"{title}：{text}")
        self._hint.show()

    def has_pending_changes(self) -> bool:
        """当前属性页是否有尚未生效的输入。"""
        return bool(getattr(self, "_pending", False))

    def apply_pending(self, rebuild: bool = True) -> bool:
        """保存/求解前自动提交未生效的表单；无改动时不做任何事。

        rebuild=False 供修改自动保存使用：提交成功后不重建表单
        （控件保持存活，焦点与进行中的交互不被打断）；校验失败时保持
        pending，错误显示在面板头部提示行。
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
        return bool(handler(rebuild))

    def show_overview(self) -> None:
        self._clear()
        box = QGroupBox("工程概览")
        form = QFormLayout(box)
        form.addRow("工质：", QLabel(f"{self._doc.fluid.name}"
                                     f" @ {k_to_c(self._doc.fluid.temperature):.2f} ℃"))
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
        self._box = box  # 自动应用不重建表单时用于刷新标题
        form = QFormLayout(box)
        self._edit_node_id = QLineEdit(node_id)
        form.addRow("节点 ID", self._edit_node_id)
        self._edit_pressure = QLineEdit()
        self._edit_pressure.setPlaceholderText("留空 = 内部节点")
        if props.get("pressure") is not None:
            self._edit_pressure.setText(f"{pa_to_bar(props['pressure']):.6g}")
        form.addRow("静压边界 [bar]", self._edit_pressure)
        self._edit_p0 = QLineEdit()
        self._edit_p0.setPlaceholderText("留空 = 不指定")
        if props.get("total_pressure") is not None:
            self._edit_p0.setText(f"{pa_to_bar(props['total_pressure']):.6g}")
        form.addRow("总压边界 [bar]", self._edit_p0)
        self._edit_t0 = QLineEdit()
        self._edit_t0.setPlaceholderText("留空 = 不指定")
        if props.get("total_temperature") is not None:
            self._edit_t0.setText(f"{k_to_c(props['total_temperature']):.6g}")
        form.addRow("总温边界 [℃]", self._edit_t0)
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
        self._layout.addWidget(box)
        self._layout.addWidget(note)
        self._add_stretch()
        self._begin_form("node", (
            self._edit_node_id, self._edit_pressure, self._edit_p0,
            self._edit_t0, self._edit_inflow))

    def _apply_node(self, rebuild: bool = True) -> bool:
        net = self._doc.network
        old = self._node_id
        new = self._edit_node_id.text().strip()
        if not new:
            self._form_warning("无效", "节点 ID 不能为空")
            return False
        if new != old and new in net.nodes:
            self._form_warning("重名", f"节点 {new} 已存在")
            return False
        # 保留压力/注入以外的键（画布布局坐标 x/y 等）
        old_props = net.nodes.get(old, {})
        props: dict = {k: v for k, v in old_props.items()
                       if k not in ("pressure", "inflow",
                                    "total_pressure", "total_temperature")}
        try:
            if text := self._edit_pressure.text().strip():
                props["pressure"] = bar_to_pa(float(text))
            if text := self._edit_p0.text().strip():
                props["total_pressure"] = bar_to_pa(float(text))
            if text := self._edit_t0.text().strip():
                props["total_temperature"] = c_to_k(float(text))
            if text := self._edit_inflow.text().strip():
                props["inflow"] = float(text)
        except ValueError:
            self._form_warning("无效", "压力/总温/注入须为数字")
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
        if rebuild:
            self.show_node(new)
        else:
            # 自动应用路径：不重建表单，保持控件与焦点不被打断
            self._node_id = new
            self._pending = False
            self._box.setTitle(f"节点 {new}")
        return True

    # ------------------------------------------------------------ 元件

    def show_component(self, comp_id: str) -> None:
        self._clear()
        comp = self._doc.network.components[comp_id]
        self._comp = comp
        self._cls = type(comp)
        box = QGroupBox(f"{self._cls.__name__} {comp_id}")
        self._box = box  # 自动应用不重建表单时用于刷新标题
        form = QFormLayout(box)
        self._edit_comp_id = QLineEdit(comp_id)
        form.addRow("元件 ID", self._edit_comp_id)
        self._edit_up = QLineEdit(comp.upstream)
        form.addRow("上游节点", self._edit_up)
        if getattr(self._cls, "single_port", False):
            # 单端口源元件：无下游连接，展示说明而非可编辑框
            self._edit_down = None
            form.addRow("下游节点", QLabel("—（单端口元件，无需下游）"))
        else:
            self._edit_down = QLineEdit(comp.downstream)
            form.addRow("下游节点", self._edit_down)
        self._param_editors: dict[str, tuple] = {}
        self._param_radios: dict[str, QRadioButton] = {}
        aliases = _PARAM_ALIASES.get(self._cls.__name__, {})
        for name, default, annotation in _param_specs(self._cls):
            widget, getter = _make_editor(default, annotation, name)
            if isinstance(widget, QLineEdit) and name in _OPTIONAL_HINTS:
                widget.setPlaceholderText(_OPTIONAL_HINTS[name])
            current = getattr(comp, aliases.get(name, name), None)
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(current))
            elif isinstance(widget, QComboBox):
                if current is not None:
                    idx = widget.findText(str(current))
                    widget.setCurrentIndex(max(idx, 0))
            elif isinstance(widget, QDoubleSpinBox):
                if current is not None:
                    widget.setValue(float(current))
            elif annotation is str and current is not None:
                widget.setText(str(current))
            elif isinstance(widget, QLineEdit) and current is not None:
                # float|None 可选参数：用户显式设置过的值必须回填，
                # 否则提交后看似被清空，再提交还会丢失。
                # fd/heat_perimeter 这类自动估算值例外：继续留空，
                # 仅在占位文字中显示当前自动值，保证几何变化后可重算。
                explicit_attr = _AUTO_OPTIONAL.get(name)
                if explicit_attr is not None and not getattr(
                        comp, explicit_attr, False):
                    widget.setPlaceholderText(
                        f"留空 = 自动（当前 {float(current):.6g}）")
                elif name in _CELSIUS_PARAMS:  # 界面用 ℃，存储为 K
                    widget.setText(f"{k_to_c(float(current)):.6g}")
                else:
                    widget.setText(f"{float(current):.6g}")
            unit = _UNITS.get(name)
            label = f"{name} [{unit}]" if unit else name
            form.addRow(self._make_param_cell(name, label), widget)
            self._param_editors[name] = (widget, getter)

        # 旋转效应组（动态属性，不进构造函数）
        rot_box = QGroupBox("旋转效应")
        rot_form = QFormLayout(rot_box)
        self._edit_r_in = QLineEdit()
        self._edit_r_in.setPlaceholderText("留空 = 不参与")
        if getattr(comp, "r_in", None) is not None:
            self._edit_r_in.setText(f"{comp.r_in:.6g}")
        rot_form.addRow(self._make_param_cell(
            "r_in", "进口半径 r_in [m]"), self._edit_r_in)
        self._edit_r_out = QLineEdit()
        self._edit_r_out.setPlaceholderText("留空 = 不参与")
        if getattr(comp, "r_out", None) is not None:
            self._edit_r_out.setText(f"{comp.r_out:.6g}")
        rot_form.addRow(self._make_param_cell(
            "r_out", "出口半径 r_out [m]"), self._edit_r_out)
        k_cor = getattr(comp, "coriolis_k", None)
        self._edit_cor = QLineEdit(
            f"{(1.0 if k_cor is None else k_cor):.6g}")
        self._edit_cor.setPlaceholderText("默认 1.0")
        rot_form.addRow(self._make_param_cell(
            "coriolis_k", "科氏系数 coriolis_k [-]"), self._edit_cor)
        rot_note = QLabel("离心增压 = ½ρω²(r_out²−r_in²)，外流为正驱动；"
                          "科氏摩擦乘子 M = 1+k·(ωD_h/w)，孔板不适用。")
        rot_note.setWordWrap(True)

        note = QLabel("修改连接（上下游节点）会自动创建未注册的节点。\n"
                      "参数前的圆点：勾选哪些，复制到同类元件时就复制哪些。")
        note.setWordWrap(True)
        btn_copy = QPushButton("参数复制到同类元件")
        btn_copy.setToolTip(
            "将勾选的参数覆盖应用到所有同类型元件\n"
            "（ID 与上下游连接不复制；自动估算值不会被复制成硬编码）。")
        btn_copy.clicked.connect(self._copy_params_to_same_type)
        self._layout.addWidget(box)
        self._layout.addWidget(rot_box)
        self._layout.addWidget(rot_note)
        self._layout.addWidget(note)
        self._layout.addWidget(btn_copy)
        self._add_stretch()
        editors = [self._edit_comp_id, self._edit_up, self._edit_down,
                   self._edit_r_in, self._edit_r_out, self._edit_cor]
        editors = [e for e in editors if e is not None]
        editors += [w for w, _getter in self._param_editors.values()]
        self._begin_form("component", editors)

    def _make_param_cell(self, name: str, label: str) -> QWidget:
        """参数标签 + 复制选择圆点：勾选哪些参数，复制时就复制哪些。

        默认全不选——由用户点选需要复制的参数；勾选状态按
        （元件类型, 参数名）记忆，面板重建后自动恢复。
        """
        radio = QRadioButton()
        radio.setAutoExclusive(False)  # 圆点样式但允许多选
        key = (self._cls.__name__, name)
        radio.setChecked(self._radio_memory.get(key, False))
        radio.toggled.connect(
            lambda on, k=key: self._radio_memory.__setitem__(k, on))
        radio.setToolTip("勾选：复制到同类元件时包含该参数")
        text = QLabel(label)
        cell = QWidget()
        cell_l = QHBoxLayout(cell)
        cell_l.setContentsMargins(0, 0, 0, 0)
        cell_l.setSpacing(4)
        cell_l.addWidget(radio)
        cell_l.addWidget(text)
        self._param_radios[name] = radio
        return cell

    def _apply_component(self, rebuild: bool = True) -> bool:
        net = self._doc.network
        old = self._comp.component_id
        new = self._edit_comp_id.text().strip()
        up = self._edit_up.text().strip()
        single = getattr(self._cls, "single_port", False)
        down = (self._edit_down.text().strip()
                if self._edit_down is not None else "")
        if not (new and up) or (not single and not down):
            self._form_warning(
                "无效", "元件 ID 与上游节点不能为空" if single
                else "元件 ID 与上下游节点不能为空")
            return False
        if new != old and new in net.components:
            self._form_warning("重名", f"元件 {new} 已存在")
            return False
        params: dict = {}
        try:
            for name, (_w, getter) in self._param_editors.items():
                value = getter()
                if name in _CELSIUS_PARAMS and value is not None:
                    value = c_to_k(value)  # 界面 ℃ -> 存储 K
                params[name] = value
        except ValueError:
            self._form_warning("无效", "数值参数格式错误")
            return False
        try:
            # 单端口源元件不接受下游节点（构造器会拒绝非 None 值）
            new_comp = (self._cls(new, up, **params) if single
                        else self._cls(new, up, down, **params))
        except (TypeError, ValueError) as exc:
            self._form_warning("参数错误", str(exc))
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
            self._form_warning("无效", "旋转参数须为数字")
            return False
        rebuilt = {new if k == old else k: new_comp if k == old else v
                   for k, v in net.components.items()}
        net.components.clear()
        net.components.update(rebuilt)
        net.add_component(new_comp)  # 确保上下游节点已注册
        self._doc.mark_dirty()
        if rebuild:
            self.show_component(new)
        else:
            # 自动应用路径：不重建表单，保持控件与焦点不被打断
            self._comp = new_comp
            self._pending = False
            self._box.setTitle(f"{self._cls.__name__} {new}")
        return True

    def _copy_params_to_same_type(self) -> None:
        """将勾选的参数覆盖应用到所有同类型元件。

        参数前圆点决定复制范围：勾选的参数取源元件值，未勾选的
        保留目标元件自己的值。元件 ID 与上下游连接始终不复制。
        自动估算值（fd/heat_perimeter）未显式给定时按“自动”复制，
        目标元件按各自几何重新估算。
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
        src_params: dict = {}
        for name, _default, _annotation in _param_specs(cls):
            attr = aliases.get(name, name)
            if hasattr(src, attr):
                src_params[name] = getattr(src, attr)
        src_rotation = {k: getattr(src, k) for k in
                        ("r_in", "r_out", "coriolis_k")
                        if getattr(src, k, None) is not None}
        src_explicit = {}
        for name, flag in _AUTO_OPTIONAL.items():
            if name in src_params and hasattr(src, flag):
                src_explicit[name] = bool(getattr(src, flag))
        # 按参数前圆点的勾选状态确定复制范围
        sel_params = {n: v for n, v in src_params.items()
                      if self._param_radios[n].isChecked()}
        sel_rotation = {k: v for k, v in src_rotation.items()
                        if self._param_radios[k].isChecked()}
        n_sel = len(sel_params) + len(sel_rotation)
        if n_sel == 0:
            QMessageBox.information(
                self, "参数复制", "未勾选任何参数：请点选参数前的圆点。")
            return
        ret = QMessageBox.question(
            self, "参数复制",
            f"将 {n_sel} 项勾选参数应用到其余 {len(targets)} 个"
            f"{cls.__name__} 元件？\n（未勾选参数与元件 ID、上下游连接"
            "保持不变）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        rebuilt: dict = {}
        try:
            for t in targets:
                merged: dict = {}
                for name, _default, _annotation in _param_specs(cls):
                    attr = aliases.get(name, name)
                    # 勾选的取源元件值；未勾选的保留目标元件自身值
                    merged[name] = (sel_params[name] if name in sel_params
                                    else getattr(t, attr))
                new_t = cls(t.component_id, t.upstream, t.downstream, **merged)
                for key, value in sel_rotation.items():
                    setattr(new_t, key, value)
                for name, flag in _AUTO_OPTIONAL.items():
                    if not hasattr(new_t, flag):
                        continue
                    # 勾选的参数随源元件“显式/自动”状态；未勾选的
                    # 保留目标元件原状态
                    if name in sel_params:
                        setattr(new_t, flag, src_explicit.get(name, True))
                    else:
                        setattr(new_t, flag, bool(getattr(t, flag, True)))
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
        self._box = box  # 自动应用不重建表单时用于刷新标题
        form = QFormLayout(box)
        self._edit_fluid_name = _NoWheelComboBox()
        self._edit_fluid_name.addItems(_COMMON_FLUIDS)
        if fluid.name not in _COMMON_FLUIDS:  # 兼容旧工程的自定义工质
            self._edit_fluid_name.addItem(fluid.name)
        self._edit_fluid_name.setCurrentText(fluid.name)
        form.addRow("工质", self._edit_fluid_name)
        self._edit_fluid_temp = QLineEdit(f"{k_to_c(fluid.temperature):.4g}")
        form.addRow("温度 [℃]", self._edit_fluid_temp)
        rpm = getattr(self._doc.network, "rpm", 0.0)
        self._edit_rpm = QLineEdit(f"{rpm:.6g}")
        self._edit_rpm.setPlaceholderText("0 = 静止（不启用旋转效应）")
        form.addRow("转速 [r/min]", self._edit_rpm)
        note = QLabel("下拉选择常用工质，物性由 CoolProp 计算。\n"
                      "转速启用后，填写了内/外半径的元件计入离心增压，"
                      "管道/肋化通道计入科氏力摩擦乘子。")
        note.setWordWrap(True)
        self._layout.addWidget(box)
        self._layout.addWidget(note)
        self._add_stretch()
        self._begin_form("fluid", (
            self._edit_fluid_name, self._edit_fluid_temp, self._edit_rpm))

    def _apply_fluid(self, rebuild: bool = True) -> bool:
        name = self._edit_fluid_name.currentText().strip()
        try:
            temperature = c_to_k(float(self._edit_fluid_temp.text()))
            rpm = float(self._edit_rpm.text().strip() or 0.0)
        except ValueError:
            self._form_warning("无效", "温度/转速须为数字")
            return False
        try:
            fluid = Fluid(name, temperature=temperature)
            _ = fluid.density  # 触发 CoolProp 校验流体名
        except Exception as exc:  # noqa: BLE001  # GUI 边界兜底：CoolProp 异常弹窗提示
            self._form_warning("工质无效", f"CoolProp 无法计算物性：{exc}")
            return False
        self._doc.fluid = fluid
        self._doc.network.rpm = rpm
        self._doc.mark_dirty()
        if rebuild:
            self.show_fluid()
        else:
            self._pending = False
        return True
