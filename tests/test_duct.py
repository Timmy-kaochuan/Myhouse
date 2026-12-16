"""内部导管元件测试：FM Internal Duct 算法（25-771~799）的解析验证。

基准：
- 层流/湍流 Darcy 闭式、过渡区连续性、选项 2 定值
- 零流旋转势差 Δp = ρω²(H₀L + L²/2)、变截面伯努利加速项
- 绝热 T0 守恒（Fanno）、旋转功 ΔT0 = ω²Δ(H²)/(2cp)
- BC1 ΔT0 = q″PL/(ṁcp)、BC2 恒壁温指数律、BC4 串联热阻
- 求解器集成（总压/静压边界、液体管网）、序列化往返
"""

import json
import math

import pytest

from flowturbine.core.components import InternalDuct
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.solver import ThermalSolver
from flowturbine.io.project_io import load_project_with_results, save_project

D = 0.02                      # 水力直径 [m]
A = math.pi * D * D / 4.0     # 圆管面积 [m²]
L = 2.0                       # 长度 [m]
P_WET = math.pi * D           # 湿周 [m]


def _water():
    return Fluid("Water", 300.0, 5e5)


def _air():
    return Fluid("Air", 500.0, 5e5)


def _duct(**kw):
    base = dict(length=L, flow_area=A, hydraulic_diameter=D, n_internal=40)
    base.update(kw)
    return InternalDuct("D", "a", "b", **base)


# ---------------------------------------------------------------- 摩擦

def test_laminar_darcy_closed_form():
    """层流：march 压降 == 64/Re · L/D · ½ρv²（Darcy 闭式）。"""
    water = _water()
    d = _duct(roughness=0.0)
    rho, mu = water.density, water.viscosity
    re = 1000.0
    v = re * mu / (rho * D)
    dp = d.pressure_drop(v * A, water)
    dp_closed = 64.0 / re * (L / D) * 0.5 * rho * v * v
    assert abs(dp / dp_closed - 1.0) < 1e-10


def test_turbulent_swamee_jain():
    """湍流选项 1：Swamee-Jain 闭式（k/(3.7D)+5.74/Re^0.9）。"""
    water = _water()
    k = 4.6e-5
    d = _duct(roughness=k)
    rho, mu = water.density, water.viscosity
    re = 1e5
    v = re * mu / (rho * D)
    dp = d.pressure_drop(v * A, water)
    f = 0.25 / math.log10(k / (3.7 * D) + 5.74 / re ** 0.9) ** 2
    dp_closed = f * (L / D) * 0.5 * rho * v * v
    assert abs(dp / dp_closed - 1.0) < 1e-10


def test_friction_transition_continuity():
    """过渡区连续性：f(2000)=64/2000，f(4000⁻)=f(4000⁺)=f_t。"""
    d = _duct(roughness=4.6e-5)
    water = _water()
    rho, mu = water.density, water.viscosity

    def f_of(re):
        v = re * mu / (rho * D)
        return d._sector_friction(re, D, v)

    f_l = 64.0 / 2000.0
    assert abs(f_of(2000.0) / f_l - 1.0) < 1e-12
    assert abs(f_of(1999.999) / f_l - 1.0) < 1e-4
    f_t = 0.25 / math.log10(4.6e-5 / (3.7 * D) + 5.74 / 4000.0 ** 0.9) ** 2
    assert abs(f_of(4000.0) / f_t - 1.0) < 1e-12
    assert abs(f_of(4000.001) / f_t - 1.0) < 1e-4
    # 过渡区内单调、介于两端之间
    f_mid = f_of(3000.0)
    assert f_l < f_mid < f_t


def test_friction_option2_constant():
    """选项 2：Re>4000 摩擦因子恒为 f_turbulent。"""
    d = _duct(friction_option=2, f_turbulent=0.03)
    assert d._darcy_one(1e4, D, 0.0) == 0.03
    assert d._darcy_one(1e6, D, 1e-4) == 0.03
    # 层流/过渡同选项 1
    assert abs(d._darcy_one(1000.0, D, 0.0) - 64.0 / 1000.0) < 1e-12


