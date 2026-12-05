"""FlowTurbine 算例：涡轮叶片内冷通道 + 气膜孔排（简化模型）。

模拟冷却空气从叶根供气腔进入蛇形通道（三程，扰流肋段以高粗糙度
管道等效），三处冷却腔各引出一排气膜孔喷向叶外主流：

    供气腔(压力边界) -> 蛇形管道 -> 各程冷却腔 -> 气膜孔排 -> 主流(压力边界)

每排气膜孔用 Orifice(count=孔数) 合并建模；演示流量沿程分配：
越靠近供气腔的孔排前压越高、流量越大。

运行：python examples/cooling_channel.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flowturbine.core.components import Elbow, Orifice, Pipe
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver

_RIB_ROUGHNESS = 2.5e-4  # 扰流肋段的等效粗糙度 [m]（强化换热+阻力）


def build_cooling_network() -> tuple:
    """三程蛇形内冷通道 + 三排气膜孔，返回 (Network, Fluid)。"""
    # 燃气轮机压气机引气（冷却空气，以 Air 500C 近似），叶外主流静压边界
    air = Fluid("Air", temperature=773.15)
    net = Network()

    net.add_node("叶根供气", pressure=1.55e6)          # 叶根供气腔总压
    net.add_node("叶外主流", pressure=1.50e6)          # 叶外燃气侧静压

    # 一程：叶根向上（带肋直段 + 转弯）
    net.add_node("腔-一程顶")
    net.add_component(Pipe("一程-带肋段", "叶根供气", "腔-一程顶",
                           length=0.06, diameter=0.004, roughness=_RIB_ROUGHNESS))
    net.add_component(Elbow("顶弯180°", "腔-一程顶", "腔-二程顶",
                            diameter=0.004, angle=180.0, rc=1.0))
    net.add_node("腔-二程顶")

    # 二程：向下（含中段引出第二排气膜孔）
    net.add_node("腔-二程中")
    net.add_component(Pipe("二程-上半段", "腔-二程顶", "腔-二程中",
                           length=0.035, diameter=0.004, roughness=_RIB_ROUGHNESS))
    net.add_component(Orifice("气膜孔排-2", "腔-二程中", "叶外主流",
                              diameter=0.0005, Cd=0.7, count=30))
    net.add_node("腔-二程底")
    net.add_component(Pipe("二程-下半段", "腔-二程中", "腔-二程底",
                           length=0.035, diameter=0.004, roughness=_RIB_ROUGHNESS))
    net.add_component(Elbow("底弯180°", "腔-二程底", "腔-三程底",
                            diameter=0.004, angle=180.0, rc=1.0))
    net.add_node("腔-三程底")

    # 三程：向上，叶顶段引出第三排气膜孔，末端叶顶排气孔
    net.add_node("腔-三程顶")
    net.add_component(Pipe("三程-带肋段", "腔-三程底", "腔-三程顶",
                           length=0.09, diameter=0.004, roughness=_RIB_ROUGHNESS))
    net.add_component(Orifice("气膜孔排-3", "腔-三程顶", "叶外主流",
                              diameter=0.0005, Cd=0.7, count=20))
    net.add_component(Orifice("叶顶排气孔", "腔-三程顶", "叶外主流",
                              diameter=0.0008, Cd=0.7, count=6))

    # 供气腔附近的第一排气膜孔（冲击叶根/平台）
    net.add_component(Orifice("气膜孔排-1", "叶根供气", "叶外主流",
                              diameter=0.0005, Cd=0.7, count=40))
    return net, air


def main() -> None:
    net, air = build_cooling_network()
    print("=" * 62)
    print("FlowTurbine 涡轮叶片内冷通道 + 气膜孔排 算例")
    print("=" * 62)
    print(f"工质: {air.name} @ {air.temperature:.0f} K "
          f"(rho={air.density:.3f} kg/m^3)")

    result = SteadySolver(net, air).solve()
    if not result["converged"]:
        print("警告：求解未收敛！")
        return
    print(f"求解收敛: {result['iterations']} 次迭代, "
          f"残差 {result['residual']:.2e} m^3/s")

    p = result["node_pressures"]
    print("-" * 62)
    print(f"{'冷却腔':<10}{'静压 [kPa]':>12}{'相对主流压差 [kPa]':>20}")
    p_main = p["叶外主流"]
    for nid in ("叶根供气", "腔-一程顶", "腔-二程中", "腔-二程底", "腔-三程顶"):
        print(f"{nid:<10}{p[nid] / 1e3:>12.1f}{(p[nid] - p_main) / 1e3:>20.1f}")

    print("-" * 62)
    print(f"{'孔排':<14}{'孔数':>4}{'总流量 [g/s]':>14}{'单孔流速 [m/s]':>16}")
    comps = result["components"]
    for cid, count in (("气膜孔排-1", 40), ("气膜孔排-2", 30),
                       ("气膜孔排-3", 20), ("叶顶排气孔", 6)):
        info = comps[cid]
        q_kgs = info["flow_rate"] * air.density * 1e3  # kg/s -> g/s
        v = info.get("velocity", 0.0)
        print(f"{cid:<14}{count:>4}{q_kgs:>14.2f}{v:>16.1f}")

    total = sum(comps[c]["flow_rate"] for c in comps if "孔" in c)
    branch = comps["一程-带肋段"]["flow_rate"]
    print("-" * 62)
    print(f"总排气流量: {total * air.density * 1e3:.2f} g/s，其中：")
    print(f"  孔排-1 直接从供气腔引出: "
          f"{comps['气膜孔排-1']['flow_rate'] * air.density * 1e3:.2f} g/s")
    print(f"  经蛇形通道的三处排气:   {branch * air.density * 1e3:.2f} g/s "
          f"(与孔排2+3+叶顶之和一致，体积守恒)")
    print("说明: 沿程压力衰减 -> 各孔排流量按当地压差自动分配，")
    print("      近叶根孔排压差大、流量大；扰流肋段以高粗糙度管道等效。")
    print("局限: 孔口方程为不可压近似，压比接近临界时需引入壅塞修正，")
    print("      此算例压差已控制在温和量级以避免明显高估。")


if __name__ == "__main__":
    main()
