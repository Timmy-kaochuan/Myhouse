"""FlowTurbine 换热算例：肋化内冷通道温度场 + 外部壁温迭代接入。

两程蛇形冷却通道（90° 横肋，Han 1988 关联式），第二程中段引出一排
气膜孔。演示三件事：

1. RibbedChannel 元件：肋参数 e/D、p/e、alpha 直接进关联式；
2. ThermalSolver：水力-换热交替迭代，输出各元件出口温度/h/Nu/换热量；
3. 外部壁温迭代：壁温是元件输入属性，由外部流程（如叶壁热平衡程序）
   每轮更新后重算——本例用一个简化的壁温更新律模拟该流程。

运行：python examples/thermal_channel.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flowturbine.core.components import Orifice, RibbedChannel
from flowturbine.core.network import Network
from flowturbine.core.thermal import ThermalSolver

_TIN = 700.0     # 冷却空气进口温度 [K]
_PIN = 1.55e6    # 叶根供气总压 [Pa]
_POUT = 1.50e6   # 叶外主流静压 [Pa]
_KW = {"hydraulic_diameter": 0.010, "flow_area": 1e-4,
       "eD": 0.0625, "pe": 10.0, "angle": 90.0, "aspect": 1.0,
       "n_ribbed_walls": 2, "correlation": "han_1988_orthogonal"}


def build_thermal_network() -> Network:
    """供气 -> 一程(带肋) -> 转向 -> 二程(带肋)+气膜孔 -> 叶外。"""
    net = Network()
    net.add_node("供气腔", pressure=_PIN)
    net.add_node("叶外主流", pressure=_POUT)
    net.add_node("一程顶")
    net.add_node("二程中")

    net.add_component(RibbedChannel("一程", "供气腔", "一程顶",
                                    length=0.08, wall_temperature=950.0, **_KW))
    net.add_component(RibbedChannel("二程", "一程顶", "二程中",
                                    length=0.08, wall_temperature=920.0, **_KW))
    net.add_component(Orifice("气膜孔排", "二程中", "叶外主流",
                              diameter=0.0005, Cd=0.7, count=30))
    return net


def print_state(res) -> None:
    for cid in ("一程", "二程", "气膜孔排"):
        r = res.components[cid]
        if r.get("h") is None:
            print(f"  {cid:<6} 流量 {r['mass_flow']*1e3:7.2f} g/s "
                  f"T_in->T_out {r['t_in']:.1f}->{r['t_out']:.1f} K（无换热）")
            continue
        print(f"  {cid:<6} 流量 {r['mass_flow']*1e3:7.2f} g/s  "
              f"T_in->T_out {r['t_in']:.1f}->{r['t_out']:.1f} K  "
              f"h={r['h']:7.1f} W/m²K  Nu={r['nu']:6.1f}  "
              f"Q={r['q_watt']:6.1f} W")


def main() -> None:
    net = build_thermal_network()
    print("=" * 66)
    print("FlowTurbine 肋化内冷通道换热算例（Han 1988 关联式）")
    print("=" * 66)

    # -------- 外部壁温迭代流程：壁温由外部给出，每轮更新后重算 --------
    for round_i in range(1, 4):
        tw1 = net.components["一程"].wall_temperature
        tw2 = net.components["二程"].wall_temperature
        solver = ThermalSolver(net, "Air", inlet_temperature=_TIN,
                               reference_pressure=0.5 * (_PIN + _POUT),
                               segments=20, max_outer=10)
        res = solver.solve()
        print(f"\n第 {round_i} 轮（壁温: 一程 {tw1:.0f} K / 二程 {tw2:.0f} K）")
        print(f"  外迭代收敛: {res.converged}，{res.outer_iterations} 轮")
        print_state(res)

        # ---- 这里是外部流程的接入点：读结果 -> 更新壁温 ----
        # 示例更新律：壁温随当地流体温度漂移（真实场景由叶壁热平衡给出）
        for cid, drift in (("一程", 5.0), ("二程", 5.0)):
            comp = net.components[cid]
            comp.wall_temperature += drift
            _ = res.node_temperatures  # 节点混合温度同样可读

    print("\n说明: 壁温是元件输入属性（comp.wall_temperature），")
    print("      FlowTurbine 不做壁面热平衡迭代；每轮重算输出 h/Nu/Q")
    print("      供外部流程更新壁温，循环由用户驱动。")
    print("      关联式系数可用 CorrelationLibrary.load_json 注册覆盖。")


if __name__ == "__main__":
    main()
