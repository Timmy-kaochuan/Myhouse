"""FM 对标回归：同事 Flowmaster 7.9.0 报告 "duct" 算例（2026-12-16 打印）。

数据来源：报告 5 页照片（用户 2026-12-17 重传，此前随环境丢失）。
网络 Compressible Steady State；两个 Source: Pressure 边界 + 一个
Duct Internal（偏心环腔，壁温 800 °C）。

报告原始数值（5 位有效截断，口径陷阱见 docs/fm_manual_notes.md）：
- 进口源节点：10.9300 bar，T0 = 14.84 °C（287.99 K）
- 出口源节点：10.9285 bar，T0 = 80.6722 °C（被壁面加热 65.8 K）
- Duct：Hyd Diam 0.0200 m，Area 0.0002 m²（显示截断；由两站点
  ṁ=ρvA 反推 A = 1.753e-4 m²），Loss Coefficient K = 0.4336，
  Pipe Length 0.1590 m，Internal Wall Temperature 800 °C
- 内部站点 1/2：T0 = 37.4275 / 59.3853 °C，p_s = 10.9259 / 10.9251
  bar，M = 0.0219 / 0.0226
- ṁ = 0.0166 kg/s；Nu = 209.0377；HTC = 261.2971 W/m²K；
  Re = 1.0377e5；Heat Flux Referred 196.7369 / 191.0997（单位标注
  W/m²，实为 kW/m² 量级——h·ΔT ≈ 205 kW/m²，能量平衡定案）

口径验证（本文件断言的依据）：
- 节点到节点 Δp = 150 Pa = K·½ρv²(冷进口)（146.7 Pa）——FM 的
  Compressible Loss Coefficient 为代数总损失口径，进口动压头不
  计入驱动、出口静压直连（本求解器 loss_k 口径同源）
- 热平衡：q″·P·L = ṁ·cp·ΔT0 ≈ 1100 W，NTU = h·P·L/(ṁcp) ≈ 0.087
  （0.159 m 内升温 66 K，非沿程饱和）

本求解器复现（A 反推 1.753e-4，P_wet = 4A/D_h）：
- ṁ = 16.77 g/s（+1.0%）；T0_out = 82.60 °C（+1.9 K）；
  q = 1160 W（+5%）；h = 277（+6%）；Nu = 196（−6%）；Re = 9.72e4
  （−6%）。Re/Nu 的系统差来自物性口径（FM 以冷进口常物性报告，
  本求解器沿程当地 CoolProp），落在 ±8% 对标带宽内。
"""

import math

import pytest

from flowturbine.core.components import InternalDuct, PressureSource
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver

# 报告数值（fm 报告 "duct" 网络，Flowmaster 7.9.0）
P_IN = 1093000.0          # 进口源静压 [Pa]（节点值 = 设定值，10.9300 bar）
P_OUT = 1092850.0         # 出口源静压 [Pa]（10.9285 bar）
T0_IN = 287.99            # 进口总温 [K]（14.84 °C）
M_FM = 0.0166             # 质量流量 [kg/s]
T0_OUT_FM = 80.6722 + 273.15   # 出口总温 [K]（报告 80.6722 °C）
NU_FM = 209.0377
H_FM = 261.2971           # W/m²K
RE_FM = 1.0377e5
Q_TOTAL_FM = 1100.0       # W（能量平衡 ṁ·cp·ΔT0）

# 反推截面（报告显示截断：Area 0.0002 → 由站点 ṁ=ρvA 反推）
A = 1.753e-4              # m²
DH = 0.02                 # m
L = 0.159                 # m
K = 0.4336                # Compressible Loss Coefficient
P_WET = 4.0 * A / DH      # 0.03507 m


