"""工程文件读写：JSON 格式的保存/加载。

文件结构::

    {
      "format": "flowturbine-project",
      "version": 1,
      "fluid":   {"name": "Water", "temperature": 293.15},
      "nodes":   {"节点id": {"pressure": ..., "inflow": ...}, ...},
      "components": [
        {"type": "Pipe", "component_id": "P-001",
         "upstream": "supply", "downstream": "junction",
         "params": {"length": 100.0, "diameter": 0.05, "roughness": 4.6e-05}},
        ...
      ]
    }

元件参数通过 inspect 自省构造函数签名提取，构造参数与属性名不一致时
（管件的 diameter -> d_ref）通过 _PARAM_ALIASES 映射。
"""

import inspect
import json

from flowturbine.core.components import (
    Elbow,
    Entrance,
    Exit,
    FlowSource,
    InternalDuct,
    Orifice,
    Pipe,
    PressureSource,
    Pump,
    Reducer,
    RibbedChannel,
    Tee,
    Valve,
)
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network

_FORMAT = "flowturbine-project"
_VERSION = 1

# 类型名 -> 组件类（注册表：新增可序列化元件在此登记）
COMPONENT_TYPES: dict[str, type] = {
    cls.__name__: cls
    for cls in (Pipe, RibbedChannel, InternalDuct, Valve, Pump, Orifice,
                Elbow, Tee, Reducer, Entrance, Exit, FlowSource,
                PressureSource)
}

# 构造参数名 -> 对象属性名（仅当二者不同时需要登记）
_PARAM_ALIASES: dict[str, dict[str, str]] = {
    "Elbow": {"diameter": "d_ref"},
    "Tee": {"diameter": "d_ref"},
    "Reducer": {"d_downstream": "d_ref"},
    "Entrance": {"diameter": "d_ref"},
    "Exit": {"diameter": "d_ref"},
    "RibbedChannel": {"correlation": "correlation_name"},
}

# 构造参数 -> “用户显式给定?”内部标记（与属性面板共用同一份约定）
_AUTO_OPTIONAL: dict[str, str] = {
    "fd": "_fd_explicit",
    "heat_perimeter": "_heat_perimeter_explicit",
}


def _component_params(cls: type) -> tuple[str, ...]:
    """组件构造函数中除 (component_id, upstream, downstream) 外的参数名。"""
    skip = {"self", "component_id", "upstream", "downstream"}
    return tuple(p.name for p in inspect.signature(cls.__init__).parameters.values()
                 if p.name not in skip)


def save_project(network: Network, fluid: Fluid, path: str,
                 results: dict | None = None,
                 results_history: list[dict] | None = None) -> None:
    """将管网工程与工质物性序列化为 JSON。

    results 可选：最后一次收敛求解的结果快照（含水力/气动/温度），
    随工程保存后重新打开可直接查看，无需立即重算。
    results_history 可选：结果档案 [{name, time, results}]，各次
    计算在不同输入参数下的结果快照，供回看与删除。
    """
    data = {
        "format": _FORMAT,
        "version": _VERSION,
        "fluid": {"name": fluid.name, "temperature": fluid.temperature,
                  "pressure": getattr(fluid, "pressure", 101325.0)},
        "rpm": getattr(network, "rpm", 0.0),
        "nodes": {nid: dict(props) for nid, props in network.nodes.items()},
        "components": [],
    }
    if results is not None:
        # 仅写 JSON 原生结构；NaN/Inf 不允许进入工程文件
        data["results"] = _json_safe(results)
    if results_history:
        data["results_history"] = [
            {"name": str(e.get("name", "")),
             "time": str(e.get("time", "")),
             "results": _json_safe(e["results"])}
            for e in results_history if isinstance(e.get("results"), dict)]
    for comp in network.components.values():
        cls_name = type(comp).__name__
        if cls_name not in COMPONENT_TYPES:
            raise TypeError(f"元件 {comp.component_id} 的类型 {cls_name} "
                            f"不支持序列化，请在 COMPONENT_TYPES 中登记")
        aliases = _PARAM_ALIASES.get(cls_name, {})
        params = {}
        for name in _component_params(COMPONENT_TYPES[cls_name]):
            attr = aliases.get(name, name)
            params[name] = getattr(comp, attr)
        data["components"].append({
            "type": cls_name,
            "component_id": comp.component_id,
            "upstream": comp.upstream,
            "downstream": comp.downstream,
            "params": params,
            # 可选自动参数（fd/heat_perimeter）是否为用户显式给定；
            # 缺省 True 兼容旧工程（旧文件存的就是实际采用值）
            "explicit": {name: bool(getattr(comp, flag, True))
                          for name, flag in _AUTO_OPTIONAL.items()
                          if name in params},
            "rotation": {k: getattr(comp, k) for k in
                         ("r_in", "r_out", "coriolis_k")
                         if getattr(comp, k, None) is not None},
        })
        # 元件自定义进阶数据（内部导管扇区/沿程表/固体层/旋转增强系数）
        if hasattr(comp, "extra_state"):
            extra = comp.extra_state()
            if extra:
                data["components"][-1]["extra"] = extra

    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_project(path: str) -> tuple[Network, Fluid]:
    """从 JSON 工程文件恢复 (管网, 工质)。"""
    net, fluid, _results, _history = load_project_with_results(path)
    return net, fluid


