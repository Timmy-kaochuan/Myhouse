"""拓扑校验：求解前 lint 式检查建模问题。

与 SteadySolver._check_topology（孤立节点/退化连接，报错式）互补，
lint 面向交互：不抛异常，返回问题清单供模型树/对话框展示。检查项：

- error  自环元件（上下游同节点）
- error  无任何压力边界/压力源/外部注入（无法求解）
- warning 悬空节点（无元件相连）
- warning 死腔节点（仅连一条元件且非边界/注入/源——流动死角）
- warning 节点同时填静压与总压（静压优先，总压被忽略）
- warning 节点边界设定与源元件冲突（源优先，节点值被忽略）
- warning 多个总温源（仅单一总温源参与换热求解）
- warning 占位几何（新建冷却通道默认 Dh=1 m / A=1 m²，非真实尺寸）
"""

from __future__ import annotations


def lint_network(network) -> list[dict]:
    """返回问题清单：[{level, kind, target, message}]。target 为可
    跳转的对象 ID（节点或元件 ID；全局问题 target=None）。"""
    issues: list[dict] = []
    nodes = network.nodes
    comps = network.components

    degree = {nid: 0 for nid in nodes}
    src_at: dict[str, list] = {}
    for comp in comps.values():
        if comp.upstream == comp.downstream:
            issues.append({
                "level": "error", "kind": "self_loop",
                "target": comp.component_id,
                "message": f"元件 {comp.component_id} 自环"
                           f"（上下游同为 {comp.upstream}）"})
        if comp.upstream in degree:
            degree[comp.upstream] += 1
        if comp.downstream in degree:
            degree[comp.downstream] += 1
        if getattr(comp, "single_port", False):
            src_at.setdefault(comp.upstream, []).append(comp)

    def has_bc(props: dict, nid: str = "") -> bool:
        if props.get("pressure") is not None \
                or props.get("total_pressure") is not None:
            return True
        return any(getattr(c, "pressure_type", None) in ("total", "static")
                   for c in src_at.get(nid, ()))

    def has_source(nid: str) -> bool:
        return bool(src_at.get(nid))

    for nid, props in nodes.items():
        for src in src_at.get(nid, ()):
            if (props.get("pressure") is not None
                    or props.get("total_pressure") is not None):
                issues.append({
                    "level": "warning", "kind": "bc_conflict", "target": nid,
                    "message": f"节点 {nid} 的边界设定与源元件 "
                               f"{src.component_id} 冲突"
                               "（源优先，节点边界值被忽略）"})
        if degree.get(nid, 0) == 0:
            issues.append({
                "level": "warning", "kind": "dangling", "target": nid,
                "message": f"悬空节点 {nid}：没有元件相连"})
        elif (degree[nid] == 1 and not has_bc(props, nid)
              and props.get("inflow") is None and not has_source(nid)):
            issues.append({
                "level": "warning", "kind": "dead_end", "target": nid,
                "message": f"死腔节点 {nid}：仅连一条元件且非边界"
                           "（流动死角）"})
        if (props.get("pressure") is not None
                and props.get("total_pressure") is not None):
            issues.append({
                "level": "warning", "kind": "bc_conflict", "target": nid,
                "message": f"节点 {nid} 同时填写静压与总压边界"
                           "（静压优先，总压被忽略）"})

    if (not any(has_bc(p, nid) for nid, p in nodes.items())
            and not any(p.get("inflow") is not None
                        for p in nodes.values())
            and not any(getattr(c, "direction", None) in ("inject", "extract")
                        for c in comps.values())):
        issues.append({
            "level": "error", "kind": "no_boundary", "target": None,
            "message": "没有压力边界或外部注入节点，无法求解"})

    t0_nodes = [nid for nid, p in nodes.items()
                if p.get("total_temperature") is not None]
    if len(t0_nodes) > 1:
        issues.append({
            "level": "warning", "kind": "multi_t0", "target": t0_nodes[0],
            "message": "多个总温源节点 " + ", ".join(t0_nodes)
                       + "（仅单一总温源参与换热求解）"})

    for comp in comps.values():
        if type(comp).__name__ in ("RibbedChannel", "InternalDuct"):
            dh = getattr(comp, "hydraulic_diameter", None)
            area = getattr(comp, "flow_area", None)
            if dh == 1.0 and area == 1.0:
                issues.append({
                    "level": "warning", "kind": "placeholder_geometry",
                    "target": comp.component_id,
                    "message": f"{type(comp).__name__} 元件 "
                               f"{comp.component_id} 使用默认占位"
                               f"几何（Dh=1 m，A=1 m²），请填入真实尺寸"})
    return issues
