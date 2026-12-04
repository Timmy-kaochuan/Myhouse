"""管网拓扑：节点（边界/内部）与元件的连接关系图。"""


class Network:
    """流体管网模型（节点-元件图）。"""

    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.components: dict[str, object] = {}

    def add_node(self, node_id: str, **props) -> None:
        """添加节点。边界节点通过 props 指定压力或流量边界条件。"""
        self.nodes[node_id] = props

    def add_component(self, component) -> None:
        """接入一个元件（管道、阀门、泵等）。"""
        self.components[component.component_id] = component
