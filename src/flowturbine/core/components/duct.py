"""内部导管元件：对标 Simcenter Flomaster "Internal Duct"（Eq. 25-771~25-799）。

一维行进求解（RK4，n_internal 个内部节点等分全长、定步长）：

    连续  d(ρVA)/dx = 0                                  (25-771)
    动量  dPs/dx + ρV·dV/dx = −W/A + ρω²H·sinθ            (25-772)
    能量  ρV·dh/dx − V·dPs/dx = (Ω + W·V)/A               (25-773)
    其中  W = f·(A/D)·ρ·V|V|/2 [N/m]（壁面摩擦力/单位长度）

动量与能量联立消去 W·V（静止壁面摩擦不做功，摩擦耗散留在静焓内——
Fanno 型），得滞止能量方程：

    dT0/dx = Ω/(ṁ·cp) + ω²·H·sinθ/cp

即总温只由壁面热流 Ω 与旋转体力功改变；绝热且不旋转时 T0 沿程守恒。
连续性作为代数约束（ṁ = ρVA 定点解 V）：动量中的加速项与 dV/dx 由
连续性微分联立，理想气体耦合分母 1−M²（壅塞保护），液体不可压退化
为 dV/dx = −V·A′/A。

几何：D = 4A/P (25-769)；旋转半径 H(x) = H₀ + x·sinθ，θ 自旋转轴起测
（θ=90° 纯径向外流，sinθ<0 朝轴）；A、D 支持沿程单调表（线性插值）。

摩擦（25-774~777）：选项 1 层流 Re≤2000 f=64/Re；过渡 2000<Re≤4000
f = x·f_t+(1−x)·f_l，x=(Re−2000)/2000；湍流 Re>4000
f = 0.25/[log10(k/(3.7D)+5.74/Re^0.9)]²。选项 2 湍流定值 f_t，层流/
过渡同选项 1。选项 3 损失系数 K（FM "Compressible Flow Loss
Coefficient"）：给定 K 后整管压降按 Δp = K·ρV²/2 口径替代摩擦模型
（沿程均匀动量汇 W/A = K·ρV²/(2L)，行进积分与传热/旋转共存），
适用于以实验/CFD 总损失系数表征的导管。扇区平均 f = Σfᵢ·Xᵢ·Cf_rotᵢ
(25-780)，Cf_rot = C_f + h·(ROT²·Re)^m (25-781)，ROT = ωD/V
（选项 3 不适用，Cf_rot/扇区/粗糙度被忽略）。

传热（25-782~799）：4 类热边界——热流 q / 内壁温 T_wint / 外壁温
T_wext / 外气温 T_gext+外换热系数 h_ext（均可常值或沿程表，共用
heat_value_table）；固体层 Fourier 串联导热 q = k_n(Tnout−Tnin)/δ_n
(25-790)；内换热 Dittus-Boelter Nu = a·Re^b·Pr^c（a/b/c 可调），
扇区平均后乘旋转增强 Ch_rot = A_r + B_r·ROT^m_r + C_r·(Gr/Re²)^n_r
(25-799)，Gr = ρ²β·ω²·H·D³·ΔT/μ²，理想气体 β = 1/T_s；
q = h(T_wint − T_fluid) (25-795)；外面对流 q = h_ext(T_gext−T_wext)
(25-798)；Ω = q·湿周 [W/m]，湿周 P = 4A/D。

端口语义（求解器）：总压边界节点为滞止容器（P0 = Ps + ½ρV²，动压头
在 _duct_mass_flow 内自洽计入）；静压/内部节点端口静压 = 节点压力。
"""

import math

from scipy.optimize import brentq

from flowturbine.core.aero import is_gas
from flowturbine.core.components.base import Component
from flowturbine.core.fluid import Fluid

_FRIC_COLEBROOK = "colebrook"  # 选项 1：Colebrook-White 近似
_FRIC_FIXED = "fixed"          # 选项 2：湍流定值 f
_FRIC_LOSS_K = "loss_k"        # 选项 3：损失系数 K（FM Compressible
#                                Flow Loss Coefficient），替代摩擦

_HEAT_ADIABATIC = "adiabatic"        # 绝热
_HEAT_FLUX = "heat_flux"             # BC1：壁面热流 q″
_HEAT_WALL_INNER = "wall_inner"      # BC2：内壁温
_HEAT_WALL_OUTER = "wall_outer"      # BC3：外壁温
_HEAT_EXTERNAL_GAS = "external_gas"  # BC4：外气温 + 外换热系数

