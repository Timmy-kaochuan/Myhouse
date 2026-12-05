"""稳态求解器：串联回路（一维求根）与通用管网（节点法 Newton-Raphson）。"""

import numpy as np
from scipy.optimize import brentq

from flowturbine.core.network import Network


class SteadySolver:
    """稳态管网求解器。

    - solve_series：两个压力边界之间的串联路径，流量一维求根。
    - solve：任意拓扑（并联/环网/多压力边界/外部注入），以未知节点压力
      为变量的阻尼 Newton-Raphson。残差为节点质量守恒：

          F_n = Σ(流入元件流量) - Σ(流出元件流量) + 外部注入 = 0

      元件特性通过 Q(dp) 曲线数值反演（Component.flow_at），雅可比用
      中心差分组装（差分步长随元件压差缩放）。线搜索采用充分下降判据
      （残差范数每次接受须下降 ≥2%）：平方根型阻力曲线（Q∝√dp）在
      近零压差区导数失真，全量牛顿步会跨过解对称过冲，而残差仅略微
      改善——普通"有下降就接受"的线搜索挡不住这种边际振荡（分支管网
      上表现为残差在 ±Q 间缓慢衰减地跳动），充分下降判据会拒绝整步、
      强制缩短步长落到解的邻域，再由牛顿局部收敛接管。

      收敛判据：节点残差 < tol [m^3/s]；近零阻尼元件会让残差受浮点
      精度限制而停略高于 tol，此时改按相对偏差判定（残差 < rtol ×
      最大元件流量）。

      热启动：收敛解缓存于 network._warm_start，同一网络再次求解
      （改参数后的设计迭代）直接从上次解出发，迭代数大幅下降。
    """

    Q_MIN = 1e-9   # 串联求根下限 [m^3/s]
    Q_MAX = 1e3    # 串联求根上限 [m^3/s]

    def __init__(self, network: Network, fluid,
                 max_iter: int = 100, tol: float = 1e-9,
                 rtol: float = 1e-6) -> None:
        self.network = network
        self.fluid = fluid
        self.max_iter = max_iter
        self.tol = tol    # 节点残差绝对容限 [m^3/s]
        self.rtol = rtol  # 相对容限：残差 / 最大元件流量 [-]
        self._total_bc = {}    # {节点: 总压边界值}（静压未给时启用）
        self._bc_static = {}   # 总压边界换算出的当前静压估计

    def _boundary_pressure(self, nid: str) -> float:
        """边界节点有效静压：总压边界用换算值，其余用节点静压。"""
        if nid in self._bc_static:
            return self._bc_static[nid]
        return self.network.nodes[nid]["pressure"]

    # ------------------------------------------------------------------ 串联

    def solve_series(self, inlet: str, outlet: str) -> dict:
        """求解串联回路流量与各元件压降，返回结果字典。

        返回:
            {"flow_rate": Q [m^3/s],
             "pressure_drop_total": [Pa],
             "components": {元件id: {"pressure_drop": [Pa], ...调试量}}}
        """
        path = self.network.series_path(inlet, outlet)
        p_in = self.network.nodes[inlet].get("pressure")
        p_out = self.network.nodes[outlet].get("pressure")
        if p_in is None or p_out is None:
            raise ValueError("inlet/outlet 节点必须指定 pressure 边界条件")
        dp_total = p_in - p_out
        if dp_total <= 0:
            raise ValueError("要求 inlet 压力高于 outlet")

        def residual(q: float) -> float:
            return sum(c.pressure_drop(q, self.fluid) for c in path) - dp_total

        q = brentq(residual, self.Q_MIN, self.Q_MAX, xtol=1e-12, rtol=1e-12)

        components = {}
        for comp in path:
            info = {"pressure_drop": comp.pressure_drop(q, self.fluid)}
            if hasattr(comp, "velocity"):
                info["velocity"] = comp.velocity(q)
            if hasattr(comp, "friction"):
                info["friction_factor"] = comp.friction(q, self.fluid)
            components[comp.component_id] = info

        return {
            "flow_rate": q,
            "pressure_drop_total": dp_total,
            "components": components,
        }

    # ------------------------------------------------------------------ 通用节点法

    def solve(self, fluid_map: dict | None = None) -> dict:
        """求解任意拓扑管网，返回节点压力、元件流量与收敛信息。

        fluid_map: {元件id: Fluid}，按元件指定物性评估流体（变物性
        换热-水力交替迭代用）；缺省元件退回构造时的统一 fluid。

        返回:
            {"converged": bool, "iterations": int, "residual": [m^3/s],
             "node_pressures": {节点id: [Pa]},
             "components": {元件id: {"flow_rate": [m^3/s]（带方向）,
                                     "pressure_drop": [Pa]}}}
        """
        known, unknown = self._node_sets()
        known_set = set(known)
        idx = {n: i for i, n in enumerate(unknown)}
        inflow = np.array([self.network.nodes[n].get("inflow", 0.0)
                           for n in unknown])

        if not known and not inflow.any():
            raise ValueError("至少需要一个压力边界节点或带外部注入(inflow)的节点")
        self._check_topology(unknown)

        # 总压边界节点（total_pressure，无静压）：动压头取决于流速，而
        # 流速由解决定 -> 外层松弛：本轮以当前静压估计求解，再用相邻
        # 元件端点流速把 P0 换算成新静压，直至变化 < 0.01 Pa
        self._total_bc = {
            n: float(props["total_pressure"])
            for n, props in self.network.nodes.items()
            if props.get("pressure") is None
            and props.get("total_pressure") is not None}
        # 首轮静压估计 = 总压（设边界流速趋零）；随后逐轮用动压头修正
        self._bc_static = dict(self._total_bc)
        result = None
        passes = 1
        for passes in range(1, 6):
            result = self._solve_once(known, unknown, idx, known_set,
                                      inflow, fluid_map)
            if not self._total_bc:
                break
            changed = False
            rho = self.fluid.density
            for nid, p0 in self._total_bc.items():
                v = self._boundary_velocity(nid, result)
                p_new = p0 - 0.5 * rho * v * v
                if abs(p_new - self._bc_static.get(nid, p0)) > 0.01:
                    changed = True
                self._bc_static[nid] = p_new
            if not changed:
                break
        result["outer_passes"] = passes
        return result

    def _boundary_velocity(self, nid: str, result: dict) -> float:
        """总压边界节点处相邻元件端点流速的最大值 [m/s]。"""
        v_max = 0.0
        for comp in self.network.components.values():
            if nid not in (comp.upstream, comp.downstream):
                continue
            q = abs(result["components"].get(
                comp.component_id, {}).get("flow_rate", 0.0))
            if hasattr(comp, "velocity"):
                v_max = max(v_max, comp.velocity(q))
        return v_max

    def _solve_once(self, known, unknown, idx, known_set, inflow,
                    fluid_map) -> dict:
        """单轮牛顿求解（总压边界外层松弛的一轮）。"""
        warm = getattr(self.network, "_warm_start", None)
        warm_used = bool(warm and all(n in warm for n in unknown))
        if warm_used:
            p = np.array([float(warm[n]) for n in unknown])
        else:
            p = (np.mean([self._boundary_pressure(n) for n in known])
                 if known else 101325.0)
            p = np.full(len(unknown), float(p))

        iterations, converged = 0, True
        if unknown:
            for it in range(1, self.max_iter + 1):
                F = self._residuals(p, idx, known_set, inflow, fluid_map)
                # 热启动首步不做提前退出：缓存解只是好初值（换热迭代中
                # 物性已变，残差"刚好低于容差"≠在解上），强制至少走一步
                # 牛顿精修，避免继承上一次求解的微小偏差
                if (np.max(np.abs(F)) < self.tol
                        and not (warm_used and it == 1)):
                    iterations, converged = it, True
                    break
                J = self._jacobian(p, idx, known_set, fluid_map)
                try:
                    step = np.linalg.solve(J, -F)
                except np.linalg.LinAlgError as exc:
                    raise RuntimeError(
                        "雅可比矩阵奇异，请检查网络拓扑（孤立节点/退化连接）") from exc
                if (float(np.max(np.abs(step))) < 1e-9
                        and np.max(np.abs(F)) < self.tol):
                    # 牛顿步可忽略且残差达标（热启动恰好落在解上）：直接收敛
                    iterations, converged = it, True
                    break
                # 充分下降线搜索：接受步须使残差范数下降 ≥2%；找不到
                # 时退回下降幅度最大的试探步（仍严格优于当前点），仅当
                # 连接微幅下降都不存在时才判失败
                norm_f = np.linalg.norm(F, ord=np.inf)
                lam = 1.0
                best_f, best_p, accepted = np.inf, None, False
                for _ in range(40):
                    p_new = p + lam * step
                    f_new = np.linalg.norm(
                        self._residuals(p_new, idx, known_set, inflow,
                                        fluid_map), ord=np.inf)
                    if f_new < best_f:
                        best_f, best_p = f_new, p_new
                    if f_new < (1.0 - 0.02) * norm_f:
                        accepted = True
                        break
                    lam *= 0.5
                if accepted:
                    p = p_new
                elif best_p is not None and best_f < norm_f:
                    p = best_p
                    continue
                else:
                    iterations, converged = it, False
                    break
            else:
                iterations, converged = self.max_iter, False

        residual = float(np.max(np.abs(
            self._residuals(p, idx, known_set, inflow, fluid_map)))) \
            if unknown else 0.0

        if unknown and not converged:
            converged = residual <= self.rtol * self._max_flow(
                p, idx, known_set, fluid_map)

        if converged and unknown:
            # 记录收敛解供热启动（仅存内存，不入工程文件）
            self.network._warm_start = {n: float(p[i]) for n, i in idx.items()}

        node_pressures = {n: self._boundary_pressure(n) for n in known}
        node_pressures.update({n: float(p[i]) for n, i in idx.items()})

        components = {}
        for comp in self.network.components.values():
            fluid = self._fluid_for(comp, fluid_map)
            dp = node_pressures[comp.upstream] - node_pressures[comp.downstream]
            q = comp.flow_at(dp, fluid)
            info = {"flow_rate": q, "pressure_drop": dp}
            if hasattr(comp, "velocity"):
                info["velocity"] = comp.velocity(abs(q))
            components[comp.component_id] = info

        return {
            "converged": converged,
            "iterations": iterations,
            "residual": residual,
            "node_pressures": node_pressures,
            "components": components,
        }

    def _fluid_for(self, comp, fluid_map: dict | None):
        """元件级物性：fluid_map 优先，退回统一 fluid。"""
        if fluid_map:
            return fluid_map.get(comp.component_id, self.fluid)
        return self.fluid

    def _node_sets(self) -> tuple[list, list]:
        """划分压力边界节点与未知压力节点。

        边界 = 静压边界（pressure）或总压边界（total_pressure 且未给
        静压；同时给出时静压优先）。
        """
        known = [n for n, props in self.network.nodes.items()
                 if props.get("pressure") is not None
                 or (props.get("total_pressure") is not None
                     and props.get("pressure") is None)]
        known_set = set(known)
        unknown = [n for n in self.network.nodes if n not in known_set]
        return known, unknown

    def _check_topology(self, unknown: list) -> None:
        """校验拓扑：未知节点必须连接元件。"""
        connected = (set() if not self.network.components else
                     {c.upstream for c in self.network.components.values()} |
                     {c.downstream for c in self.network.components.values()})
        for n in unknown:
            if n not in connected:
                raise ValueError(f"未知节点 {n} 未连接任何元件")

    def _pressures(self, p_vec: np.ndarray, idx: dict, known_set: set) -> dict:
        """组合边界压力与未知压力向量为 {节点: 压力}。"""
        p_all = {n: self._boundary_pressure(n) for n in known_set}
        p_all.update({n: p_vec[i] for n, i in idx.items()})
        return p_all

    def _max_flow(self, p_vec, idx: dict, known_set: set,
                  fluid_map: dict | None = None) -> float:
        """当前节点压力下各元件体积流量绝对值的最大值 [m^3/s]。"""
        p_all = self._pressures(p_vec, idx, known_set)
        return max((abs(comp.flow_at(p_all[comp.upstream] - p_all[comp.downstream],
                                    self._fluid_for(comp, fluid_map)))
                    for comp in self.network.components.values()), default=0.0)

    def _residuals(self, p_vec: np.ndarray, idx: dict,
                   known_set: set, inflow: np.ndarray,
                   fluid_map: dict | None = None) -> np.ndarray:
        """未知节点质量守恒残差 [m^3/s]。"""
        p_all = self._pressures(p_vec, idx, known_set)
        F = np.zeros(len(idx))
        for comp in self.network.components.values():
            fluid = self._fluid_for(comp, fluid_map)
            q = comp.flow_at(p_all[comp.upstream] - p_all[comp.downstream],
                             fluid)
            iu, idn = idx.get(comp.upstream), idx.get(comp.downstream)
            if iu is not None:
                F[iu] -= q  # 流出未知上游节点
            if idn is not None:
                F[idn] += q  # 流入未知下游节点
        return F + inflow

    def _jacobian(self, p_vec: np.ndarray, idx: dict, known_set: set,
                  fluid_map: dict | None = None) -> np.ndarray:
        """数值雅可比：dF_i/dp_j，由元件 Q(dp) 曲线中心差分组装。"""
        p_all = self._pressures(p_vec, idx, known_set)
        J = np.zeros((len(idx), len(idx)))
        for comp in self.network.components.values():
            fluid = self._fluid_for(comp, fluid_map)
            iu, idn = idx.get(comp.upstream), idx.get(comp.downstream)
            if iu is None and idn is None:
                continue  # 两端均为压力边界，不影响未知量
            dp = p_all[comp.upstream] - p_all[comp.downstream]
            # 步长随压差缩放：近零阻尼元件的压差可低至 1e-5 Pa，固定
            # 1 Pa 步长会把 dQ/dp 低估几个量级，使迭代停滞
            h = max(1e-6, 1e-4 * abs(dp))  # Pa，差分步长
            dq = (comp.flow_at(dp + h, fluid)
                  - comp.flow_at(dp - h, fluid)) / (2.0 * h)
            # q = Q(p_up - p_down)：dq/dp_up = +dq, dq/dp_down = -dq
            # F[u] -= q, F[d] += q
            if iu is not None:
                J[iu, iu] -= dq
                if idn is not None:
                    J[iu, idn] += dq
            if idn is not None:
                J[idn, idn] -= dq
                if iu is not None:
                    J[idn, iu] += dq
        return J
