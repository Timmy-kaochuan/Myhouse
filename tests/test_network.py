"""管网模型冒烟测试。"""

from flowturbine.core.network import Network


def test_empty_network() -> None:
    net = Network()
    assert net.nodes == {}
    assert net.components == {}


def test_add_node_and_component() -> None:
    net = Network()
    net.add_node("inlet", pressure=1.0e6)
    net.add_node("outlet", pressure=0.5e6)
    assert len(net.nodes) == 2
