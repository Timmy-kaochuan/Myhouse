"""FlowTurbine 算例：工程文件持久化（保存 -> 加载 -> 重算校验）。

构建环网算例，保存为 .ftproj.json 工程文件；重新加载后求解，
对比两次结果完全一致，证明序列化无损。

运行：python examples/project_demo.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flowturbine.core.fluid import Fluid
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.io.project_io import load_project, save_project

from examples.parallel_demo import build_demo_network

PROJECT_PATH = "demo_project.ftproj.json"


def main() -> None:
    water = Fluid("Water", temperature=293.15)

    # 1. 建模并保存
    net = build_demo_network()
    save_project(net, water, PROJECT_PATH)
    print("=" * 60)
    print("FlowTurbine 工程文件持久化演示")
    print("=" * 60)
    print(f"已保存工程   : {PROJECT_PATH}")

    # 2. 从文件恢复
    net2, water2 = load_project(PROJECT_PATH)
    print(f"已恢复工程   : {len(net2.nodes)} 个节点, "
          f"{len(net2.components)} 个元件, 工质 {water2.name}")

    # 3. 两次求解对比
    r1 = SteadySolver(net, water).solve()
    r2 = SteadySolver(net2, water2).solve()
    print("-" * 60)
    print(f"{'元件':<10}{'原始流量 [m3/h]':>16}{'加载后 [m3/h]':>16}")
    for cid in net.components:
        q1 = r1["components"][cid]["flow_rate"] * 3600
        q2 = r2["components"][cid]["flow_rate"] * 3600
        print(f"{cid:<10}{q1:>16.3f}{q2:>16.3f}")
    print("-" * 60)
    max_dp = max(abs(r1["node_pressures"][n] - r2["node_pressures"][n])
                 for n in net.nodes)
    print(f"节点压力最大偏差: {max_dp:.2e} Pa  -> "
          f"{'序列化无损' if max_dp < 1e-6 else '存在偏差!'}")


if __name__ == "__main__":
    main()