def load_project_with_results(
        path: str) -> tuple[Network, Fluid, dict | None, list[dict]]:
    """同 load_project，额外返回 (结果快照, 结果档案)；旧文件均为空。"""
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if data.get("format") != _FORMAT:
        raise ValueError(f"不是 FlowTurbine 工程文件: {path}")
    if data.get("version") != _VERSION:
        raise ValueError(f"不支持的工程文件版本: {data.get('version')}")

    fluid = Fluid(data["fluid"]["name"],
                  temperature=data["fluid"]["temperature"],
                  pressure=data["fluid"].get("pressure", 101325.0))
    net = Network()
    for nid, props in data.get("nodes", {}).items():
        net.add_node(nid, **props)

    for item in data.get("components", []):
        cls_name = item["type"]
        if cls_name not in COMPONENT_TYPES:
            raise TypeError(f"未知元件类型: {cls_name}")
        cls = COMPONENT_TYPES[cls_name]
        params = item.get("params", {})
        unknown = set(params) - set(_component_params(cls))
        if unknown:
            raise TypeError(f"元件 {item['component_id']} 存在无效参数: "
                            f"{sorted(unknown)}")
        net.add_component(cls(item["component_id"], item["upstream"],
                              item["downstream"], **params))
        comp = net.components[item["component_id"]]
        explicit = item.get("explicit", {})
        for name, flag in _AUTO_OPTIONAL.items():
            if hasattr(comp, flag):
                # 旧工程无 explicit 段：按显式值处理，保持既有结果不变
                setattr(comp, flag, bool(explicit.get(name, True)))
        for key, value in item.get("rotation", {}).items():
            setattr(comp, key, value)
        extra = item.get("extra")
        if extra and hasattr(comp, "apply_extra_state"):
            comp.apply_extra_state(extra)
    net.rpm = float(data.get("rpm", 0.0))
    return net, fluid, data.get("results"), _parse_history(data)


def _parse_history(data: dict) -> list[dict]:
    """解析结果档案条目；结构不合规则的条目跳过（兼容旧文件）。"""
    history = []
    for e in data.get("results_history", []):
        if isinstance(e, dict) and isinstance(e.get("results"), dict):
            history.append({"name": str(e.get("name", "")),
                            "time": str(e.get("time", "")),
                            "results": e["results"]})
    return history


def _json_safe(value):
    """递归把 numpy 标量/数组与非有限浮点转为 JSON 可序列化对象。"""
    import math

    import numpy as np

    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return _json_safe(value.tolist())
    if isinstance(value, (np.floating, float)):
        v = float(value)
        return v if math.isfinite(v) else None
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    return value