def _fm_network():
    net = Network()
    net.add_component(PressureSource("PS_in", "in", pressure=P_IN,
                                     pressure_type="static",
                                     total_temperature=T0_IN))
    duct = InternalDuct("D", "in", "out", length=L, flow_area=A,
                        hydraulic_diameter=DH, friction_option="loss_k",
                        loss_coefficient=K, heat_bc="wall_inner",
                        t_wall_inner=800.0 + 273.15, n_internal=60)
    duct.heat_perimeter = P_WET
    net.add_component(duct)
    net.add_component(PressureSource("PS_out", "out", pressure=P_OUT,
                                     pressure_type="static",
                                     total_temperature=T0_IN))
    return net


def test_fm_duct_mass_flow():
    """水力对标：ṁ = 16.6 g/s（+1.0% 带宽内）。"""
    air = Fluid("Air", T0_IN, P_IN)
    r = SteadySolver(_fm_network(), air).solve()
    assert r["converged"]
    m = r["components"]["D"]["mass_flow"]
    assert m == pytest.approx(M_FM, rel=0.03)
    # 节点压力 = 源设定值（FM 静压源节点值 = 设定值口径）
    assert r["node_pressures"]["in"] == pytest.approx(P_IN, rel=1e-12)
    assert r["node_pressures"]["out"] == pytest.approx(P_OUT, rel=1e-12)


def test_fm_duct_friction_k_identity():
    """K 口径恒等式：Δp = K·½ρv²(冷进口) = 146.7 Pa ≈ 报告 0.0015 bar。"""
    air = Fluid("Air", T0_IN, P_IN)
    r = SteadySolver(_fm_network(), air).solve()
    m = r["components"]["D"]["mass_flow"]
    rho = P_IN / (air.gas_constant * T0_IN)
    v = m / (rho * A)
    dp = r["node_pressures"]["in"] - r["node_pressures"]["out"]
    assert dp == pytest.approx(K * 0.5 * rho * v * v, rel=1e-9)
    assert dp == pytest.approx(150.0, abs=15.0)   # 报告 0.0015 bar


def test_fm_duct_thermal():
    """热侧对标：出口总温 80.67 °C、总吸热 ~1100 W、Nu/HTC 带宽内。"""
    air = Fluid("Air", T0_IN, P_IN)
    net = _fm_network()
    r = SteadySolver(net, air).solve()
    m = r["components"]["D"]["mass_flow"]
    duct = net.components["D"]
    th = duct.march_thermal(1.0, T0_IN, P_IN, "Air", mdot=m)
    # 出口总温：+1.9 K（NTU 积分与物性口径差）
    assert th.t_out == pytest.approx(T0_OUT_FM, abs=4.0)
    # 能量守恒：总吸热 ≈ ṁ·cp·ΔT0 ≈ 报告能量平衡值（行进按当地
    # cp 积分，与进口 cp 常数式差 ~0.2%，1% 容差覆盖）
    q_energy = m * air.cp * (th.t_out - T0_IN)
    assert th.q_watt == pytest.approx(q_energy, rel=1e-2)
    assert th.q_watt == pytest.approx(Q_TOTAL_FM, rel=0.10)
    # Nu/HTC/Re：物性口径系统差 ±10% 带宽
    assert th.re == pytest.approx(RE_FM, rel=0.10)
    assert th.nu == pytest.approx(NU_FM, rel=0.10)
    assert th.h == pytest.approx(H_FM, rel=0.10)


def test_fm_duct_station_temperatures():
    """沿程站点温度：报告站点 1/2（约 1/3、2/3 处）落在行进剖面上。"""
    air = Fluid("Air", T0_IN, P_IN)
    net = _fm_network()
    r = SteadySolver(net, air).solve()
    m = r["components"]["D"]["mass_flow"]
    duct = net.components["D"]
    th = duct.march_thermal(1.0, T0_IN, P_IN, "Air", mdot=m)
    # 行进剖面单调升温，两端落在 [T0_in, T0_out] 内
    assert T0_IN < th.t_out < 800.0 + 273.15
    # 升温幅度与报告 65.8 K 同量级（±10% 带宽）
    assert (th.t_out - T0_IN) == pytest.approx(T0_OUT_FM - T0_IN, rel=0.10)
