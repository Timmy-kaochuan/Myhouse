"""管道元件：沿程阻力（Darcy-Weisbach）。"""

from flowturbine.core.components.base import Component


class Pipe(Component):
    """直管段。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 length: float, diameter: float, roughness: float = 0.0001) -> None:
        super().__init__(component_id, upstream, downstream)
        self.length = length          # m
        self.diameter = diameter      # m
        self.roughness = roughness    # m

    def pressure_drop(self, flow_rate: float) -> float:
        """TODO: 按雷诺数选摩擦因子并计算沿程压降。"""
        raise NotImplementedError
