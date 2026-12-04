"""阀门元件：局部阻力系数 / 开度特性。"""

from flowturbine.core.components.base import Component


class Valve(Component):
    """阀门（可调开度）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 kv: float, opening: float = 1.0) -> None:
        super().__init__(component_id, upstream, downstream)
        self.kv = kv          # 流量系数
        self.opening = opening  # 0~1

    def pressure_drop(self, flow_rate: float) -> float:
        """TODO: 按开度修正 kv 后计算压降。"""
        raise NotImplementedError