def test_friction_option3_loss_coefficient():
    """选项 3 损失系数 K（FM Compressible Flow Loss Coefficient）。

    Δp = K·ρv²/2 替代摩擦：等截面绝热液体闭式精确；粗糙度/扇区/
    旋转增强不适用；friction() 无摩擦因子返回 None。
    """
    water = _water()
    k = 0.4336
    d = _duct(friction_option="loss_k", loss_coefficient=k)
    rho = water.density
    q = 5e-3                       # m³/s
    v = q / A
    expect = k * rho * v * v / 2.0  # 等截面：无伯努利项，纯 K 口径
    got = d.pressure_drop(q, water)
    assert abs(got / expect - 1.0) < 1e-9
    # 解析反演一致
    assert math.isclose(d.flow_at(got, water), q, rel_tol=1e-9)
    assert math.isclose(d.flow_at(-got, water), -q, rel_tol=1e-9)
    # friction() 无摩擦因子
    assert d.friction(q, water) is None
    # 粗糙度/扇区不影响 K 口径
    d2 = _duct(friction_option="loss_k", loss_coefficient=k, roughness=1e-4)
    d2.sectors = [(0.5, 0.0), (0.5, 5e-4)]
    assert math.isclose(d2.pressure_drop(q, water), expect, rel_tol=1e-9)


def test_friction_option3_gas_march():
    """选项 3 气体行进：低压损下 p1−p_out ≈ K·ρ̄v̄²/2 + 出口动压口径自洽。"""
    air = Fluid("Air", 288.0, 1093000.0)
    k = 0.4336
    d = _duct(friction_option=3, loss_coefficient=k)
    res = d.march_hydraulic(1093000.0, 288.0, 0.0166, air)
    rho_avg = 0.5 * (res["rho_in"] + res["rho_out"])
    v_avg = 0.0166 / (rho_avg * A)
    # 行进解的摩擦压降份额 ≈ K·½ρv²（加速项随 Ma~0.02 小量修正）
    expect_dp = k * rho_avg * v_avg * v_avg / 2.0
    dp = 1093000.0 - res["p_out"]
    assert 0.85 < dp / expect_dp < 1.3
    assert res["f_avg"] == 0.0     # 选项 3 无摩擦因子


def test_friction_option3_validation():
    """选项 3 构造校验：K 必填且 >0；其余选项填 K 报错。"""
    with pytest.raises(ValueError, match="loss_coefficient"):
        _duct(friction_option="loss_k")
    with pytest.raises(ValueError, match="loss_coefficient"):
        _duct(friction_option="loss_k", loss_coefficient=0.0)
    with pytest.raises(ValueError, match="loss_coefficient"):
        _duct(friction_option=1, loss_coefficient=0.5)
    d = _duct(friction_option="loss_coefficient", loss_coefficient=1.5)
    assert d.friction_option == "loss_k"


def test_sector_averaged_friction():
    """扇区平均 f = Σfᵢ·Xᵢ（两扇区光滑/粗糙各占一半）。"""
    d = _duct(roughness=0.0)
    d.sectors = [(0.5, 0.0), (0.5, 4.6e-5)]
    re, v = 1e5, 10.0
    f_smooth = d._darcy_one(re, D, 0.0)
    f_rough = d._darcy_one(re, D, 4.6e-5)
    got = d._sector_friction(re, D, v)
    assert abs(got / (0.5 * f_smooth + 0.5 * f_rough) - 1.0) < 1e-12


def test_cf_rot_enhancement():
    """旋转摩擦增强 Cf_rot = C_f + h·(ROT²·Re)^m (25-781)。"""
    d = _duct()
    d.rot_friction = (1.0, 1e-4, 0.5)
    d.omega = 100.0
    re, v = 2e4, 20.0
    rot = 100.0 * D / v
    expect = (1.0 + 1e-4 * (rot * rot * re) ** 0.5) * \
        d._darcy_one(re, D, 0.0)
    assert abs(d._sector_friction(re, D, v) / expect - 1.0) < 1e-12
    # ω=0 退化为静止摩擦
    d.omega = 0.0
    assert abs(d._sector_friction(re, D, v) / d._darcy_one(re, D, 0.0)
               - 1.0) < 1e-12


# ---------------------------------------------------------------- 旋转势差

def test_rotation_zero_flow_pressure_rise():
    """零流 θ=90°：Δp = ρω²(H₀L + L²/2)（行进积分 vs 闭式）。"""
    water = _water()
    rho = water.density
    d = _duct(roughness=0.0, rotation_radius=0.1, rotation_angle=90.0)
    d.omega = 50.0
    res = d.march_hydraulic(5e5, 300.0, 0.0, water)
    expect = rho * 50.0 ** 2 * (0.1 * L + L * L / 2.0)
    assert abs((res["p_out"] - 5e5) / expect - 1.0) < 1e-10


