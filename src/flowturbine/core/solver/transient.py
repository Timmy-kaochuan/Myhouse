"""瞬态求解器：水锤/非恒定流（特征线法 MOC）。

参考实现：TSNet（https://github.com/glorialulu/TSNet，MIT）。
"""

from flowturbine.core.network import Network


class TransientSolver:
    """瞬态管网求解器。"""

    def __init__(self, network: Network, fluid) -> None:
        self.network = network
        self.fluid = fluid

    def solve(self, dt: float, total_time: float) -> dict:
        """时间推进求解，返回时程结果。TODO"""
        raise NotImplementedError