# 热边界归一化：接受 FM 手册编号 0~4 或字符串
_HEAT_BC_ALIASES = {
    0: _HEAT_ADIABATIC, 1: _HEAT_FLUX, 2: _HEAT_WALL_INNER,
    3: _HEAT_WALL_OUTER, 4: _HEAT_EXTERNAL_GAS,
}

# 进阶数据模型（不进构造函数，经 extra_state 随工程文件序列化）：
# 扇区 (湿周分数, 粗糙度)、沿程表 (x, 值)、附加固体层 (厚度, 导热)、
# 旋转摩擦/换热增强系数组
_ADVANCED_DEFAULTS = {
    "sectors": None,            # [(X_i, k_i), ...] ≤4；None=单扇区用 roughness
    "area_table": None,         # [(x, A), ...]
    "diameter_table": None,     # [(x, D), ...]
    "heat_value_table": None,   # [(x, 值), ...]（按 heat_bc 语义解释）
    "wall_layers": None,        # [(δ_n, k_n), ...] 基壁之外的附加固体层
    "rot_friction": (1.0, 0.0, 0.0),   # (C_f, h, m)   25-781
    "rot_heat": (1.0, 0.0, 0.0, 0.0, 0.0),  # (A_r, B_r, m_r, C_r, n_r) 25-799
}


def _normalize_friction_option(value) -> str:
    """摩擦选项：接受 1/2/3 或 colebrook/fixed/loss_k。"""
    if isinstance(value, bool):
        raise ValueError("friction_option 须为 1/2/3 或 colebrook/fixed/loss_k")
    if isinstance(value, int) and value in (1, 2, 3):
        return (_FRIC_COLEBROOK if value == 1
                else _FRIC_FIXED if value == 2 else _FRIC_LOSS_K)
    v = str(value).strip().lower()
    if v in ("1", _FRIC_COLEBROOK):
        return _FRIC_COLEBROOK
    if v in ("2", _FRIC_FIXED):
        return _FRIC_FIXED
    if v in ("3", _FRIC_LOSS_K, "loss_coefficient"):
        return _FRIC_LOSS_K
    raise ValueError(f"未知摩擦选项: {value}"
                     "（1/colebrook、2/fixed 或 3/loss_k）")


def _normalize_heat_bc(value) -> str:
    """热边界：接受 0~4 或字符串（25-782~789 的四类边界）。"""
    if isinstance(value, bool):
        raise ValueError("heat_bc 须为 0~4 或边界名")
    if isinstance(value, int) and value in _HEAT_BC_ALIASES:
        return _HEAT_BC_ALIASES[value]
    v = str(value).strip().lower()
    if v.isdigit() and int(v) in _HEAT_BC_ALIASES:
        return _HEAT_BC_ALIASES[int(v)]
    if v in _HEAT_BC_ALIASES.values():
        return v
    raise ValueError(f"未知热边界: {value}（0~4 或 adiabatic/heat_flux/"
                     "wall_inner/wall_outer/external_gas）")


