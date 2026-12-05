"""FlowTurbine 算例：管件库（弯头/三通/变径/出入口）局部阻力计算。

场景：容器 → 锐边入口 → DN80×15m（含 90°、45° 弯头与直通三通）→
锥形渐缩变径 80→50 → 调节阀 → DN50×10m → 出口排入容器。
对比"含管件"与"仅直管+阀"两种情况，量化管件局部阻力的贡献。

运行：python examples/fittings_demo.py
"""

from flowturbine.core.components import (
    Elbow,
    Entrance,
    Exit,
    Pipe,
    Reducer,
    Tee,
    Valve,
)
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver


def build_network(with_fittings: bool) -> Network:
    """构建算例管网。with_fittings=False 时仅保留直管与阀门。"""
    net = Network()
    net.add_node("tank_in", pressure=4.0e5)
    net.add_node("tank_out", pressure=1.0e5)

    if with_fittings:
        net.add_component(Entrance("IN", "tank_in", "n1", diameter=0.08))
        net.add_component(Pipe("P-080", "n1", "n2", length=15.0, diameter=0.08))
        net.add_component(Elbow("EL-90", "n2", "n2a", diameter=0.08, angle=90.0))
        net.add_component(Elbow("EL-45", "n2a", "n2b", diameter=0.08, angle=45.0))
        net.add_component(Tee("TEE", "n2b", "n3", diameter=0.08))    # 直通
        net.add_component(Reducer("RED", "n3", "n3a", d_upstream=0.08,
                                  d_downstream=0.05, angle=30.0))
        net.add_component(Valve("V-001", "n3a", "n4", kv=60.0, opening=1.0))
        net.add_component(Pipe("P-050", "n4", "n5", length=10.0, diameter=0.05))
        net.add_component(Exit("OUT", "n5", "tank_out", diameter=0.05))
    else:
        net.add_component(Pipe("P-080", "tank_in", "nj",
                               length=15.0, diameter=0.08))
        net.add_component(Valve("V-001", "nj", "nf", kv=60.0, opening=1.0))
        net.add_component(Pipe("P-050", "nf", "tank_out",
                               length=10.0, diameter=0.05))
    return net


def main() -> None:
    water = Fluid("Water", temperature=293.15)
    print("=" * 70)
    print("FlowTurbine 算例：管件局部阻力（容器 → DN80 → 变径 DN50 → 容器）")
    print("=" * 70)
    print(f"工质: {water.name} @ {water.temperature - 273.15:.0f} °C，"
          f"边界 4.0 bar -> 1.0 bar\n")

    net_fit = build_network(with_fittings=True)
    res_fit = SteadySolver(net_fit, water).solve_series("tank_in", "tank_out")
    net_bare = build_network(with_fittings=False)
    res_bare = SteadySolver(net_bare, water).solve_series("tank_in", "tank_out")

    q_fit, q_bare = res_fit["flow_rate"], res_bare["flow_rate"]
    print(f"{'工况':<14}{'流量 [m3/h]':>12}{'总压降 [kPa]':>14}")
    print(f"{'仅直管+阀':<14}{q_bare * 3600:>12.1f}"
          f"{res_bare['pressure_drop_total'] / 1e3:>14.1f}")
    print(f"{'含管件+阀':<14}{q_fit * 3600:>12.1f}"
          f"{res_fit['pressure_drop_total'] / 1e3:>14.1f}")

    print("-" * 70)
    print("含管件工况元件明细（K = 阻力系数）：")
    print(f"{'元件':<10}{'类型':<12}{'K':>8}{'压降 [kPa]':>12}{'流速 [m/s]':>12}")
    for cid, info in res_fit["components"].items():
        comp = net_fit.components[cid]
        k = getattr(comp, "K", float("nan"))
        row = f"{cid:<10}{type(comp).__name__:<12}{k:>8.3f}"
        row += f"{info['pressure_drop'] / 1e3:>12.1f}"
        row += f"{info.get('velocity', float('nan')):>12.2f}"
        print(row)

    dp_fittings = sum(info["pressure_drop"] for cid, info in
                      res_fit["components"].items()
                      if hasattr(net_fit.components[cid], "K")
                      and cid != "V-001")
    print("-" * 70)
    print(f"管件局部阻力合计（阀门外）: {dp_fittings / 1e3:.1f} kPa")
    print(f"流量对比: 含管件 {q_fit * 3600:.1f} vs 仅直管 {q_bare * 3600:.1f} m^3/h"
          f"（管件使输送能力下降 {(1 - q_fit / q_bare) * 100:.0f}%）")


if __name__ == "__main__":
    main()
