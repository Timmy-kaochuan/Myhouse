"""网络温度场求解器：流路积分 + 汇流混合 + 水力-换热交替迭代。

ThermalSolver 在水力解（SteadySolver）之上传播能量：

1. 外循环：元件级物性 fluid_map -> SteadySolver.solve() 得流量场
2. 按元件流量方向对网络做拓扑序能量传播：
   - 净流出网络的边界节点视为温度源（节点 props["temperature"]
     可覆盖源温）；排气（净流入）边界与穿越型边界不钳位，由到达
     流按热容加权混合定温——否则换热后的排气温度会被进口温度覆盖
   - 换热元件（wall_temperature 非 None）沿流向分段积分（integrator）
   - 非换热元件温度直通；气膜孔等分流元件排气随质量流自然离网
   - 汇流节点按热容流量混合 T = Σ(ṁ·cp·T)/Σ(ṁ·cp)
   - 拓扑序无法继续且仍有元件未定 => 环网，v1 明确报错
3. 用元件平均温度重建元件级 Fluid（当地压力取两端节点均值）
4. 重复直到流量场收敛；壁温始终是元件输入属性，外层壁温迭代由
   用户外部流程驱动（读结果 -> comp.wall_temperature = ... -> 重算）
"""

from dataclasses import dataclass, field

from flowturbine.core.aero import is_gas
from flowturbine.core.fluid import Fluid
from flowturbine.core.network import Network
from flowturbine.core.solver.steady import SteadySolver
from flowturbine.core.thermal.integrator import ElementThermal, integrate_element


@dataclass
class ThermalResults:
    """换热求解结果（供外部壁温迭代流程读取）。"""

    converged: bool
    outer_iterations: int
    hydraulic: dict                       # SteadySolver.solve() 原始结果
    node_temperatures: dict[str, float]   # 节点混合温度 [K]
    components: dict[str, dict]           # 元件级结果
    thermal: dict[str, ElementThermal] = field(default_factory=dict)


