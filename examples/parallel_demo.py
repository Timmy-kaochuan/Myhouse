"""FlowTurbine 算例：并联支路 + 环网（通用节点法 Newton-Raphson）。

拓扑：A→B 之间存在两条并联路径（P-002 直管 vs P-003 管道串阀门），
与上下游干管 P-001 / P-004 共同构成环网：

    supply(5 bar) ──P-001(DN80×30m)── A ──P-002(DN50×60m)──────────┐
                     │                                             │
                     └──P-003(DN50×100m)──V-001(Kv=32, 70%)──────── B ──P-004(DN80×30m)── return(3 bar)

运行：python examples/parallel_demo.py
"""

from flowturbine.core.components import Pipe, Valve
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


def build_demo_network() -> Network:
    net = Network()
    net.add_node("supply", pressure=5.0e5)
    net.add_node("return", pressure=3.0e5)
    net.add_node("A")
    net.add_node("B")
    net.add_node("C")

    net.add_component(Pipe("P-001", "supply", "A", length=30.0, diameter=0.08))
    net.add_component(Pipe("P-002", "A", "B", length=60.0, diameter=0.05))   # 路径1：直管
    net.add_component(Pipe("P-003", "A", "C", length=100.0, diameter=0.05))  # 路径2：管道+阀门
    net.add_component(Valve("V-001", "C", "B", kv=32.0, opening=0.7))
    net.add_component(Pipe("P-004", "B", "return", length=30.0, diameter=0.08))
    return net


def main() -> None:
    water = Fluid("Water", temperature=293.15)
    net = build_demo_network()

    print("=" * 66)
    print("FlowTurbine 算例：并联支路 + 环网（节点法 Newton-Raphson）")
    print("=" * 66)
    print(f"工质    : {water.name} @ {water.temperature - 273.15:.0f} °C")
    print(f"边界    : supply = 5.0 bar -> return = 3.0 bar")

    result = SteadySolver(net, water).solve()

    print("-" * 66)
    status = "收敛" if result["converged"] else "未收敛"
    print(f"求解状态 : {status}，迭代 {result['iterations']} 次，"
          f"最大节点残差 {result['residual']:.2e} m^3/s")
    print("-" * 66)

    print(f"{'节点':<10}{'压力 [bar]':>12}")
    for node, p in result["node_pressures"].items():
        print(f"{node:<10}{p / 1e5:>12.3f}")

    print("-" * 66)
    print(f"{'元件':<10}{'流量 [m3/h]':>12}{'流速 [m/s]':>12}{'压降 [kPa]':>12}")
    for cid, info in result["components"].items():
        row = f"{cid:<10}{info['flow_rate'] * 3600:>12.2f}"
        row += f"{info.get('velocity', float('nan')):>12.2f}"
        row += f"{info['pressure_drop'] / 1e3:>12.1f}"
        print(row)

    print("-" * 66)
    print("物理校验：")
    comp = result["components"]
    q1 = comp["P-001"]["flow_rate"]
    q2 = comp["P-002"]["flow_rate"]
    q3 = comp["P-003"]["flow_rate"]
    q4 = comp["P-004"]["flow_rate"]
    dp2 = comp["P-002"]["pressure_drop"]
    dp3 = comp["P-003"]["pressure_drop"]
    dpv = comp["V-001"]["pressure_drop"]

    ok1 = abs(q1 - (q2 + q3)) < 1e-9 and abs(q1 - q4) < 1e-9
    print(f"  质量守恒  : Q1 = Q2+Q3 = Q4  "
          f"({q1*3600:.2f} = {q2*3600:.2f}+{q3*3600:.2f} = {q4*3600:.2f} m3/h)"
          f"  {'PASS' if ok1 else 'FAIL'}")
    ok2 = abs(dp2 - (dp3 + dpv)) < 1e-3 * max(dp2, dp3 + dpv)
    print(f"  环能量平衡: dp(P-002) = dp(P-003)+dp(V-001)  "
          f"({dp2/1e3:.1f} = {dp3/1e3:.1f}+{dpv/1e3:.1f} kPa)"
          f"  {'PASS' if ok2 else 'FAIL'}")
    ratio = q2 / q3
    print(f"  分流比    : Q(P-002)/Q(P-003) = {ratio:.2f}"
          f"（短支路分得更多流量）")


if __name__ == "__main__":
    main()