def test_rotation_potential_in_pressure_drop():
    """液体压降含旋转势差（精确项）+ 摩擦：与 march 一致。"""
    water = _water()
    rho = water.density
    d = _duct(roughness=1e-5, rotation_radius=0.2, rotation_angle=90.0)
    d.omega = 80.0
    v = 3.0
    dp_q = d.pressure_drop(v * A, water)
    res = d.march_hydraulic(5e5, 300.0, rho * v * A, water)
    dp_march = 5e5 - res["p_out"]
    # 液体：两者应一致（march 的摩擦热对液体物性影响可忽略）
    assert abs(dp_q / dp_march - 1.0) < 5e-3


def test_area_taper_bernoulli():
    """变截面不可压（等 D、线性 A 表）：摩擦 + 伯努利加速项精确闭式。

    层流 64/Re、D 恒定时摩擦梯度 = 32μq/(D²·A(x))，
    ∫₀ᴸdx/A = L/(a2−A)·ln(A/a2)（A 线性）。
    """
    water = _water()
    rho, mu = water.density, water.viscosity
    a2 = 0.5 * A
    d = _duct(roughness=0.0, n_internal=200)  # 线性收缩，D 恒定
    d.area_table = [(0.0, A), (L, a2)]
    v1 = 0.03  # 层流工况（全程 Re<2000）
    v2 = v1 * A / a2
    q = v1 * A
    dp = d.pressure_drop(q, water)
    fric_exact = (32.0 * mu * q / D ** 2) * (L / (a2 - A)) \
        * math.log(a2 / A)
    dp_bern = rho * (v2 * v2 - v1 * v1) / 2.0
    assert abs(dp / (fric_exact + dp_bern) - 1.0) < 1e-6


# ---------------------------------------------------------------- 能量

def test_adiabatic_t0_conserved_gas():
    """绝热不旋转：T0 沿程守恒（Fanno 型，摩擦耗散留在静焓）。"""
    air = _air()
    d = _duct(roughness=4.6e-5, n_internal=30)
    res = d.march_hydraulic(5e5, 500.0, 0.05, air)
    assert abs(res["t0_out"] - 500.0) < 1e-8
    # 亚声速 Fanno：静压下降、流速增大 → 静温下降（h0 守恒）
    assert res["p_out"] < 5e5
    t_s_in = 500.0 - (0.05 / (air.density * A)) ** 2 / (2.0 * air.cp)
    assert res["t_s_out"] < t_s_in


def test_rotation_work_t0_rise():
    """旋转功：θ=90° 绝热时 ΔT0 = ω²Δ(H²)/(2cp)（泵功口径）。"""
    air = _air()
    cp = air.cp
    d = _duct(roughness=0.0, rotation_radius=0.1, rotation_angle=90.0,
              n_internal=30)
    d.omega = 100.0
    res = d.march_hydraulic(5e5, 500.0, 0.05, air)
    expect = 100.0 ** 2 * ((0.1 + L) ** 2 - 0.1 ** 2) / (2.0 * cp)
    assert abs((res["t0_out"] - 500.0) / expect - 1.0) < 1e-9


def test_bc1_heat_flux_t0_rise():
    """BC1 热流：ΔT0 = q″·P·L/(ṁcp)（液体，精确闭式）。"""
    water = _water()
    mdot = water.density * 0.5 * A
    d = _duct(heat_bc="heat_flux", heat_flux=1e4)
    res = d.march_hydraulic(5e5, 300.0, mdot, water)
    expect = 1e4 * P_WET * L / (mdot * water.cp)
    assert abs((res["t0_out"] - 300.0) / expect - 1.0) < 1e-9
    assert abs(res["q_wall"] - 1e4 * P_WET * L) < 1e-6


def test_bc2_constant_wall_temperature():
    """BC2 恒壁温：T_out = T_w − (T_w−T_in)·exp(−hPL/(ṁcp))。

    液体物性近似常值 → h 沿程恒定，指数律精确（容差覆盖物性微变）。
    """
    water = _water()
    mdot = water.density * 0.5 * A
    d = _duct(heat_bc="wall_inner", t_wall_inner=400.0, n_internal=50)
    res = d.march_hydraulic(5e5, 300.0, mdot, water)
    v = 0.5
    re = water.density * v * D / water.viscosity
    nu = 0.023 * re ** 0.8 * water.prandtl ** 0.4
    h = nu * water.conductivity / D
    expect = 400.0 - 100.0 * math.exp(-h * P_WET * L / (mdot * water.cp))
    assert abs(res["t0_out"] / expect - 1.0) < 2e-3


