"""稳态求解器：节点质量守恒 + 回路压力平衡（Newton-Raphson / Hardy-Cross）。"""

from flowturbine.core.network import Network


class SteadySolver:
    """稳态管网求解器。"""

    def __init__(self, network: Network, fluid) -> None:
        self.network = network
        self.fluid = fluid

    def solve(self) -> dict:
        """求解各元件流量与节点压力，返回结果字典。

        TODO: 组装方程组并迭代求解。
        """
        raise NotImplementedError