class ThermalSolver:
    """水力-换热交替迭代求解器（壁温为外部输入边界）。"""

    def __init__(self, network: Network, fluid_name: str,
                 inlet_temperature: float = 293.15,
                 reference_pressure: float = 101325.0,
                 segments: int = 20,
                 max_outer: int = 10, tol_q: float = 1e-6,
                 tol_t: float = 0.1) -> None:
        self.network = network
        self.fluid_name = fluid_name
        self.inlet_temperature = float(inlet_temperature)   # K
        self.reference_pressure = float(reference_pressure)  # Pa
        self.segments = segments
        self.max_outer = max_outer
        self.tol_q = tol_q          # 流量相对变化收敛判据
        self.tol_t = tol_t          # 节点温度变化判据 [K]
        # 工质口径：气体用总温语义（源注入总温），液体用温度
        self._is_gas = is_gas(Fluid(fluid_name, self.inlet_temperature,
                                    self.reference_pressure))

    # ------------------------------------------------------------------ 主流程
    def solve(self) -> ThermalResults:
        """交替迭代直到流量场收敛。"""
        # 元件平均温度初值：进口温度（源元件不参与变物性 fluid_map）
        t_bulk = {cid: self.inlet_temperature
                  for cid in self.network.components
                  if not getattr(self.network.components[cid],
                                 "single_port", False)}
        prev_q: dict[str, float] = {}
        prev_t: dict[str, float] = {}
        hyd: dict | None = None
        thermal: dict[str, ElementThermal] = {}
        node_t: dict[str, float] = {}
        converged = False
        it = 0

        for it in range(1, self.max_outer + 1):
            fluid_map = {
                cid: Fluid(self.fluid_name, t, self._comp_pressure(cid, hyd))
                for cid, t in t_bulk.items()
            }
            base = Fluid(self.fluid_name, self.inlet_temperature,
                         self.reference_pressure)
            hyd = SteadySolver(self.network, base).solve(fluid_map)

            thermal, node_t = self._propagate(hyd)

            t_bulk = {cid: th.t_bulk for cid, th in thermal.items()}

            q = {cid: info["flow_rate"] for cid, info in hyd["components"].items()}
            converged = self._converged(q, prev_q, node_t, prev_t)
            prev_q, prev_t = q, dict(node_t)
            if converged:
                break

        return ThermalResults(
            converged=converged, outer_iterations=it,
            hydraulic=hyd, node_temperatures=node_t,
            components=self._component_outputs(thermal, hyd),
            thermal=thermal,
        )

    # -------------------------------------------------------------- 温度场传播
    def _source_temperature(self, node_id: str) -> float:
        """边界温度源：压力源温度 > 节点 props["temperature"] > 进口温度。"""
        ps = self.network.source_at(node_id, "PressureSource")
        if ps is not None:
            t = ps.source_temperature(self._is_gas)
            if t is not None:
                return float(t)
        props = self.network.nodes.get(node_id, {})
        t = props.get("temperature")
        return float(t) if t is not None else self.inlet_temperature

    def _propagate(self, hyd: dict) -> tuple[dict, dict]:
        """按流量方向做拓扑序能量传播。

        返回 (元件换热结果, 节点温度)。Kahn 算法：元件在其源节点温度
        确定后即可积分解算；目标节点收齐全部流入后定混合温度。
        """
        comps = self.network.components
        # 按流量方向的有向边（源 -> 目标）；源元件不构成流动边
        edge = {}
        incoming: dict[str, list[str]] = {n: [] for n in self.network.nodes}
        for cid, comp in comps.items():
            if getattr(comp, "single_port", False):
                continue
            q = hyd["components"][cid]["flow_rate"]
            src, dst = ((comp.upstream, comp.downstream) if q >= 0
                        else (comp.downstream, comp.upstream))
            edge[cid] = (src, dst, q)
            incoming[dst].append(cid)

        node_t: dict[str, float] = {}
        acc: dict[str, list[float]] = {}   # 节点 -> [ΣṁcpT, Σṁcp]
        pending_in = {n: len(v) for n, v in incoming.items()}

        # 流量源注入：作为节点虚拟流入，ṁ·cp·T_s 先行计入混合——
        # 纯注入节点（无到达边）待混合数即 0，直接取注入温度
        for comp in comps.values():
            if not (getattr(comp, "single_port", False)
                    and getattr(comp, "direction", None) == "inject"):
                continue
            s = comp.signed_injection(self._is_gas)
            if s <= 0.0:
                continue
            t_s = comp.source_temperature(self._is_gas)
            if t_s is None:
                t_s = self._source_temperature(comp.upstream)
            p_s = self.reference_pressure
            m = s if self._is_gas else s * Fluid(
                self.fluid_name, t_s, p_s).density
            mdot_cp = m * self._cp(t_s, p_s)
            a = acc.setdefault(comp.upstream, [0.0, 0.0])
            a[0] += mdot_cp * t_s
            a[1] += mdot_cp

        # 初始温度源：净流出网络的边界节点（供气腔/总压边界/压力源；
        # 无到达流的滞止边界也播种，保持全零流网络可解）。排气（净
        # 流入）与穿越型边界不播种——由到达流混合定温，排气温度如实
        # 显示。
        net_out: dict[str, float] = dict.fromkeys(self.network.nodes, 0.0)
        for cid, (src, dst, q) in edge.items():
            m = abs(q) * self._seed_density(cid, hyd)
            net_out[src] += m
            net_out[dst] -= m
        for nid, props in self.network.nodes.items():
            ps = self.network.source_at(nid, "PressureSource")
            is_boundary = (props.get("pressure") is not None
                           or props.get("total_pressure") is not None
                           or ps is not None)
            if is_boundary and (net_out[nid] > 0.0 or pending_in[nid] == 0):
                node_t[nid] = self._source_temperature(nid)

        # 纯注入节点（无到达边且非边界）：注入温度即节点温度
        for nid, a in acc.items():
            if nid not in node_t and pending_in[nid] == 0 and a[1] > 0.0:
                node_t[nid] = a[0] / a[1]

        def comp_ready(cid: str) -> bool:
            return edge[cid][0] in node_t

        flow_cids = [cid for cid in comps if cid in edge]
        ready = [cid for cid in flow_cids if comp_ready(cid)]
        done: set[str] = set()
        thermal: dict[str, ElementThermal] = {}

        while ready:
            cid = ready.pop()
            src, dst, q = edge[cid]
            comp = comps[cid]
            t_in = node_t[src]
            p_eval = self._comp_pressure(cid, hyd)

            if hasattr(comp, "march_hydraulic"):
                # 内部导管：FM 口径能量行进（当地物性）。FM dry node
                # 语义：节点温度即总温，t_out 为出口总温供节点混合。
                p_in = hyd["node_pressures"][src]
                th = comp.march_thermal(
                    q, t_in, p_in, self.fluid_name,
                    mdot=self._mass_flow(cid, q, t_in, hyd))
            elif getattr(comp, "wall_temperature", None) is None:
                # 非换热元件：温度直通（h/nu/re 无定义，输出 None）
                th = ElementThermal(
                    component_id=cid, t_in=t_in, t_out=t_in, t_bulk=t_in,
                    q_watt=0.0, h=None, nu=None, re=None,
                    mass_flow=self._mass_flow(cid, q, t_in, hyd))
            else:
                th = integrate_element(
                    comp, q, t_in, p_eval, self.fluid_name, self.segments,
                    mdot=self._mass_flow(cid, q, t_in, hyd))
            thermal[cid] = th
            done.add(cid)

            a = acc.setdefault(dst, [0.0, 0.0])
            if q != 0:
                mdot_cp = self._mass_flow(cid, q, th.t_out, hyd) * \
                    self._cp(th.t_out, p_eval)
                a[0] += mdot_cp * th.t_out
                a[1] += mdot_cp
            pending_in[dst] -= 1
            if pending_in[dst] == 0 and dst not in node_t:
                node_t[dst] = a[0] / a[1] if a[1] > 0 else th.t_out
                ready.extend(c for c in flow_cids
                             if c not in done and comp_ready(c)
                             and c not in ready)

        unresolved = set(edge) - done
        if unresolved:
            stuck = sorted({edge[c][0] for c in unresolved})
            raise RuntimeError(
                "检测到温度场回路或缺少温度源，无法从边界传播温度；"
                f"受影响节点：{stuck}（v1 不支持环网温度场）")

        # 未被任何流动触及的边界/孤立节点：给源温缺省
        for nid in self.network.nodes:
            node_t.setdefault(nid, self._source_temperature(nid))
        return thermal, node_t

    # ------------------------------------------------------------------ 小工具
    def _comp_pressure(self, comp_id: str, hyd: dict | None) -> float:
        """元件物性评估压力：两端节点压力均值（首轮用参考压力）。"""
        if hyd is None:
            return self.reference_pressure
        comp = self.network.components[comp_id]
        p = hyd["node_pressures"]
        return 0.5 * (p[comp.upstream] + p[comp.downstream])

    def _seed_density(self, comp_id: str, hyd: dict | None) -> float:
        """播种判定用参考密度（进口温度 + 元件平均压力）。"""
        return Fluid(self.fluid_name, self.inlet_temperature,
                     self._comp_pressure(comp_id, hyd)).density

    def _mass_flow(self, comp_id: str, q: float, t: float,
                   hyd: dict | None) -> float:
        """质量流量：优先取水力层结果（严格守恒），缺省按当地密度换算。"""
        if hyd is not None:
            mf = hyd["components"].get(comp_id, {}).get("mass_flow")
            if mf is not None:
                return abs(mf)
        if q == 0:
            return 0.0
        p = self._comp_pressure(comp_id, hyd)
        return Fluid(self.fluid_name, t, p).density * abs(q)

    def _cp(self, t: float, p: float) -> float:
        return Fluid(self.fluid_name, t, p).cp

    def _converged(self, q: dict, prev_q: dict,
                   node_t: dict, prev_t: dict) -> bool:
        if not prev_q:
            return False
        q_max = max((abs(v) for v in q.values()), default=0.0)
        if q_max > 0:
            dq = max(abs(q[k] - prev_q.get(k, 0.0)) for k in q)
            if dq / q_max > self.tol_q:
                return False
        if prev_t:
            dt = max(abs(node_t[k] - prev_t[k]) for k in node_t
                     if k in prev_t)
            if dt > self.tol_t:
                return False
        return True

    def _component_outputs(self, thermal: dict, hyd: dict) -> dict:
        """组装元件级输出字典。"""
        out = {}
        for cid, info in hyd["components"].items():
            th = thermal.get(cid)
            row = {"flow_rate": info["flow_rate"],
                   "pressure_drop": info["pressure_drop"]}
            if info.get("velocity") is not None:
                row["velocity"] = info["velocity"]
            if th is not None:
                row.update({
                    "t_in": th.t_in, "t_out": th.t_out, "t_bulk": th.t_bulk,
                    "q_watt": th.q_watt, "h": th.h, "nu": th.nu,
                    "re": th.re, "mass_flow": th.mass_flow,
                    "extrapolated": th.extrapolated,
                })
            out[cid] = row
        return out
