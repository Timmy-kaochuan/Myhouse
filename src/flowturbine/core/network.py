"""管网拓扑：节点（边界/内部）与元件的连接关系图。"""


class Network:
    """流体管网模型（节点-元件图）。"""

    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.components: dict[str, object] = {}
        self.rpm = 0.0  # 转速 [r/min]；元件的 r_in/r_out 为到旋转轴距离

    def add_node(self, node_id: str, **props) -> None:
        """添加节点。props 支持：

        - pressure [Pa]：压力边界（定压节点）
        - inflow [m^3/s]：外部净注入（正值注入源，负值为需求/分流）
        """
        self.nodes[node_id] = props

    def add_component(self, component) -> None:
        """接入一个元件（管道、阀门、泵、管件、源元件等）。

        元件引用的节点若未注册，将自动创建（空 props，非边界节点）；
        单端口元件（源）只有 upstream 连接节点，downstream 为 None。
        """
        for node in (component.upstream, component.downstream):
            if node is not None and node not in self.nodes:
                self.nodes[node] = {}
        self.components[component.component_id] = component

    def source_at(self, node_id: str, cls_name: str):
        """节点上挂的指定类型源元件（无则 None）。"""
        for comp in self.components.values():
            if (type(comp).__name__ == cls_name
                    and comp.upstream == node_id):
                return comp
        return None

    def series_path(self, inlet: str, outlet: str) -> list:
        """从 inlet 沿 upstream->downstream 链走到 outlet，返回元件列表。

        仅适用于单条串联路径；并联/环网请使用 SteadySolver.solve()。
        单端口元件（源）不参与路径行走。
        """
        by_upstream: dict[str, object] = {
            comp.upstream: comp
            for comp in self.components.values()
            if not getattr(comp, "single_port", False)}

        path, node = [], inlet
        while node != outlet:
            comp = by_upstream.get(node)
            if comp is None:
                raise ValueError(f"节点 {node} 没有下游元件，无法到达 {outlet}")
            path.append(comp)
            node = comp.downstream
        return path
