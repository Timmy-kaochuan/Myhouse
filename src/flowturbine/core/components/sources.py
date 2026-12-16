"""源元件：对标 Simcenter Flomaster "Sources"（压缩源，手册 p.2581 起）。

单端口元件（single_port=True）：只有一个连接节点（upstream），无下游。

- FlowSource 流量源（FM Source: Flow）：向节点强加流量，节点压力由
  网络其余部分反算；注入流自带温度（气体为总温口径）——补齐节点
  inflow 注入无法指定注入温度的缺口（多温注入，如引气入主流）。
- PressureSource 压力源（FM Source: Pressure）：给定压力与温度，
  流量由节点连续性反算；压力可按绝对总压或静压口径给定。

与边界节点的分工：压力源是"元件化"的压力边界（画布可见、结果独立
展示、温度随源给定），求解语义与压力边界节点一致。
"""

_DIRECTIONS = ("inject", "extract")
_PRESSURE_TYPES = ("total", "static")


def _normalize_choice(value, choices, default, what):
    if value is None:
        return default
    v = str(value).strip().lower()
    if v in choices:
        return v
    raise ValueError(f"{what} 必须是 {'/'.join(choices)} 之一，得到 {value!r}")


class FlowSource:
    """流量源：强加流量，节点压力由网络反算（FM Source: Flow）。"""

    single_port = True

    def __init__(self, component_id: str, upstream: str, downstream=None,
                 mass_flow: float = 0.0, volume_flow: float = 0.0,
                 direction: str = "inject",
                 total_temperature: float | None = None,
                 temperature: float | None = None) -> None:
        # downstream 形参仅为基类签名兼容（单端口恒为 None）
        if downstream is not None:
            raise ValueError("流量源为单端口元件，不接受下游节点")
        self.component_id = component_id
        self.upstream = upstream        # 连接节点
        self.downstream = None
        self.mass_flow = float(mass_flow)      # [kg/s] 气体网络强加质量流量幅值
        self.volume_flow = float(volume_flow)  # [m³/s] 液体网络强加体积流量幅值
        self.direction = _normalize_choice(
            direction, _DIRECTIONS, "inject", "direction")
        self.total_temperature = (None if total_temperature is None
                                  else float(total_temperature))  # [K] 注入总温
        self.temperature = (None if temperature is None
                            else float(temperature))            # [K] 注入温度（液体）
        if self.mass_flow < 0.0 or self.volume_flow < 0.0:
            raise ValueError(
                f"{component_id}: 流量为幅值（非负），方向用 direction 指定")

    def signed_injection(self, is_gas: bool) -> float:
        """带符号注入量：气体 [kg/s]，液体 [m³/s]；抽出为负。"""
        value = self.mass_flow if is_gas else self.volume_flow
        return value if self.direction == "inject" else -value

    def source_temperature(self, is_gas: bool) -> float | None:
        """注入流温度 [K]：气体取总温口径，液体取温度；未给定 None。"""
        return self.total_temperature if is_gas else self.temperature


class PressureSource:
    """压力源：给定压力+温度，流量由节点连续性反算（FM Source: Pressure）。

    静压口径的 Reference Diameter 语义（FM 手册 p.2588-2589）：

    - reference_diameter 未设：给定静压 = 相邻元件臂内静压，
      节点压力被钉死为给定值（与压力边界节点一致）；
    - reference_diameter 已设：给定静压定义在**源内参考截面**上
      （按参考直径换算圆截面面积 A_ref），流体被源吸走/注入时在
      源口以 v_ref = Q/A_ref 流动，节点压力 = 源内静压 + 源臂速度头：

          p_node = p_s + ½·ρ·(Q/A_ref)²

      即节点钳位的是"参考截面滞止压力"，速度头随流量变（FM 实测：
      下游吸入源 +20/+50 Pa 偏移，反推 D_ref ≈ 15/25 mm，见
      docs/fm_manual_notes.md §2）。ρ 按源温度物性评估。
    """

    single_port = True

    def __init__(self, component_id: str, upstream: str, downstream=None,
                 pressure: float = 101325.0, pressure_type: str = "total",
                 total_temperature: float | None = None,
                 temperature: float | None = None,
                 reference_diameter: float | None = None) -> None:
        if downstream is not None:
            raise ValueError("压力源为单端口元件，不接受下游节点")
        if reference_diameter is not None and reference_diameter <= 0:
            raise ValueError("reference_diameter 须 >0（留空 = 臂内静压口径）")
        self.component_id = component_id
        self.upstream = upstream        # 连接节点
        self.downstream = None
        self.pressure = float(pressure)  # [Pa]
        self.pressure_type = _normalize_choice(
            pressure_type, _PRESSURE_TYPES, "total", "pressure_type")
        self.total_temperature = (None if total_temperature is None
                                  else float(total_temperature))  # [K]
        self.temperature = (None if temperature is None
                            else float(temperature))            # [K]（液体）
        self.reference_diameter = (None if reference_diameter is None
                                   else float(reference_diameter))  # [m]

    def source_temperature(self, is_gas: bool) -> float | None:
        """源温度 [K]：气体取总温，液体取温度；未给定返回 None。"""
        t = self.total_temperature if is_gas else self.temperature
        return t

    @property
    def reference_area(self) -> float | None:
        """参考截面面积 [m²]（FM 按圆截面换算）；未设返回 None。"""
        if self.reference_diameter is None:
            return None
        return 3.141592653589793 * self.reference_diameter ** 2 / 4.0
