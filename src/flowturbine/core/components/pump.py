"""泵元件：扬程-流量特性曲线（正式版实现）。"""

from flowturbine.core.components.base import Component


class Pump(Component):
    """离心泵（特性曲线 H = f(Q)）。"""

    def __init__(self, component_id: str, upstream: str, downstream: str,
                 rated_flow: float, rated_head: float) -> None:
        super().__init__(component_id, upstream, downstream)
        self.rated_flow = rated_flow  # m^3/s
        self.rated_head = rated_head  # m

    def head(self, flow_rate: float) -> float:
        """由特性曲线插值得到扬程 [m]。TODO"""
        raise NotImplementedError

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """泵提供压升，返回负压降（由扬程曲线换算）。TODO"""
        raise NotImplementedError