class InternalDuct(Component):
    """内部导管（FM Internal Duct）：一维可压缩行进 + 扇区摩擦 + 传热全套。

    水力：RK4 行进积分动量/能量方程，摩擦选项 1（Colebrook-White 近似）
    或 2（湍流定值），≤4 扇区湿周分数加权，旋转 Cf_rot 增强。
    传热：4 类热边界 + 固体层串联导热 + Dittus-Boelter 内换热 + Ch_rot。
    进阶数据（扇区表/沿程表/附加固体层/旋转增强系数组）经
    extra_state()/apply_extra_state() 随工程文件序列化。
    """

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 length: float, flow_area: float, hydraulic_diameter: float,
                 friction_option: str = _FRIC_COLEBROOK,
                 roughness: float = 0.0, f_turbulent: float = 0.02,
                 loss_coefficient: float | None = None,
                 n_internal: int = 20,
                 rotation_radius: float = 0.0, rotation_angle: float = 0.0,
                 heat_bc: str = _HEAT_ADIABATIC, heat_flux: float = 0.0,
                 t_wall_inner: float | None = None,
                 t_wall_outer: float | None = None,
                 t_gas_external: float | None = None,
                 h_external: float = 0.0,
                 wall_thickness: float = 0.0,
                 wall_conductivity: float = 0.0,
                 nu_a: float = 0.023, nu_b: float = 0.8,
                 nu_c: float = 0.4) -> None:
        super().__init__(component_id, upstream, downstream)
        if length <= 0 or flow_area <= 0 or hydraulic_diameter <= 0:
            raise ValueError("要求 length>0, flow_area>0, hydraulic_diameter>0")
        if int(n_internal) < 1:
            raise ValueError("要求 n_internal>=1（RK4 内部节点数）")
        if roughness < 0 or f_turbulent <= 0:
            raise ValueError("要求 roughness>=0, f_turbulent>0")
        if loss_coefficient is not None and loss_coefficient <= 0:
            raise ValueError("loss_coefficient 须 >0（留空 = 由摩擦模型驱动）")
        if wall_thickness < 0 or wall_conductivity < 0 or h_external < 0:
            raise ValueError("要求壁厚/导热/外换热系数非负")
        if heat_flux < 0:
            raise ValueError("heat_flux 为热流密度幅值，要求非负（方向由"
                             "外气-壁温差决定时请用 external_gas 边界）")
        bc = _normalize_heat_bc(heat_bc)
        if bc == _HEAT_WALL_INNER and t_wall_inner is None:
            raise ValueError("heat_bc=wall_inner 需给定 t_wall_inner")
        if bc == _HEAT_WALL_OUTER and t_wall_outer is None:
            raise ValueError("heat_bc=wall_outer 需给定 t_wall_outer")
        if bc == _HEAT_EXTERNAL_GAS and (t_gas_external is None
                                         or h_external <= 0):
            raise ValueError("heat_bc=external_gas 需给定 t_gas_external "
                             "与 h_external>0")
        self.length = length                    # m
        self.flow_area = flow_area              # m²（沿程表缺省时的常值）
        self.hydraulic_diameter = hydraulic_diameter  # m（同上）
        self.friction_option = _normalize_friction_option(friction_option)
        if self.friction_option == _FRIC_LOSS_K and loss_coefficient is None:
            raise ValueError(
                "friction_option=loss_k（选项 3）需给定 loss_coefficient")
        if self.friction_option != _FRIC_LOSS_K and loss_coefficient \
                is not None:
            raise ValueError(
                "loss_coefficient 仅在 friction_option=loss_k（选项 3）时"
                "使用；其余选项请留空，由摩擦模型驱动")
        self.roughness = roughness              # m
        self.f_turbulent = f_turbulent          # 选项 2 湍流定值 f
        self.loss_coefficient = loss_coefficient  # 选项 3 总损失系数 K
        self.n_internal = int(n_internal)       # RK4 内部节点数（段数）
        self.rotation_radius = rotation_radius  # H₀：进口到旋转轴距离 m
        self.rotation_angle = float(rotation_angle) % 360.0  # θ [deg]
        self.heat_bc = bc
        self.heat_flux = heat_flux              # BC1 q″ [W/m²]
        self.t_wall_inner = t_wall_inner        # BC2 [K]
        self.t_wall_outer = t_wall_outer        # BC3 [K]
        self.t_gas_external = t_gas_external    # BC4 [K]
        self.h_external = h_external            # BC4 [W/(m²·K)]
        self.wall_thickness = wall_thickness    # 基壁厚度 [m]
        self.wall_conductivity = wall_conductivity  # 基壁导热 [W/(m·K)]
        self.nu_a, self.nu_b, self.nu_c = nu_a, nu_b, nu_c  # 25-791
        for name, default in _ADVANCED_DEFAULTS.items():
            setattr(self, name, default)
        self.omega = 0.0     # [rad/s] 由求解器按网络转速同步
        self.last_march: dict | None = None  # 最近一次行进剖面（诊断）

    # ------------------------------------------------------------ 进阶数据

    def extra_state(self) -> dict | None:
        """进阶数据模型（扇区/沿程表/固体层/旋转增强系数）→ 可序列化字典。"""
        state = {}
        for name, default in _ADVANCED_DEFAULTS.items():
            val = getattr(self, name)
            if val is None and default is None:
                continue
            if isinstance(val, tuple):
                val = list(val)
            if isinstance(default, tuple):
                default = list(default)
            if val != default:
                state[name] = val
        return state or None

    def apply_extra_state(self, state: dict) -> None:
        """恢复 extra_state() 保存的进阶数据（载入工程文件时调用）。"""
        for name, value in (state or {}).items():
            if name not in _ADVANCED_DEFAULTS:
                raise TypeError(f"{self.component_id}: 未知进阶参数 {name}")
            if name == "sectors":
                for frac, _k in value:
                    if not 0 < frac <= 1:
                        raise ValueError("扇区湿周分数须在 (0,1] 内")
            default = _ADVANCED_DEFAULTS[name]
            if isinstance(default, tuple):
                value = tuple(float(v) for v in value)
            elif isinstance(default, list) or (
                    isinstance(value, list) and
                    all(isinstance(row, (list, tuple)) for row in value)):
                # 结构化表数据归一化为 [(x, 值), ...] 元组行，与属性
                # 设置时的形状一致（JSON 载入为嵌套列表）
                value = [tuple(float(v) for v in row)
                         if isinstance(row, (list, tuple)) else float(row)
                         for row in value]
            setattr(self, name, value)

    # ------------------------------------------------------------ 几何

    def area_at(self, x: float) -> float:
        """沿程流通面积 [m²]（x 自 arm1 起测，表缺省为常值）。"""
        if self.area_table:
            return self._interp(self.area_table, x)
        return self.flow_area

    def _diameter_at(self, x: float) -> float:
        if self.diameter_table:
            return self._interp(self.diameter_table, x)
        return self.hydraulic_diameter

    def _h_arm(self, x: float) -> float:
        """到旋转轴距离 H(x) = H₀ + x·sinθ（25-770）。"""
        return self.rotation_radius + x * math.sin(
            math.radians(self.rotation_angle))

    def _interp(self, table, x: float) -> float:
        """沿程表线性插值（x 越界取端点值；表须按 x 升序）。"""
        if x <= table[0][0]:
            return float(table[0][1])
        if x >= table[-1][0]:
            return float(table[-1][1])
        for (x0, v0), (x1, v1) in zip(table, table[1:]):
            if x <= x1:
                w = (x - x0) / (x1 - x0) if x1 > x0 else 0.0
                return float(v0) + w * (float(v1) - float(v0))
        return float(table[-1][1])

    def _slope_at(self, table, x: float) -> float:
        """沿程表导数（中心差分）；无表时为 0。"""
        if not table:
            return 0.0
        eps = 1e-4 * self.length
        lo = self._interp(table, max(x - eps, 0.0))
        hi = self._interp(table, min(x + eps, self.length))
        denom = min(x + eps, self.length) - max(x - eps, 0.0)
        return (hi - lo) / denom if denom > 0 else 0.0

    # ------------------------------------------------------------ 摩擦

    def _f_turb(self, re: float, d: float, k: float) -> float:
        """湍流摩擦：选项 2 定值 / 选项 1 Swamee-Jain (25-776/777)。"""
        if self.friction_option == _FRIC_FIXED:
            return self.f_turbulent
        arg = k / (3.7 * d) + 5.74 / re ** 0.9
        return 0.25 / math.log10(arg) ** 2

    def _darcy_one(self, re: float, d: float, k: float) -> float:
        """单扇区 Darcy 摩擦因子（层流/过渡/湍流分段，25-774~777）。"""
        if re <= 0:
            return 0.0
        if re <= 2000.0:
            return 64.0 / re
        f_l = 64.0 / re
        if re > 4000.0:
            return self._f_turb(re, d, k)
        x = (re - 2000.0) / 2000.0
        return x * self._f_turb(re, d, k) + (1.0 - x) * f_l

    def _cf_rot(self, re: float, d: float, v: float) -> float:
        """旋转摩擦增强 Cf_rot = C_f + h·(ROT²·Re)^m (25-781)。"""
        c, h, m = self.rot_friction
        if self.omega == 0.0 or v <= 0.0 or h == 0.0:
            return c
        rot = self.omega * d / v
        return c + h * (rot * rot * re) ** m

    def _sector_friction(self, re: float, d: float, v: float) -> float:
        """扇区平均摩擦因子 f = Σfᵢ·Xᵢ·Cf_rotᵢ (25-780)。"""
        if self.sectors:
            f = sum(self._darcy_one(re, d, k) * frac
                    for frac, k in self.sectors)
        else:
            f = self._darcy_one(re, d, self.roughness)
        return f * self._cf_rot(re, d, v)

    def _friction_dp_gradient(self, re: float, d: float, v: float,
                              rho: float) -> float:
        """单位长度摩擦压降梯度 dp/dx [Pa/m]（选项 1/2 摩擦、选项 3 K 口径）。

        选项 3（损失系数 K）：dp/dx = K·ρV²/(2L)（沿程均匀动量汇，
        整管积分 Δp = K·ρV̄²/2），粗糙度/扇区/旋转增强不适用。
        """
        if self.friction_option == _FRIC_LOSS_K:
            return self.loss_coefficient * rho * v * v / (2.0 * self.length)
        return self._sector_friction(re, d, v) * rho * v * v / (2.0 * d)

    def friction(self, flow_rate: float, fluid) -> float:
        """参考摩擦因子（进口截面条件，诊断用）；选项 3 无摩擦因子返回 None。"""
        if self.friction_option == _FRIC_LOSS_K:
            return None
        v = self.velocity(flow_rate)
        re = fluid.density * v * self.hydraulic_diameter / fluid.viscosity
        return self._sector_friction(re, self.hydraulic_diameter, v)

    # ------------------------------------------------------------ 传热

    def _conduction_r(self) -> float:
        """固体层串联导热热阻 R = Σδ/k [m²·K/W]（25-790）。"""
        r = 0.0
        if self.wall_thickness > 0 and self.wall_conductivity > 0:
            r += self.wall_thickness / self.wall_conductivity
        for delta, k in (self.wall_layers or ()):
            if delta > 0 and k > 0:
                r += delta / k
        return r

    def _nusselt0(self, re: float, pr: float) -> float:
        """静止导管 Dittus-Boelter Nu₀ = a·Re^b·Pr^c (25-791)。"""
        if re <= 0:
            return 0.0
        return self.nu_a * re ** self.nu_b * pr ** self.nu_c

    def _ch_rot(self, re, d, v, t_s, t_wall, rho, mu, h_loc) -> float:
        """旋转换热增强 Ch_rot (25-799)；Gr = ρ²β·ω²·H·D³·ΔT/μ²。"""
        a, b, m, c, n = self.rot_heat
        if self.omega == 0.0 or v <= 0.0 or (b == 0.0 and c == 0.0):
            return a
        ch = a
        rot = self.omega * d / v
        if b != 0.0:
            ch += b * rot ** m
        if c != 0.0:
            beta = 1.0 / t_s if t_s > 0 else 0.0
            gr = (rho * rho * beta * self.omega ** 2 * h_loc * d ** 3
                  * abs(t_wall - t_s) / mu ** 2)
            ch += c * (gr / (re * re)) ** n
        return ch

    def _heat_value_at(self, x: float) -> float:
        """当前热边界的给定值（常值或沿程表）。"""
        if self.heat_value_table:
            return self._interp(self.heat_value_table, x)
        return {"heat_flux": self.heat_flux,
                "wall_inner": self.t_wall_inner,
                "wall_outer": self.t_wall_outer,
                "external_gas": self.t_gas_external}[self.heat_bc] or 0.0

    def _q_flux(self, x: float, t_s: float, h: float) -> float:
        """当地热流密度 q″ [W/m²]，正=流入流体 (25-782~798)。

        h 为内换热系数（含 Ch_rot）。BC3/BC4 按串联热阻网络解壁温：
        q″ = h(T_wext−T_f)/(1+hR) / q″ = (T_gext−T_f)/(1/h_ext+R+1/h)。
        """
        bc = self.heat_bc
        if bc == _HEAT_ADIABATIC:
            return 0.0
        val = self._heat_value_at(x)
        if bc == _HEAT_FLUX:
            return val
        if h <= 0.0:
            return 0.0
        r = self._conduction_r()
        if bc == _HEAT_WALL_INNER:
            return h * (val - t_s)
        if bc == _HEAT_WALL_OUTER:
            return h * (val - t_s) / (1.0 + h * r)
        h_ext = self.h_external
        if h_ext <= 0.0:
            return 0.0
        return (val - t_s) / (1.0 / h_ext + r + 1.0 / h)

    def _h_inner(self, xg, d, v, t_s, rho, mu, k_cond, pr, re, h_loc):
        """内换热系数/Nu/热流密度：先以 Nu₀ 解壁温得 ΔT 再评 Ch_rot。"""
        nu0 = self._nusselt0(re, pr)
        if nu0 <= 0.0:
            return 0.0, 0.0, 0.0
        h0 = nu0 * k_cond / d
        q0 = self._q_flux(xg, t_s, h0)
        t_wall = t_s + q0 / h0
        ch = self._ch_rot(re, d, v, t_s, t_wall, rho, mu, h_loc)
        h = h0 * ch
        nu = nu0 * ch
        q = self._q_flux(xg, t_s, h)
        return h, nu, q

    # ------------------------------------------------------------ 水力接口

    def velocity(self, flow_rate: float) -> float:
        """参考流速 [m/s]（arm1 截面）。"""
        return abs(flow_rate) / self.flow_area

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """端口压降 p_进 − p_出 [Pa]（符号随流向；含旋转体力势差）。

        液体：摩擦梯形积分 + 伯努利加速项（精确）+ 旋转势差（精确）。
        气体：行进积分（快物性口径），进口静压取物性评估压力。
        """
        if is_gas(fluid):
            mdot = fluid.density * abs(flow_rate)
            res = self.march_hydraulic(fluid.pressure, fluid.temperature,
                                       mdot, fluid,
                                       reverse=flow_rate < 0)
            return fluid.pressure - res["p_out"]
        return self._dp_liquid(abs(flow_rate), fluid,
                               reverse=flow_rate < 0)

    def _dp_liquid(self, q: float, fluid, reverse: bool) -> float:
        """不可压端口压降：p_in − p_out = 摩擦 + 加速 − 旋转势差。"""
        n = max(1, self.n_internal)
        dx = self.length / n
        sgn = -1.0 if reverse else 1.0
        sin_t = math.sin(math.radians(self.rotation_angle))
        rho, mu = fluid.density, fluid.viscosity

        def geom(xp):
            xg = xp if sgn > 0 else self.length - xp
            return xg, self.area_at(xg), self._diameter_at(xg)

        v_in = q / geom(0.0)[1]
        v_out = q / geom(self.length)[1]
        h_in = self._h_arm(geom(0.0)[0])
        h_out = self._h_arm(geom(self.length)[0])
        dp = rho * (v_out * v_out - v_in * v_in) / 2.0 \
            - 0.5 * rho * self.omega ** 2 * (h_out * h_out - h_in * h_in)
        for i in range(n):
            xg, area, d = geom((i + 0.5) * dx)
            v = q / area
            re = rho * v * d / mu if v > 0 else 0.0
            dp += self._friction_dp_gradient(re, d, v, rho) * dx
        return dp

    def flow_at(self, dp: float, fluid) -> float:
        """给定端口压差求体积流量：旋转导管正/逆向阻力不同，按符号反演。"""
        if dp == 0:
            return 0.0
        target = abs(dp)
        reverse = dp < 0
        if is_gas(fluid):
            # 气体：以行进质量流量反演（进口静压取物性评估压力）
            def g(m):
                res = self.march_hydraulic(fluid.pressure, fluid.temperature,
                                           m, fluid, reverse=reverse)
                return (fluid.pressure - res["p_out"]) - target
            hi = max(1e-12, fluid.density * self.flow_area * 1e-3)
            for _ in range(80):
                if g(hi) >= 0:
                    break
                hi *= 2.0
            else:
                raise RuntimeError(
                    f"{self.component_id}: 目标压降超出导管流量范围")
            m = brentq(g, 0.0, hi, xtol=1e-14, rtol=1e-12)
            return math.copysign(m / fluid.density, dp)

        def f(q):
            return self._dp_liquid(q, fluid, reverse) - target

        hi = max(1e-12, self.flow_area * 1e-3)
        for _ in range(80):
            if f(hi) >= 0:
                break
            hi *= 2.0
        else:
            raise RuntimeError(f"{self.component_id}: 目标压降超出导管流量范围")
        q = brentq(f, 0.0, hi, xtol=1e-14, rtol=1e-12)
        return math.copysign(q, dp)

    # ------------------------------------------------------------ 行进积分

    def march_hydraulic(self, p1: float, t01: float, mdot: float, fluid,
                        reverse: bool = False) -> dict:
        """FM 口径行进求解（快物性：气体理想气体密度+基准态 μ/cp/k）。

        p1: 行进起点（实际进口）绝对静压 [Pa]；t01: 进口总温 [K]；
        mdot: 质量流量幅值 [kg/s]（方向由 reverse 表达）。
        返回 dict：p_out/t0_out/t_s_out/v_out/rho_out/re_avg/f_avg/
        h_avg/nu_avg/q_wall/profile。

        损失系数 K 口径（选项 3）不走行进：FM 以代数式
        Δp = K·½ρ(T0,p1)·v² 处理整管压差（无进口动压头、无沿程
        物性变化与加速项，v 按进口物性），报告数值自洽于此口径。
        传热仍由 march_thermal 的行进积分承担。
        """
        if self.friction_option == _FRIC_LOSS_K:
            return self._march_loss_k(p1, t01, mdot, fluid, reverse)
        return self._march(p1, t01, mdot, fluid, reverse=reverse,
                           thermal=False)

    def _march_loss_k(self, p1: float, t01: float, mdot: float, fluid,
                      reverse: bool = False) -> dict:
        """K 口径代数解：p_out = p1 − K·½ρ_in·v²（ρ_in 按进口物性）。"""
        gas = is_gas(fluid)
        area = self.area_at(0.0 if not reverse else self.length)
        if gas:
            rho = p1 / (fluid.gas_constant * t01)
        else:
            rho = fluid.density
        v = mdot / (rho * area) if mdot > 0 else 0.0
        dp_f = self.loss_coefficient * rho * v * v / 2.0
        cp = fluid.cp
        t_s = t01 - v * v / (2.0 * cp)
        p_out = p1 - dp_f
        re = rho * v * self._diameter_at(0.0) / fluid.viscosity \
            if mdot > 0 else 0.0
        return {
            "p_out": p_out, "t0_out": t01, "t_s_out": t_s, "v_out": v,
            "rho_out": rho, "rho_in": rho,
            "re_avg": re, "f_avg": 0.0,
            "h_avg": 0.0, "nu_avg": 0.0, "q_wall": 0.0,
            "reverse": reverse,
            "profile": [[0.0, p1, t01, t_s, v],
                        [self.length, p_out, t01, t_s, v]],
        }

    def march_thermal(self, flow_rate: float, t_in: float, p_in: float,
                      fluid_name: str,
                      mdot: float | None = None):
        """温度场行进（ThermalSolver 调用）：当地 CoolProp 物性。

        FM dry node 口径：节点温度即总温，返回 ElementThermal（t_out
        为出口总温，供节点按总温混合）。零流量温度直通。
        """
        from flowturbine.core.thermal.integrator import ElementThermal

        q = float(flow_rate)
        m = abs(mdot) if mdot is not None else (
            Fluid(fluid_name, t_in, p_in).density * abs(q) if q else 0.0)
        if q == 0 or m <= 0:
            return ElementThermal(
                component_id=self.component_id, t_in=t_in, t_out=t_in,
                t_bulk=t_in, q_watt=0.0, h=None, nu=None, re=None,
                mass_flow=m)
        fluid0 = Fluid(fluid_name, t_in, p_in)
        res = self._march(p_in, t_in, m, fluid0, reverse=q < 0,
                          thermal=True, fluid_name=fluid_name)
        return ElementThermal(
            component_id=self.component_id,
            t_in=t_in, t_out=res["t0_out"],
            t_bulk=0.5 * (t_in + res["t0_out"]),
            q_watt=res["q_wall"], h=res["h_avg"], nu=res["nu_avg"],
            re=res["re_avg"], mass_flow=m)

    def _march(self, p1, t01, mdot, fluid, reverse=False, thermal=False,
               fluid_name=None) -> dict:
        """RK4 行进积分核心（行进坐标 x′ 沿流向，几何采样 xg = L−x′）。"""
        L = self.length
        n = max(1, int(self.n_internal))
        dx = L / n
        sgn = -1.0 if reverse else 1.0
        sin_t = math.sin(math.radians(self.rotation_angle))
        d_h_dx = sgn * sin_t          # dH/dx′（行进坐标）
        omega = self.omega
        gas = is_gas(fluid)
        r_gas = fluid.gas_constant
        if not thermal:
            mu_b = fluid.viscosity
            cp_b = fluid.cp
            k_b = fluid.conductivity
            pr_b = fluid.prandtl
            rho_b = fluid.density

        def props(ps, t_s):
            """(ρ, μ, cp, k, Pr)：快物性=基准态输运性质+当地密度。"""
            if not thermal:
                if gas:
                    return ps / (r_gas * t_s), mu_b, cp_b, k_b, pr_b
                return rho_b, mu_b, cp_b, k_b, pr_b
            f = Fluid(fluid_name, t_s, ps)
            return f.density, f.viscosity, f.cp, f.conductivity, f.prandtl

        def solve_v(ps, t0, area):
            """连续性定点：ṁ = ρV·A，T_s = T0 − V²/2cp，ρ = ρ(Ps,T_s)。"""
            if mdot <= 0.0:
                rho, _mu, cp_l, _k, _pr = props(ps, t0)
                return 0.0, t0, rho, cp_l
            if gas:
                v = mdot * r_gas * t0 / (ps * area)
            else:
                rho, _mu, _cp, _k, _pr = props(ps, t0)
                v = mdot / (rho * area)
            t_s = t0
            for _ in range(16):
                rho, _mu, cp_l, _k, _pr = props(ps, t_s)
                t_s = t0 - v * v / (2.0 * cp_l)
                if t_s <= 0.3 * t0:
                    raise ValueError(
                        f"{self.component_id}: 行进出现非物理静温"
                        "（马赫数过高，可能壅塞）")
                v_new = mdot / (rho * area)
                if abs(v_new - v) <= 1e-10 * max(v_new, 1e-30):
                    v = v_new
                    break
                v = 0.5 * (v + v_new)
            rho, _mu, cp_l, _k, _pr = props(ps, t_s)
            return v, t_s, rho, cp_l

        def rhs(xp, ps, t0):
            """RHS：返回 (dPs/dx′, dT0/dx′, 诊断元组)。"""
            if ps <= 0:
                raise ValueError(f"{self.component_id}: 行进出现非正静压")
            xg = xp if sgn > 0 else L - xp
            area = self.area_at(xg)
            d = self._diameter_at(xg)
            dadx = sgn * self._slope_at(self.area_table, xg)
            v, t_s, rho, cp_l = solve_v(ps, t0, area)
            _rho, mu, _cp, k_cond, pr = props(ps, t_s)
            re = rho * v * d / mu if v > 0 else 0.0
            f_darcy = 0.0 if self.friction_option == _FRIC_LOSS_K \
                else self._sector_friction(re, d, v)
            h_loc = self._h_arm(xg)
            h_in, nu, q = self._h_inner(xg, d, v, t_s, rho, mu, k_cond,
                                        pr, re, h_loc)
            p_wet = 4.0 * area / d
            # 滞止能量：dT0/dx′ = Ω/(ṁcp) + ω²·H·dH/dx′/cp（零流量无换热）
            d_t0 = (q * p_wet / (mdot * cp_l)
                    + omega * omega * h_loc * d_h_dx / cp_l) if mdot > 0 \
                else 0.0
            # 动量 RHS（不含加速项）：−W/A + ρω²H·dH/dx′
            m0 = -self._friction_dp_gradient(re, d, v, rho) \
                + rho * omega * omega * h_loc * d_h_dx
            if gas:
                # 连续性-动量联立（理想气体）：分母 1−M²（壅塞保护）
                denom = 1.0 + v * v / (cp_l * t_s) - rho * v * v / ps
                if denom <= 0.05:
                    raise ValueError(
                        f"{self.component_id}: 行进接近声速（壅塞），"
                        "导管模型限于亚声速流动")
                dvdx = v * (-m0 / ps + d_t0 / t_s - dadx / area) / denom
                d_ps = m0 - rho * v * dvdx
            else:
                dvdx = -v * dadx / area
                d_ps = m0 - rho * v * dvdx
            t_wint = t_s + q / h_in if h_in > 0 else t_s
            t_wext = t_wint + q * self._conduction_r()
            return d_ps, d_t0, (v, t_s, rho, re, f_darcy, h_in, nu, q,
                                p_wet, t_wint, t_wext)

        ps, t0 = float(p1), float(t01)
        rho0, _mu, _cp, _k, _pr = props(ps, t01)
        v0 = mdot / (rho0 * self.area_at(0.0 if sgn > 0 else L)) \
            if mdot > 0 else 0.0
        t_s0 = t01 - v0 * v0 / (2.0 * (props(ps, t01)[2]))
        profile = [[0.0, ps, t0, t_s0, v0]]
        re_sum = f_sum = h_sum = nu_sum = q_wall = 0.0
        diag_end = (0.0, t_s0, rho0, 0.0, 0.0, 0.0, 0.0, 0.0,
                    4.0 * self.area_at(0.0) / self._diameter_at(0.0),
                    t_s0, t_s0)
        for i in range(n):
            xp = i * dx
            k1p, k1t, d1 = rhs(xp, ps, t0)
            k2p, k2t, d2 = rhs(xp + 0.5 * dx, ps + 0.5 * dx * k1p,
                               t0 + 0.5 * dx * k1t)
            k3p, k3t, d3 = rhs(xp + 0.5 * dx, ps + 0.5 * dx * k2p,
                               t0 + 0.5 * dx * k2t)
            k4p, k4t, d4 = rhs(xp + dx, ps + dx * k3p, t0 + dx * k3t)
            ps += dx * (k1p + 2.0 * k2p + 2.0 * k3p + k4p) / 6.0
            t0 += dx * (k1t + 2.0 * k2t + 2.0 * k3t + k4t) / 6.0
            v_m, t_s_m, rho_m, re_m, f_m, h_m, nu_m, q_m, p_wet_m, \
                twin_m, text_m = d2
            q_wall += q_m * p_wet_m * dx
            re_sum += re_m
            f_sum += f_m
            h_sum += h_m
            nu_sum += nu_m
            diag_end = d4
            profile.append([xp + dx, ps, t0, t_s_m, v_m])
        v_e, t_s_e, rho_e, re_e, f_e, h_e, nu_e, q_e, p_wet_e, \
            twin_e, text_e = diag_end
        result = {
            "p_out": ps, "t0_out": t0, "t_s_out": t_s_e, "v_out": v_e,
            "rho_out": rho_e, "rho_in": rho0,
            "re_avg": re_sum / n, "f_avg": f_sum / n,
            "h_avg": h_sum / n, "nu_avg": nu_sum / n,
            "q_wall": q_wall, "reverse": reverse, "profile": profile,
        }
        self.last_march = result
        return result
