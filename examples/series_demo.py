"""FlowTurbine 试点算例：串联管网稳态计算。

场景：供水管路 —— 两个压力边界之间，一段 DN50 直管（100 m 商业钢管）
串联一个旁通阀（Kv=25，开度 60%），工质为 20 °C 水。

运行：python examples/series_demo.py
"""

from flowturbine.core.components import Pipe, Valve
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


def build_demo_network() -> Network:
    net = Network()
    # 压力边界节点
    net.add_node("supply", pressure=5.0e5)   # 5 bar
    net.add_node("return", pressure=3.0e5)   # 3 bar
    # 元件：DN50 x 100 m 商业钢管 + Kv=25 阀门（60% 开度）
    net.add_component(Pipe("P-001", "supply", "junction",
                           length=100.0, diameter=0.05, roughness=4.6e-5))
    net.add_component(Valve("V-001", "junction", "return",
                            kv=25.0, opening=0.6))
    return net


def main() -> None:
    water = Fluid("Water", temperature=293.15)
    net = build_demo_network()

    print("=" * 62)
    print("FlowTurbine 试点算例：DN50 管道 + 阀门 串联回路（20 °C 水）")
    print("=" * 62)
    print(f"工质        : {water.name} @ {water.temperature - 273.15:.0f} °C")
    print(f"  密度      : {water.density:.1f} kg/m^3")
    print(f"  动力粘度  : {water.viscosity:.3e} Pa·s")
    print(f"边界压力    : supply = {net.nodes['supply']['pressure']/1e5:.1f} bar"
          f" -> return = {net.nodes['return']['pressure']/1e5:.1f} bar")

    result = SteadySolver(net, water).solve_series("supply", "return")

    q = result["flow_rate"]
    print("-" * 62)
    print(f"解得回路流量: {q*3600:.2f} m^3/h  ({q*1000:.2f} L/s)")
    print("-" * 62)
    header = f"{'元件':<8}{'压降 [kPa]':>12}{'流速 [m/s]':>12}{'摩擦因子':>12}"
    print(header)
    for comp_id, info in result["components"].items():
        row = f"{comp_id:<8}{info['pressure_drop']/1e3:>12.1f}"
        row += f"{info.get('velocity', float('nan')):>12.2f}"
        row += f"{info.get('friction_factor', float('nan')):>12.4f}"
        print(row)
    print("-" * 62)
    dp_sum = sum(v["pressure_drop"] for v in result["components"].values())
    print(f"元件压降合计: {dp_sum/1e3:.1f} kPa  vs 边界压差 "
          f"{result['pressure_drop_total']/1e3:.1f} kPa")


if __name__ == "__main__":
    main()