def test_bc4_series_resistance():
    """BC4：q″ = (T_g−T_f)/(1/h_ext+R+1/h)，能量守恒 ṁcpΔT0 = q″PL。"""
    water = _water()
    mdot = water.density * 0.5 * A
    d = _duct(heat_bc="external_gas", t_gas_external=600.0,
              h_external=200.0, wall_thickness=0.002,
              wall_conductivity=16.0)
    res = d.march_hydraulic(5e5, 300.0, mdot, water)
    # 能量守恒：q_wall == ṁ·cp·ΔT0（无旋转）
    q_energy = mdot * water.cp * (res["t0_out"] - 300.0)
    assert abs(res["q_wall"] / q_energy - 1.0) < 1e-5
    # 平均热流核对（h 用行进平均值，容差覆盖 h 沿程变化）
    q_avg = res["q_wall"] / (P_WET * L)
    r_cond = 0.002 / 16.0
    t_bulk = 0.5 * (300.0 + res["t0_out"])
    q_expect = (600.0 - t_bulk) / (1.0 / 200.0 + r_cond + 1.0 / res["h_avg"])
    assert abs(q_avg / q_expect - 1.0) < 5e-3


def test_bc3_outer_wall_temperature():
    """BC3：q″ = h(T_wext−T_f)/(1+hR)，壁温串联导热。"""
    water = _water()
    mdot = water.density * 0.5 * A
    d = _duct(heat_bc="wall_outer", t_wall_outer=500.0,
              wall_thickness=0.002, wall_conductivity=16.0)
    res = d.march_hydraulic(5e5, 300.0, mdot, water)
    q_energy = mdot * water.cp * (res["t0_out"] - 300.0)
    assert abs(res["q_wall"] / q_energy - 1.0) < 1e-4


def test_heat_value_table_along_axis():
    """BC1 沿程表：q″(x) 线性表的总吸热 == 梯形积分。"""
    water = _water()
    mdot = water.density * 0.5 * A
    q1, q2 = 5e3, 1.5e4
    d = _duct(heat_bc="heat_flux")
    d.heat_value_table = [(0.0, q1), (L, q2)]
    res = d.march_hydraulic(5e5, 300.0, mdot, water)
    expect = 0.5 * (q1 + q2) * P_WET * L
    assert abs(res["q_wall"] / expect - 1.0) < 1e-3


def test_ch_rot_heat_enhancement():
    """Ch_rot = A_r + B_r·ROT^m_r (25-799)：换热按系数增强。"""
    water = _water()
    mdot = water.density * 0.5 * A
    base = _duct(heat_bc="wall_inner", t_wall_inner=400.0, n_internal=50)
    r0 = base.march_hydraulic(5e5, 300.0, mdot, water)
    d = _duct(heat_bc="wall_inner", t_wall_inner=400.0, n_internal=50)
    d.omega = 300.0
    d.rot_heat = (1.0, 0.05, 1.0, 0.0, 0.0)
    r1 = d.march_hydraulic(5e5, 300.0, mdot, water)
    rot = 300.0 * D / 0.5
    ratio = 1.0 + 0.05 * rot
    # 同一壁温下热流按 Ch_rot 增强 → 出口温度趋近壁温更快
    ntu0 = r0["h_avg"] * P_WET * L / (mdot * water.cp)
    ntu1 = ntu0 * ratio
    t0 = 300.0
    e0 = 400.0 - 100.0 * math.exp(-ntu0)
    e1 = 400.0 - 100.0 * math.exp(-ntu1)
    assert abs(r0["t0_out"] / e0 - 1.0) < 2e-3
    assert abs(r1["t0_out"] / e1 - 1.0) < 2e-3


def test_thermal_march_local_props():
    """温度场行进（当地 CoolProp 物性）：能量守恒 + 干节点总温语义。"""
    water = _water()
    mdot = water.density * 0.5 * A
    d = _duct(heat_bc="heat_flux", heat_flux=1e4, n_internal=20)
    th = d.march_thermal(0.5 * A, 300.0, 5e5, "Water", mdot=mdot)
    assert abs(th.q_watt - 1e4 * P_WET * L) < 1e-3
    # ṁ·cp̄·ΔT0 == q_wall（cp 取平均静温，容差覆盖物性变化）
    cp_avg = Fluid("Water", 0.5 * (300.0 + th.t_out), 5e5).cp
    assert abs(mdot * cp_avg * (th.t_out - 300.0) / th.q_watt - 1.0) < 1e-3
    # 零流量：温度直通
    th0 = d.march_thermal(0.0, 305.0, 5e5, "Water")
    assert th0.t_out == 305.0 and th0.q_watt == 0.0


