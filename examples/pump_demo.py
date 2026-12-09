"""FlowTurbine 算例：泵工作点计算（泵曲线 ∩ 管路阻力曲线）。

场景：泵从 1.0 bar 吸水侧加压，经 DN65×150 m 管道送到 1.1 bar 回水侧
（泵需克服 10 kPa 静压差 + 管道摩擦）。
泵：关死扬程 20 m，额定点 40 m³/h @ 15 m，效率 0.72。
同时演示变频调速（N=0.8）对工作点的影响（相似定律）。

运行：python examples/pump_demo.py
"""

from flowturbine.core.components import Pipe, Pump
from flowturbine.core.components.pump import G
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


def build_circuit(speed: float) -> Network:
    net = Network()
    net.add_node("suction", pressure=1.0e5)
    net.add_node("return", pressure=1.1e5)
    net.add_component(Pump("PUMP", "suction", "discharge",
                           shutoff_head=20.0, rated_flow=40.0 / 3600.0,
                           rated_head=15.0, speed=speed, efficiency=0.72))
    net.add_component(Pipe("P-001", "discharge", "return",
                           length=150.0, diameter=0.065, roughness=4.6e-5))
    return net


def system_head(net: Network, water: Fluid, q: float) -> float:
    """管路阻力曲线：所需扬程 [m] = (静压差 + 管道摩擦) / ρg。"""
    dp_static = (net.nodes["return"]["pressure"]
                 - net.nodes["suction"]["pressure"])
    dp_pipe = net.components["P-001"].pressure_drop(q, water)
    return (dp_static + dp_pipe) / (water.density * G)


def solve_and_report(water: Fluid, speed: float) -> None:
    net = build_circuit(speed)
    pump: Pump = net.components["PUMP"]
    result = SteadySolver(net, water).solve()

    print("=" * 64)
    tag = "额定转速" if speed == 1.0 else f"变频 N={speed:.1f}"
    print(f"泵工作点计算（{tag}）  ——  求解{'收敛' if result['converged'] else '未收敛'}，"
          f"迭代 {result['iterations']} 次")
    print("=" * 64)

    q = result["components"]["PUMP"]["flow_rate"]
    head = pump.head(q)
    p = result["node_pressures"]
    print(f"工作点流量   : {q * 3600:7.2f} m^3/h  ({q * 1000:6.2f} L/s)")
    print(f"工作点扬程   : {head:7.2f} m")
    print(f"节点压力     : suction {p['suction']/1e5:.2f} bar -> "
          f"discharge {p['discharge']/1e5:.2f} bar -> return {p['return']/1e5:.2f} bar")
    dp_pipe = result["components"]["P-001"]["pressure_drop"]
    print(f"管道摩擦压降 : {dp_pipe/1e3:7.1f} kPa")
    print(f"水力功率     : {pump.hydraulic_power(q, water)/1e3:7.2f} kW")
    print(f"轴功率(η=0.72): {pump.shaft_power(q, water)/1e3:6.2f} kW")

    # 泵曲线 ∩ 管路阻力曲线
    print("-" * 64)
    print(f"{'Q [m3/h]':>10}{'泵扬程 [m]':>14}{'管路所需 [m]':>14}")
    q_max = pump.runout_flow()
    for i in range(6):
        qi = q_max * i / 5.0
        mark = "  <-- 工作点" if abs(qi - q) < q_max / 10 else ""
        print(f"{qi * 3600:>10.1f}{pump.head(qi):>14.2f}"
              f"{system_head(net, water, qi):>14.2f}{mark}")


def main() -> None:
    water = Fluid("Water", temperature=293.15)
    print(f"工质: {water.name} @ {water.temperature - 273.15:.0f} °C，"
          f"ρ = {water.density:.1f} kg/m^3，g = {G} m/s^2\n")
    solve_and_report(water, speed=1.0)
    print()
    solve_and_report(water, speed=0.8)


if __name__ == "__main__":
    main()
