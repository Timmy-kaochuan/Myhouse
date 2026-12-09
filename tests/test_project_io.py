"""工程文件持久化测试：JSON 往返一致性与异常路径。"""

import inspect
import math

import pytest

from examples.parallel_demo import build_demo_network
from examples.pump_demo import build_circuit
from flowturbine.core.components import Elbow
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.io.project_io import (
    _PARAM_ALIASES,
    COMPONENT_TYPES,
    _component_params,
    load_project,
    save_project,
)


@pytest.fixture(scope="module")
def water() -> Fluid:
    return Fluid("Water", 293.15)


class TestRoundTrip:
    def test_parallel_demo_roundtrip(self, water: Fluid, tmp_path) -> None:
        """环网算例：保存 -> 加载 -> 重算，流量与节点压力完全一致。"""
        path = str(tmp_path / "project.ftproj.json")
        net0 = build_demo_network()
        save_project(net0, water, path)
        net1, fluid1 = load_project(path)

        assert fluid1.name == water.name
        assert math.isclose(fluid1.temperature, water.temperature)
        assert set(net1.nodes) == set(net0.nodes)
        assert set(net1.components) == set(net0.components)

        res0 = SteadySolver(net0, water).solve()
        res1 = SteadySolver(net1, fluid1).solve()
        assert math.isclose(res0["components"]["P-001"]["flow_rate"],
                            res1["components"]["P-001"]["flow_rate"],
                            rel_tol=1e-9)
        for node in net0.nodes:
            assert math.isclose(res0["node_pressures"][node],
                                res1["node_pressures"][node], rel_tol=1e-9)

    def test_pump_with_speed_roundtrip(self, water: Fluid, tmp_path) -> None:
        """泵（含非默认转速/效率）与边界注入参数完整保留。"""
        path = str(tmp_path / "pump.ftproj.json")
        net0 = build_circuit(speed=0.8)
        net0.nodes["return"]["pressure"] = 1.0e5  # 改为两侧同压
        save_project(net0, water, path)
        net1, _ = load_project(path)

        pump1 = net1.components["PUMP"]
        assert math.isclose(pump1.speed, 0.8)
        assert math.isclose(pump1.efficiency, 0.72)
        assert math.isclose(pump1.shutoff_head, 20.0)

        q0 = SteadySolver(net0, water).solve()["components"]["PUMP"]["flow_rate"]
        q1 = SteadySolver(net1, water).solve()["components"]["PUMP"]["flow_rate"]
        assert math.isclose(q0, q1, rel_tol=1e-9)

    def test_fitting_nondefault_params_roundtrip(self, water: Fluid,
                                                 tmp_path) -> None:
        """管件非默认参数（K 值依据）保存后 K 保持不变。"""
        path = str(tmp_path / "fitting.ftproj.json")
        net0 = Network()
        net0.add_node("s", pressure=5.0e5)
        net0.add_node("r", pressure=3.0e5)
        elbow0 = Elbow("E1", "s", "r", diameter=0.05, angle=90.0, rc=2.0,
                       fd=0.025)
        net0.add_component(elbow0)
        save_project(net0, water, path)
        net1, _ = load_project(path)

        elbow1 = net1.components["E1"]
        assert elbow1.K == elbow0.K                    # K 值完整保留
        assert math.isclose(elbow1.d_ref, 0.05)        # 别名映射 d_ref
        assert math.isclose(elbow1.rc, 2.0)
        assert math.isclose(elbow1.fd, 0.025)          # 非默认 fd 保留

    def test_all_component_types_roundtrip(self, water: Fluid,
                                           tmp_path) -> None:
        """全部已登记元件类型都能保存，且每个构造参数往返后保持不变。"""
        required = {"length": 2.0, "diameter": 0.05, "hydraulic_diameter": 0.012,
                    "flow_area": 1.5e-4, "kv": 10.0, "shutoff_head": 30.0,
                    "rated_flow": 0.01, "rated_head": 20.0,
                    "d_upstream": 0.05, "d_downstream": 0.03}
        overrides = {"Entrance": {"rounded": True, "rc": 0.2}}
        net0 = Network()
        net0.add_node("s", pressure=5.0e5)
        net0.add_node("r", pressure=1.0e5)
        for cls in COMPONENT_TYPES.values():
            kwargs = {
                name: required.get(name, param.default)
                for name, param in inspect.signature(cls.__init__).parameters.items()
                if name not in ("self", "component_id", "upstream", "downstream")}
            kwargs.update(overrides.get(cls.__name__, {}))
            if getattr(cls, "single_port", False):
                # 源元件（单端口）：仅连接一个节点
                net0.add_component(cls(cls.__name__, "s", **kwargs))
            else:
                net0.add_component(cls(cls.__name__, "s", "r", **kwargs))

        path = str(tmp_path / "all_types.ftproj.json")
        save_project(net0, water, path)
        net1, _ = load_project(path)

        assert set(net1.components) == set(net0.components)
        for cid, comp0 in net0.components.items():
            aliases = _PARAM_ALIASES.get(type(comp0).__name__, {})
            for name in _component_params(type(comp0)):
                attr = aliases.get(name, name)
                assert getattr(net1.components[cid], attr) == getattr(comp0, attr), \
                    (cid, name)


class TestErrors:
    def test_wrong_format_raises(self, tmp_path) -> None:
        import json
        path = str(tmp_path / "bad.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"format": "other-tool", "version": 1}, f)
        with pytest.raises(ValueError):
            load_project(path)

    def test_wrong_version_raises(self, tmp_path) -> None:
        import json
        path = str(tmp_path / "bad.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"format": "flowturbine-project", "version": 99}, f)
        with pytest.raises(ValueError):
            load_project(path)

    def test_unknown_component_type_raises(self, tmp_path) -> None:
        import json
        path = str(tmp_path / "bad.json")
        data = {
            "format": "flowturbine-project",
            "version": 1,
            "fluid": {"name": "Water", "temperature": 293.15},
            "nodes": {"a": {"pressure": 1e5}, "b": {"pressure": 1e5}},
            "components": [{"type": "MagicPipe", "component_id": "X",
                            "upstream": "a", "downstream": "b", "params": {}}],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        with pytest.raises(TypeError):
            load_project(path)

    def test_invalid_param_raises(self, tmp_path) -> None:
        import json
        path = str(tmp_path / "bad.json")
        data = {
            "format": "flowturbine-project",
            "version": 1,
            "fluid": {"name": "Water", "temperature": 293.15},
            "nodes": {"a": {"pressure": 1e5}, "b": {"pressure": 1e5}},
            "components": [{"type": "Pipe", "component_id": "P",
                            "upstream": "a", "downstream": "b",
                            "params": {"length": 1.0, "not_a_param": 2}}],
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        with pytest.raises(TypeError):
            load_project(path)

    def test_unserializable_component_raises(self, water: Fluid, tmp_path) -> None:
        """未登记的元件类型在保存时报错（而非静默丢数据）。"""
        path = str(tmp_path / "x.json")
        net = Network()
        net.add_node("a", pressure=1e5)
        net.add_node("b", pressure=1e5)

        class Mystery:
            component_id = "M"
            upstream = "a"
            downstream = "b"

        net.add_component(Mystery())
        with pytest.raises(TypeError):
            save_project(net, water, path)