# ---------------------------------------------------------------- 求解器

def _gas_network(**duct_kw):
    net = Network()
    net.add_node("in", total_pressure=5e5, total_temperature=500.0)
    net.add_node("out", pressure=4.5e5)
    kw = dict(length=0.5, flow_area=A, hydraulic_diameter=D,
              roughness=4.6e-5, n_internal=20)
    kw.update(duct_kw)
    net.add_component(InternalDuct("D", "in", "out", **kw))
    return net


def test_gas_nodal_solve_total_pressure_boundary():
    """气体管网：进口滞止换算 + 出口静压直连（独立复算一致）。

    进口边界节点为滞止容器：Ps = P0 − ½ρV²；出口按 FM dry node 排气
    口径静压直连（动压头在腔室内耗散，P0_出口 = 出口静压）。
    """
    net = _gas_network()
    air = _air()
    r = SteadySolver(net, air).solve()
    m = r["components"]["D"]["mass_flow"]
    assert r["converged"] and m > 0
    # 独立复算：进口滞止换算迭代 + march 终点静压 == 4.5e5
    duct = net.components["D"]
    r_gas = air.gas_constant
    ps1 = 5e5
    for _ in range(8):
        rho1 = ps1 / (r_gas * 500.0)
        ps1 = 5e5 - 0.5 * rho1 * (m / (rho1 * A)) ** 2
    res = duct.march_hydraulic(ps1, 500.0, m, air)
    assert abs(res["p_out"] / 4.5e5 - 1.0) < 1e-8
    # 绝热：出口总温守恒
    assert abs(res["t0_out"] - 500.0) < 1e-8


def test_gas_nodal_reverse_flow():
    """下游高压时倒灌：负质量流量、行进反向定向、口径独立复算。

    进口（静压边界 5e5）滞止换算 Ps = P0 − ½ρV²；出口（总压边界
    4.5e5）按排气口径静压直连。
    """
    net = Network()
    net.add_node("in", total_pressure=4.5e5, total_temperature=500.0)
    net.add_node("out", pressure=5e5)
    kw = dict(length=0.5, flow_area=A, hydraulic_diameter=D,
              roughness=4.6e-5, n_internal=20)
    net.add_component(InternalDuct("D", "in", "out", **kw))
    air = _air()
    r = SteadySolver(net, air).solve()
    m = r["components"]["D"]["mass_flow"]
    assert m < 0
    duct = net.components["D"]
    r_gas = air.gas_constant
    ps1 = 5e5  # 逆向进口为静压边界节点（滞止容器，P0 = 5e5）
    for _ in range(8):
        rho1 = ps1 / (r_gas * 500.0)
        ps1 = 5e5 - 0.5 * rho1 * (abs(m) / (rho1 * A)) ** 2
    res = duct.march_hydraulic(ps1, 500.0, abs(m), air, reverse=True)
    assert abs(res["p_out"] / 4.5e5 - 1.0) < 1e-8
    assert abs(res["t0_out"] - 500.0) < 1e-8


def test_liquid_nodal_flow_at_consistency():
    """液体管网：flow_at(dp) 与 march 互相印证（流量-压降互逆）。"""
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b", pressure=4.9e5)
    net.add_component(_duct(roughness=1e-5))
    water = _water()
    r = SteadySolver(net, water).solve()
    q = r["components"]["D"]["flow_rate"]
    dp = r["node_pressures"]["a"] - r["node_pressures"]["b"]
    assert abs(net.components["D"].pressure_drop(q, water) / dp - 1.0) \
        < 1e-9


