"""管网拓扑：节点（边界/内部）与元件的连接关系图。"""


class Network:
    """流体管网模型（节点-元件图）。"""

    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.components: dict[str, object] = {}

    def add_node(self, node_id: str, **props) -> None:
        """添加节点。压力边界节点通过 props 指定 pressure [Pa]。"""
        self.nodes[node_id] = props

    def add_component(self, component) -> None:
        """接入一个元件（管道、阀门、泵等）。"""
        self.components[component.component_id] = component

    def series_path(self, inlet: str, outlet: str) -> list:
        """从 inlet 沿 upstream->downstream 链走到 outlet，返回元件列表。

        试点版只支持单条串联路径；并联/环网在正式版扩展。
        """
        by_upstream: dict[str, object] = {}
        for comp in self.components.values():
            by_upstream[comp.upstream] = comp

        path, node = [], inlet
        while node != outlet:
            comp = by_upstream.get(node)
            if comp is None:
                raise ValueError(f"节点 {node} 没有下游元件，无法到达 {outlet}")
            path.append(comp)
            node = comp.downstream
        return path
