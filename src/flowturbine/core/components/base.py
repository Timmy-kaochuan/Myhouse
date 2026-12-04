"""管网元件基类。"""


class Component:
    """所有管网元件的公共基类。"""

    def __init__(self, component_id: str, upstream: str, downstream: str) -> None:
        self.component_id = component_id
        self.upstream = upstream      # 入口节点
        self.downstream = downstream  # 出口节点

    def pressure_drop(self, flow_rate: float, fluid) -> float:
        """给定体积流量 [m^3/s] 下的压降 [Pa]（非负值），由子类实现。"""
        raise NotImplementedError