def test_solver_no_double_rotation_counting():
    """液体导管旋转只计一次：march 行进内计入，外层乘子/离心头不叠加。"""
    water = _water()
    rho = water.density
    net = Network()
    net.rpm = 9550.0  # ω ≈ 1000 rad/s
    net.add_node("a", pressure=6e5)
    net.add_node("b", pressure=5e5)
    d = _duct(roughness=1e-5, rotation_radius=0.1, rotation_angle=90.0)
    net.add_component(d)
    r = SteadySolver(net, water).solve()
    q = r["components"]["D"]["flow_rate"]
    dp = r["node_pressures"]["a"] - r["node_pressures"]["b"]
    # 直接用同一压差反演（含同样的内部旋转），应得到同一流量
    d.omega = 9550.0 * 2.0 * math.pi / 60.0
    q_direct = d.flow_at(dp, water)
    # 求解器液体路径的阻尼定点收敛容差为 1e-6·q
    assert abs(q / q_direct - 1.0) < 1e-5


def test_thermal_solver_duct_network():
    """换热-水力交替迭代：BC1 导管网络的温度场与能量守恒。"""
    net = _gas_network(heat_bc="heat_flux", heat_flux=2e4)
    ts = ThermalSolver(net, "Air", inlet_temperature=500.0,
                       reference_pressure=5e5, segments=20)
    tr = ts.solve()
    assert tr.converged
    th = tr.thermal["D"]
    # 干节点总温语义：出口节点温度 = 出口总温
    assert tr.node_temperatures["out"] == pytest.approx(th.t_out, rel=1e-12)
    # q_wall == q″·P·L（BC1 常热流精确）
    assert th.q_watt == pytest.approx(2e4 * math.pi * D * 0.5, rel=1e-6)


def test_zero_flow_no_crash():
    """零压差/零流量不崩溃。"""
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b", pressure=5e5)
    net.add_component(_duct())
    r = SteadySolver(net, _water()).solve()
    assert abs(r["components"]["D"]["flow_rate"]) < 1e-9


# ---------------------------------------------------------------- 序列化

def test_serialization_roundtrip(tmp_path):
    """工程往返：构造参数 + 进阶数据（扇区/表/固体层/旋转系数）一致。"""
    net = Network()
    net.add_node("a", pressure=5e5)
    net.add_node("b", pressure=4.9e5)
    d = _duct(roughness=1e-5, friction_option=2, f_turbulent=0.03,
              rotation_radius=0.15, rotation_angle=90.0,
              heat_bc="external_gas", t_gas_external=700.0, h_external=150.0,
              wall_thickness=0.001, wall_conductivity=20.0,
              nu_a=0.025, nu_b=0.82, nu_c=0.35)
    d.sectors = [(0.5, 0.0), (0.5, 1e-4)]
    d.area_table = [(0.0, A), (L, 0.8 * A)]
    d.wall_layers = [(0.0005, 1.2)]
    d.rot_friction = (1.0, 2e-4, 0.5)
    d.rot_heat = (1.0, 0.03, 1.0, 0.02, 0.5)
    net.add_component(d)
    path = str(tmp_path / "proj.json")
    save_project(net, _water(), path)
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    assert raw["components"][0]["type"] == "InternalDuct"
    assert raw["components"][0]["extra"]["sectors"] == [[0.5, 0.0],
                                                        [0.5, 1e-4]]
    net2, _fluid, _res, _hist = load_project_with_results(path)
    d2 = net2.components["D"]
    assert isinstance(d2, InternalDuct)
    assert d2.friction_option == "fixed"
    assert d2.heat_bc == "external_gas"
    assert d2.nu_a == pytest.approx(0.025)
    assert d2.sectors == [(0.5, 0.0), (0.5, 1e-4)]
    assert d2.area_table == [(0.0, A), (L, 0.8 * A)]
    assert d2.wall_layers == [(0.0005, 1.2)]
    assert tuple(d2.rot_friction) == (1.0, 2e-4, 0.5)
    assert tuple(d2.rot_heat) == (1.0, 0.03, 1.0, 0.02, 0.5)


def test_heat_bc_validation():
    """热边界一致性校验：缺给定值时报错。"""
    with pytest.raises(ValueError):
        _duct(heat_bc="wall_inner")
    with pytest.raises(ValueError):
        _duct(heat_bc="wall_outer")
    with pytest.raises(ValueError):
        _duct(heat_bc="external_gas", h_external=100.0)
    with pytest.raises(ValueError):
        _duct(heat_bc="external_gas", t_gas_external=600.0)
    # FM 编号归一化
    assert _duct(heat_bc=1).heat_bc == "heat_flux"
    assert _duct(heat_bc="4", t_gas_external=600.0,
                 h_external=100.0).heat_bc == "external_gas"
    assert _duct(friction_option=2).friction_option == "fixed"
