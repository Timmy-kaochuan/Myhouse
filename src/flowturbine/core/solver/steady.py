"""稳态求解器：串联回路（一维求根）与通用管网（节点法 Newton-Raphson）。"""

import math

import numpy as np
from scipy.optimize import brentq

from flowturbine.core.aero import is_gas
from flowturbine.core.network import Network


def _is_orifice_like(comp) -> bool:
    """孔板/节流孔判据（鸭子类型）：可压缩公式需要 Cd 与面积。

    不直接 import Orifice——steady -> components -> thermal -> steady
    会形成循环导入（thermal/solver 依赖 SteadySolver 做热耦合迭代）。
    """
    return hasattr(comp, "Cd") and hasattr(comp, "area")


class _DensityFluid:
    """以当地密度覆盖工质密度的轻量代理（其余物性委托原工质）。

    所有元件压降公式对密度线性：把 ρ 换成当地静压/静温下的理想气体
    密度，即可在不动元件代码的前提下引入准一维可压缩效应。
    """

    def __init__(self, base, density: float) -> None:
        self._base = base
        self._rho = density

    density = property(lambda self: self._rho)

    def __getattr__(self, name: str):
        return getattr(self._base, name)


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
        self.tol = tol    # 节点残差绝对容限：液体 [m³/s] / 气体 [kg/s]
        self.rtol = rtol  # 相对容限：残差 / 最大元件流量 [-]
        self._total_bc = {}    # {节点: 总压边界值}（静压未给时启用）
        self._bc_static = {}   # 总压边界换算出的当前静压估计
        # 可压缩（准一维）：气体（密度 < 100 kg/m³）自动启用——残差与
        # 元件流量按质量流量 [kg/s] 计，密度取当地静压/静温（理想气
        # 体），孔板含壅塞；液体保持体积流量 [m³/s] 路径不变
        self._is_gas = is_gas(fluid)
        self._t0_ref = fluid.temperature   # 网络参考总温（单一总温边界时更新）
        self._choked = set()               # 壅塞孔板 id
        self._q_local = {}                 # 元件当地体积流量缓存（结果装配用）
        self._src_static = {}              # 压力源静压口径 {节点: Pa}
        # 旋转效应：ω [rad/s] 由 network.rpm 换算；元件可选动态属性
        # r_in/r_out [m]（到旋转轴距离）、coriolis_k [-]（科氏摩擦乘子
        # 系数，None 视为 1.0）
        self._omega = float(getattr(network, "rpm", 0.0)) * 2.0 * math.pi / 60.0
        self._dp_rot = {}                  # 元件离心增压缓存（结果装配用）

    def _boundary_pressure(self, nid: str) -> float:
        """边界节点有效静压：静压源优先，其次总压换算值，其余用节点静压。"""
        if nid in self._src_static:
            return self._src_static[nid]
        if nid in self._bc_static:
            return self._bc_static[nid]
        return self.network.nodes[nid].get("pressure")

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
            rot = sum(self._rotation_head(c, rho) for c in path)
            loss = sum(c.pressure_drop(q, proxy)
                       * self._coriolis_multiplier(c, q) for c in path)
            return loss - (dp_total + rot)

        # 可压缩：当地密度外层定点迭代（压降用当地 ρ 重估）
        self._setup_compressible()
        rho = self.fluid.density
        proxy = self.fluid
        for _ in range(4):
            proxy = _DensityFluid(self.fluid, rho) if self._is_gas else self.fluid
            q = brentq(residual, self.Q_MIN, self.Q_MAX, xtol=1e-12, rtol=1e-12)
            if not self._is_gas:
                break
            v_max = 0.0
            for c in path:
                if hasattr(c, "velocity"):
                    v_max = max(v_max, c.velocity(q))
            rho_new = self._local_density(0.5 * (p_in + p_out), v_max,
                                          self.fluid)
            if abs(rho_new - rho) <= 1e-4 * max(rho, 1e-12):
                rho = rho_new
                break
            rho = 0.5 * rho + 0.5 * rho_new

        components = {}
        for comp in path:
            info = {"pressure_drop": comp.pressure_drop(q, proxy),
                    "flow_rate": q,
                    "mass_flow": rho * q}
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
            {"converged": bool, "iterations": int, "residual": [m³/s]
             （气体为 kg/s，见 __init__.tol）,
             "outer_passes": int（参考直径静压源外循环网络求解次数，
              无参考直径源时为 1）,
             "node_pressures": {节点id: [Pa]},
             "components": {元件id: {"flow_rate": [m^3/s]（带方向）,
                                     "pressure_drop": [Pa]}}}
        """
        known, unknown = self._node_sets()
        known_set = set(known)
        idx = {n: i for i, n in enumerate(unknown)}
        inflow = np.array([self.network.nodes[n].get("inflow", 0.0)
                           for n in unknown])
        self._setup_compressible()
        if self._is_gas:
            # 外部注入按体积流量给出：乘参考密度换算为质量流量 [kg/s]
            inflow = inflow * self.fluid.density
        # 流量源（FM Source: Flow）：强加注入，气体 [kg/s] / 液体
        # [m³/s] 按各自口径直接进残差（质量口径不经参考密度换算）
        for comp in self.network.components.values():
            if getattr(comp, "direction", None) in ("inject", "extract"):
                i = idx.get(comp.upstream)
                if i is not None:
                    inflow[i] += comp.signed_injection(self._is_gas)

        if not known and not inflow.any():
            raise ValueError(
                "至少需要一个压力边界节点、压力源或带外部注入的节点")
        self._check_topology(unknown)

        # 总压边界节点（total_pressure，无静压）：容器内流速趋零，
        # 静压 = 总压原值，直达元件方程。管口动压头属于元件方程内部
        # 的 arm1_total 项（FM 口径自反馈），在此自洽闭环——不得再做
        # 外层动压扣减：历史上此处的 p_s = P0 − ½ρv² 外层松弛与元件
        # 内动压反馈双重计入，首轮正常解之后静压被压低 ½ρv²，一旦低
        # 于下游静压（FM 口径动压头可远大于净压差），元件按静压差误判
        # 倒灌，动压头从"自抵消"变"双侧叠加"（驱动 = 净压差 + 2×动压），
        # 形成 2Cd²>1 的正反馈、发散锁进倒灌伪不动点（flowmaster_test4
        # 案例：−38.8 g/s、v=167 m/s、converged 误报）。FM 报告亦实证
        # 边界节点静压 = 设定值原值、无动压扣减。
        self._total_bc = {
            n: float(props["total_pressure"])
            for n, props in self.network.nodes.items()
            if props.get("pressure") is None
            and props.get("total_pressure") is not None}
        # 压力源（FM Source: Pressure）并入边界映射，源值优先于节点
        # props（同节点冲突由拓扑校验 lint 警告）：总压口径并入
        # _total_bc（滞止容器语义），静压口径入 _src_static；带
        # reference_diameter 的静压源节点压力不是定值（p_eff = p_s +
        # ½ρ(Q/A_ref)² 随源供给量自洽），单独收集走外循环
        self._ref_srcs = {}
        for comp in self.network.components.values():
            ptype = getattr(comp, "pressure_type", None)
            if ptype == "total":
                self._total_bc[comp.upstream] = float(comp.pressure)
            elif ptype == "static":
                if getattr(comp, "reference_diameter", None):
                    self._ref_srcs[comp.upstream] = comp
                else:
                    self._src_static[comp.upstream] = float(comp.pressure)
        self._bc_static = dict(self._total_bc)
        if not self._ref_srcs:
            result = self._solve_once(known, unknown, idx, known_set,
                                      inflow, fluid_map)
            result["outer_passes"] = 1
            return result
        return self._solve_ref_sources(known, unknown, idx, known_set,
                                       inflow, fluid_map)

    def _ref_dyn_head(self, comp, supply: float) -> float:
        """参考直径截面动压头 [Pa]：½ρ(Q/A_ref)²；倒灌（供给 ≤ 0）clamp 0。

        注入支：液体用参考密度；气体按参考截面当地密度内环定点
        （总温 T0、静温 T0 − v²/2cp），与孔板 arm1 动压同式。FM
        Source: Pressure 静压口径 Reference Diameter 语义：源给定
        静压位于参考直径截面，节点腔室总压 = p_s + 动压头（复现
        FM 报告"节点值 = 源给定 + 源臂速度头"）。

        倒灌支 clamp 为 0：FM 静压源吸收时节点按设定静压处理
        （报告实证静压边界节点 = 设定值原值），且吸收减速增压属
        源臂内部语义，网络侧不再叠加；clamp 同时使 g 在倒灌支上
        线性化（g = p − p_s），防止割线探针跨 inject/extract kink
        失真。
        """
        a_ref = comp.reference_area()
        if supply <= 0.0 or not a_ref:
            return 0.0
        if not self._is_gas:
            v = supply / a_ref
            return 0.5 * self.fluid.density * v * v
        rho = self.fluid.density
        for _ in range(20):
            v = supply / (rho * a_ref)
            head = 0.5 * rho * v * v
            t_loc = max(self._t0_ref - v * v / (2.0 * self.fluid.cp), 30.0)
            rho_new = (comp.pressure + head) / (
                self.fluid.gas_constant * t_loc)
            if abs(rho_new - rho) <= 1e-6 * max(rho, 1e-12):
                rho = rho_new
                break
            rho = rho_new  # 内环增益 ~ d(ρ_new)/dρ < 0.01，无阻尼直收敛
        v = supply / (rho * a_ref)
        return 0.5 * rho * v * v

    def _solve_ref_sources(self, known, unknown, idx, known_set,
                           inflow, fluid_map) -> dict:
        """参考直径静压源外循环：p_eff = p_s + ½ρ(Q/A_ref)² 自洽。

        源供给量 Q 由整网收敛解反算（节点连续性），Q 依赖 p_eff、
        p_eff 又依赖 Q——不动点；网络导纳大（粗短管道）时定点增益
        d(head)/dQ · dQ/dp 可过 1，普通定点迭代振荡发散，改对
        g(p) = p − p_s − head(Q_net(p)) 按源割线求根（每次探针一次
        完整网络求解，热启动复用收敛解使探针廉价）。割线越界
        （p < p_s，动压头非负故根不低于 p_s）回退定点预报。

        多源时逐源 Gauss-Seidel：其余源保持当前 p_eff；每轮后做
        联合终解并校验全部源的自洽残差，达标即停（单源首轮即收敛，
        多源通常 1-2 轮）。result["outer_passes"] 为外循环网络求解
        总次数。
        """
        eff = {nid: float(c.pressure) for nid, c in self._ref_srcs.items()}
        tol = max(1e-4, 1e-9 * max(abs(float(c.pressure))
                                   for c in self._ref_srcs.values()))
        n_solves = 0
        result: dict = {}
        for _pass in range(6):
            for nid, comp in self._ref_srcs.items():
                p_s = float(comp.pressure)
                key = "mass_flow" if self._is_gas else "flow_rate"

                def _supply(p_eff: float) -> tuple[float, dict]:
                    nonlocal n_solves
                    self._src_static[nid] = p_eff
                    r = self._solve_once(known, unknown, idx, known_set,
                                         inflow, fluid_map)
                    n_solves += 1
                    return r["components"][comp.component_id][key], r

                p_prev, g_prev = eff[nid], None
                p_cur = eff[nid]
                for _it in range(12):
                    q, _r = _supply(p_cur)
                    head = self._ref_dyn_head(comp, q)
                    g = p_cur - p_s - head
                    if abs(g) <= tol:
                        break
                    if g_prev is not None and g != g_prev:
                        p_new = p_cur - g * (p_cur - p_prev) / (g - g_prev)
                        if not math.isfinite(p_new) or p_new < p_s:
                            p_new = p_s + head  # 割线越界：回退定点预报
                    else:
                        p_new = p_s + head
                    p_prev, g_prev = p_cur, g
                    p_cur = p_new
                eff[nid] = p_cur
            # 联合终解：所有源同时置于最终 p_eff，校验自洽残差
            for nid, comp in self._ref_srcs.items():
                self._src_static[nid] = eff[nid]
            result = self._solve_once(known, unknown, idx, known_set,
                                      inflow, fluid_map)
            n_solves += 1
            worst = 0.0
            for nid, comp in self._ref_srcs.items():
                key = "mass_flow" if self._is_gas else "flow_rate"
                q = result["components"][comp.component_id][key]
                worst = max(worst, abs(eff[nid] - float(comp.pressure)
                                       - self._ref_dyn_head(comp, q)))
            if worst <= 10.0 * tol:
                break
        result["outer_passes"] = n_solves
        # 外循环自洽标记：增益 > 1 的不适定用法（参考截面远小于连接
        # 管道且驱动充裕，物理上对应参考截面壅塞）无有限解，逐源割线
        # 与联合终解始终不吻合——显式标记而非静默给出不自洽结果
        result["ref_source_converged"] = worst <= 10.0 * tol
        return result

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
        flows: dict[str, float] = {}
        for comp in self.network.components.values():
            if getattr(comp, "single_port", False):
                continue
            fluid = self._fluid_for(comp, fluid_map)
            dp = node_pressures[comp.upstream] - node_pressures[comp.downstream]
            m = self._comp_mass_flow(comp, node_pressures[comp.upstream],
                                     node_pressures[comp.downstream], fluid)
            q = self._q_local.get(
                comp.component_id, m / fluid.density if m else 0.0)
            flows[comp.component_id] = (q if not self._is_gas else m)
            info = {"flow_rate": q, "mass_flow": m, "pressure_drop": dp,
                    "dp_rotation": self._dp_rot.get(comp.component_id, 0.0)}
            if hasattr(comp, "velocity"):
                info["velocity"] = comp.velocity(abs(q))
            components[comp.component_id] = info

        # 源元件结果：流量源 = 给定注入；压力源 = 节点连续性反算的
        # 供给量（Σ流入 − Σ流出 + 外部注入 + 同节点流量源）
        rho_ref = self.fluid.density
        for comp in self.network.components.values():
            if not getattr(comp, "single_port", False):
                continue
            nid = comp.upstream
            if hasattr(comp, "direction"):  # 流量源
                s = comp.signed_injection(self._is_gas)
            else:  # 压力源：供给量 = Σ流出 − Σ流入 − 外部注入 − 同节点流量源
                # （节点平衡 Σ入 − Σ出 + 注入 + 源供给 = 0 的反解）
                s = -self.network.nodes[nid].get("inflow", 0.0)
                if self._is_gas:
                    s = s * rho_ref
                for c2 in self.network.components.values():
                    if getattr(c2, "single_port", False):
                        if c2 is not comp and c2.upstream == nid \
                                and hasattr(c2, "direction"):
                            s -= c2.signed_injection(self._is_gas)
                        continue
                    f2 = flows.get(c2.component_id, 0.0)
                    if c2.upstream == nid:
                        s += f2
                    if c2.downstream == nid:
                        s -= f2
            m = s if self._is_gas else s * rho_ref
            q = s if not self._is_gas else (s / rho_ref if rho_ref else 0.0)
            info = {"flow_rate": q, "mass_flow": m,
                    "pressure_drop": 0.0, "dp_rotation": 0.0}
            if getattr(comp, "reference_diameter", None) is not None:
                # 参考直径静压源：有效节点压力 = p_s + 动压头（外循环
                # 自洽值），与源给定值区分展示
                info["pressure_eff"] = float(node_pressures[nid])
            components[comp.component_id] = info

        return {
            "converged": converged,
            "iterations": iterations,
            "residual": residual,
            "compressible": self._is_gas,
            "choked": sorted(self._choked),
            "node_pressures": node_pressures,
            "components": components,
        }

    def _fluid_for(self, comp, fluid_map: dict | None):
        """元件级物性：fluid_map 优先，退回统一 fluid。"""
        if fluid_map:
            return fluid_map.get(comp.component_id, self.fluid)
        return self.fluid

    # ---------------------------------------------------------------- 可压缩

    def _setup_compressible(self) -> None:
        """参考总温：源元件 total_temperature 优先，其次节点给定值。

        FM 语义中进气温度由源元件给定（Source: Pressure 的 Constant
        Temperature）；节点 total_temperature 是面板快捷输入。两者并存
        且数值不同时，以更具体的源元件值为准覆盖节点值（热求解器播种
        同此优先级），节点旧值无需手动清除。同类多个不同值并存则口径
        不定，逐级退回：源值唯一 > 节点值唯一 > 工质温度。
        """
        src_t0s = {round(float(c.total_temperature), 6)
                   for c in self.network.components.values()
                   if getattr(c, "total_temperature", None) is not None}
        node_t0s = {round(float(props["total_temperature"]), 6)
                    for props in self.network.nodes.values()
                    if props.get("total_temperature") is not None}
        if len(src_t0s) == 1:
            self._t0_ref = src_t0s.pop()
        elif len(node_t0s) == 1:
            self._t0_ref = node_t0s.pop()
        else:
            self._t0_ref = self.fluid.temperature
        self._choked = set()
        self._q_local = {}
        self._dp_rot = {}
        # 导管旋转由行进方程内部计入（ρω²H·dH/dx），同步网络角速度
        for comp in self.network.components.values():
            if hasattr(comp, "march_hydraulic"):
                comp.omega = self._omega

    def _rotation_head(self, comp, rho: float) -> float:
        """离心增压驱动贡献 [Pa]：½ρω²(r_dn² − r_up²)。

        旋转流场静压沿半径增大（dp/dr = ρω²r），故 r_dn > r_up 的
        外流获得有利驱动，内流为逆压项；与流向无关（体力势差）。
        内部导管不适用：旋转已在行进方程内计入（ρω²H·dH/dx）。
        """
        if hasattr(comp, "march_hydraulic"):
            return 0.0
        r_in = getattr(comp, "r_in", None)
        r_out = getattr(comp, "r_out", None)
        if self._omega == 0.0 or r_in is None or r_out is None or rho <= 0:
            return 0.0
        dp = 0.5 * rho * self._omega ** 2 * (r_out ** 2 - r_in ** 2)
        self._dp_rot[comp.component_id] = dp
        return dp

    def _coriolis_multiplier(self, comp, q: float) -> float:
        """科氏力摩擦乘子 M = 1 + k·Ro，Ro = ω·D_h/|w|。

        旋转通道内科氏力驱动二次流，增强摩擦/换热；经验系数 k 由元件
        属性 coriolis_k 给定（默认 1.0，Ro~0.2 时摩擦增 20%）。孔板类
        不适用（Cd 已综合），D_h 缺失或零流量时返回 1。内部导管的
        旋转增强（Cf_rot/Ch_rot）在行进方程内计入，不再叠加。
        """
        if hasattr(comp, "march_hydraulic"):
            return 1.0
        k = getattr(comp, "coriolis_k", None)
        k = 1.0 if k is None else k
        if self._omega == 0.0 or k == 0:
            return 1.0
        d_h = getattr(comp, "hydraulic_diameter", None) \
            or getattr(comp, "diameter", None)
        if not d_h or hasattr(comp, "Cd") or not hasattr(comp, "velocity"):
            return 1.0
        w = comp.velocity(abs(q))
        if w <= 0.0:
            return 1.0
        return 1.0 + abs(k) * self._omega * d_h / w

    def _local_density(self, p_avg: float, v: float, fluid) -> float:
        """当地密度 = p̄/(R·T)，T = T0 − v²/2cp（绝热）。"""
        t_loc = max(self._t0_ref - v * v / (2.0 * fluid.cp), 30.0)
        return p_avg / (fluid.gas_constant * t_loc)

    def _orifice_mass_flow(self, comp, p_up: float, p_dn: float,
                           fluid) -> float:
        """可压缩孔板质量流量 [kg/s]（含壅塞，带符号）。

        Flowmaster "Cd Discrete Loss" 语义（全面对齐，文档 Eq2-4）：
          mdot = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1·Z))
          P_t1    = arm1 总压 = 节点静压 + 孔口动压头 ρ(Q/A)²/2（+旋转增压）
          P_stat2 = arm2 静压 = 下游节点静压
          T_t1    = arm1 总温
        即驱动压差 = 节点静压差 + 孔口动压头（射流出口动压全额回收）。
        与行业标准"静压→静压"口径相比同 Cd 流量偏大；采用该口径以与
        Flowmaster 对标一致（经三轮对标验证：总压→arm2 静压结构成立）。

        p1, p2 的节点压力为容器口径：静压边界 = 设定静压；总压边界 =
        总压原值（容器内流速趋零，静压 = 总压，不做动压扣减——动压头
        由下方 _arm1_total 在元件方程内自洽计入）。
        """
        gamma = fluid.gamma
        r_gas = fluid.gas_constant
        dp = p_up - p_dn
        sign = 1.0 if dp >= 0 else -1.0
        p1, p2 = (p_up, p_dn) if dp >= 0 else (p_dn, p_up)
        if p1 <= 0.0 or p2 <= 0.0:
            raise ValueError(
                f"孔板 {comp.component_id} 出现非正压力，可压缩模式要求"
                "节点静压为正（请检查边界条件）")
        crit = (2.0 / (gamma + 1.0)) ** (gamma / (gamma - 1.0))
        t0 = self._t0_ref
        rho1 = p1 / (r_gas * t0)

        def _fm_flow(p1_eff: float, area_eff: float) -> float:
            """Flowmaster Eq2-3：进口总压 p1_eff → arm2 静压 的孔口流量。"""
            if p2 >= p1_eff:
                # 无正驱动（含割线/倒灌支探针越界）：无流。
                # ψ 公式在 p2/p1_eff > 1 时根号内为负，必须拦截。
                return 0.0
            if p2 / p1_eff <= crit:
                return (area_eff * p1_eff
                        * math.sqrt(gamma / r_gas / t0)
                        * crit ** ((gamma + 1.0) / (2.0 * (gamma - 1.0))))
            ratio = p2 / p1_eff
            x = ratio ** (2.0 / gamma) - ratio ** ((gamma + 1.0) / gamma)
            return (area_eff * p1_eff
                    * math.sqrt(2.0 * gamma / (r_gas * t0 * (gamma - 1.0))
                                * x))

        def _arm1_total(m: float) -> float:
            """arm1 总压 = 节点静压 + 旋转增压 + 孔口动压头 ρ(Q/A)²/2。"""
            rho_e, p_e = rho1, p1
            for _ in range(3):
                rho_e = p_e / (r_gas * t0)
                v1 = abs(m) / (rho_e * comp.area) if m else 0.0
                p_e = (p1 + self._rotation_head(comp, rho_e)
                       + 0.5 * rho_e * v1 * v1)
            return p_e

        def _resid(m: float) -> float:
            return m - _fm_flow(_arm1_total(m), comp.Cd * comp.area)

        # 割线法解 m = _fm_flow(arm1 总压(m))：动压头反馈增益接近 1
        # （Cd 较大时），普通定点迭代收敛过慢，割线法 ~6 步达 1e-10。
        m0, f0 = 0.0, _resid(0.0)
        m1 = _fm_flow(_arm1_total(m0), comp.Cd * comp.area)
        f1 = _resid(m1)
        for _ in range(12):
            if abs(f1) <= 1e-10 * max(abs(m1), 1e-30) or f1 == f0:
                break
            m2 = m1 - f1 * (m1 - m0) / (f1 - f0)
            if not math.isfinite(m2) or m2 <= 0.0:
                m2 = _fm_flow(_arm1_total(m1), comp.Cd * comp.area)  # 割线越界：回退一步定点
            m0, f0 = m1, f1
            m1 = m2
            f1 = _resid(m1)
        p1_eff = _arm1_total(m1)
        if p2 / p1_eff <= crit:
            self._choked.add(comp.component_id)
        else:
            self._choked.discard(comp.component_id)
        rho1 = p1_eff / (r_gas * t0)
        self._q_local[comp.component_id] = sign * abs(m1) / rho1
        return sign * m1

    def _duct_mass_flow(self, comp, p_up: float, p_dn: float,
                        fluid) -> float:
        """内部导管质量流量 [kg/s]（带符号）：FM 口径行进求解。

        端口连接语义（FM dry node 腔室口径——FM 网络节点为滞止腔室）：
        - 进口：边界节点（总压/静压设定，均为滞止容器，P0 = 节点值）
          端口静压 Ps = P0 − ½ρV²（加速进导管可逆，动压头由连续性
          自洽计入，不经过 _tap_solve）；内部节点静压直连（duct-duct /
          duct-pipe 交界面积连续时动压头自然抵消）。
        - 出口：静压直连。射流排入腔室时动压头在腔室内耗散，腔室
          总压 = 出口静压（FM 排气口径）——若按"出口滞止回收"定义
          （Ps + ½ρV² = P0），流量响应在 p_in→P0_out 处出现平方根
          尖点（动压增益压过摩擦时出口滞止压力随流量先升），牛顿
          在尖点处步长趋零无法收敛；静压直连响应单调，物理上对应
          导管排入大腔。

        march 从进口端口绝对静压起步（RK4 积分动量+能量方程，旋转
        体力项 ρω²H·dH/dx 在方程内），扫描+二分求 ṁ 使出口端口静压
        吻合下游节点。行进按流向定向：逆流时几何反向采样。
        """
        nodes = self.network.nodes

        def _is_boundary(nid: str) -> bool:
            return (nid in self._total_bc
                    or nodes.get(nid, {}).get("pressure") is not None)

        dp = p_up - p_dn
        sign = 1.0 if dp >= 0 else -1.0
        p1, p2 = (p_up, p_dn) if sign > 0 else (p_dn, p_up)
        reverse = sign < 0
        t0 = self._t0_ref
        up_id = comp.downstream if reverse else comp.upstream
        boundary_in = _is_boundary(up_id)

        def _port2(m: float) -> tuple[float, dict]:
            """给定质量流量的出口端口静压与行进剖面。"""
            ps1 = p1
            # 损失系数 K 口径（FM Compressible Flow Loss Coefficient）：
            # FM 以 Δp = K·½ρV² 代数口径处理整管压差，进口动压头不计入
            # 驱动（报告数值自洽：150 Pa = 0.4336·½·12.87·7.34²），故跳过
            # 滞止换算，节点总压直接作为行进起点静压。
            loss_k = getattr(comp, "friction_option", None) == "loss_k"
            if boundary_in and not loss_k:
                # 进口滞止换算：Ps = P0 − ½ρV²（V 由连续性自洽）
                a1 = comp.area_at(0.0 if not reverse else comp.length)
                for _ in range(8):
                    rho1 = ps1 / (fluid.gas_constant * t0)
                    v1 = m / (rho1 * a1) if m > 0.0 else 0.0
                    ps1 = p1 - 0.5 * rho1 * v1 * v1
            res = comp.march_hydraulic(ps1, t0, m, fluid, reverse=reverse)
            return res["p_out"], res

        def _f(m: float):
            """出口端口压力残差；行进非物理（壅塞/非正静压）返回 None
            表示连续支到此结束。"""
            try:
                p2c, _res = _port2(m)
                return p2c - p2
            except ValueError:
                return None

        # 从零流向上扫描第一个连续支变号点再求根。出口滞止压力随流量
        # 的响应非单调：小流量区动压增益可压过摩擦（f·L/D<1 时出口
        # 滞止压力先升），故 f0<0 不代表无解——真实平衡可能是动压把
        # 出口滞止压力顶回目标值；反过来 f0>0 也可能只在衰减支交零。
        # 几何倍增扫描保证跨越根的相邻探针变号；壅塞截断（None）不产
        # 伪根，无根时按零流返回（外层牛顿以不收敛呈现，避免中途抛错
        # 打断迭代）。
        f0 = _f(0.0)
        if f0 is None:
            f0 = -1.0
        root = None
        if f0 == 0.0:
            root = 0.0
        else:
            lo_m, lo_f = 0.0, f0
            hi = max(1e-9, 1e-7 * fluid.density * comp.flow_area)
            for _ in range(80):
                fh = _f(hi)
                if fh is None:
                    # 探针越过连续支末端（壅塞/非物理触发是流量单调
                    # 的，连续支为区间前缀）：二分回退找末端 m_c；末
                    # 端 f<0 说明变号发生在 [lo_m, m_c) 内
                    a, b = lo_m, hi
                    m_c, f_c = lo_m, lo_f
                    for _ in range(60):
                        mid = 0.5 * (a + b)
                        fm = _f(mid)
                        if fm is None:
                            b = mid
                        else:
                            a = m_c = mid
                            f_c = fm
                    if f_c < 0.0:
                        root = brentq(lambda mm: _f(mm), lo_m, m_c,
                                      xtol=1e-12, rtol=1e-12)
                    break
                if lo_f == 0.0 or lo_f * fh < 0.0:
                    root = brentq(lambda mm: _f(mm), lo_m, hi,
                                  xtol=1e-12, rtol=1e-12)
                    break
                lo_m, lo_f = hi, fh
                hi *= 2.0
        if root is None:
            self._q_local[comp.component_id] = 0.0
            return 0.0
        _p2c, res = _port2(root)
        rho_in = res["rho_in"]
        self._q_local[comp.component_id] = sign * root / rho_in
        return sign * root

    def _tap_solve(self, comp, p_up: float, p_dn: float, fluid,
                   flow_fn) -> tuple[float, float, float, float]:
        """总压边界管口动压头 + 密度联合定点，返回 (dyn_u, dyn_d, q, rho)。

        容器内流速趋零、管口加速（倒灌时管口减速进容器亦然），
        静压 = 总压 − ½ρv²，方向无关（Bernoulli 对 ±v 对称）；dyn 与
        当地密度必须同环收敛——分开割裂会让 flow_fn 吃错密度。

        求解策略：g(x) = n·½ρ·v(q(ΔP−x))² − x 对湍管/层流均严格单调
        递减、两端必变号，brentq 全局收敛到唯一根——定点 dyn = f(dyn)
        的增益 k 在 dyn 过半时 |k|>1，无阻尼定点超调锁负支（孔板外层
        松弛倒灌发散的同型病）、临界区纯阻尼又收敛极慢，割线线性化在
        高增益区同样失真，故弃用迭代改求根。密度 ρ 与 x 外层阻尼定点。
        历史上此换算在 solve() 里做节点级外层松弛（对相邻所有元件
        统一扣 max|v| 动压），与孔板 FM 口径 arm1 动压自反馈双重计入，
        诱发倒灌发散伪不动点（flowmaster_test4 案例），已按元件下放；
        孔板 FM 口径不经过此换算——FM 的 arm1 动压在
        _orifice_mass_flow 内自洽，外层再扣即双重计入。
        """
        n_side = ((comp.upstream in self._total_bc)
                  + (comp.downstream in self._total_bc))
        if n_side == 0:
            # 纯静压边界：无管口换算，仅保留密度定点语义
            q = flow_fn(p_up - p_dn, fluid.density)
            v = comp.velocity(abs(q)) if hasattr(comp, "velocity") else 0.0
            rho = (self._local_density(0.5 * (p_up + p_dn), v, fluid)
                   if v > 0.0 else fluid.density)
            return 0.0, 0.0, q, rho

        def _dyn_of(q_val: float) -> float:
            v = comp.velocity(abs(q_val)) if hasattr(comp, "velocity") else 0.0
            if v <= 0.0:
                return 0.0
            rho_tap = (self._local_density(p_up, v, fluid) if self._is_gas
                       else fluid.density)
            return n_side * 0.5 * rho_tap * v * v

        dp0 = p_up - p_dn
        if dp0 <= 0.0:
            # 固有负驱动（下游压力更高，物理倒灌）：按符号直算，
            # 管口动压维持旧口径不扣——不是动压超调，勿回退锁零
            q = flow_fn(dp0, fluid.density)
            return 0.0, 0.0, q, fluid.density

        rho = self._local_density(0.5 * (p_up + p_dn), 0.0, fluid) \
            if self._is_gas else fluid.density
        if _dyn_of(flow_fn(dp0, rho)) <= 0.0:
            # 无流速属性（纯阻尼元件）：无管口动压，一步直达
            q = flow_fn(dp0, rho)
            return 0.0, 0.0, q, rho

        # dyn 定点方程 x = f(x)（f = n·½ρ_tap·v²，v 随 x 增大而减小）
        # 的增益 |f'| 在高马赫/细管区可远大于 1（dyn 过半时定点发散、
        # 纯阻尼收敛又极慢，割线线性化在高增益区同样失真——曾把
        # 2e5 Pa 驱动解成 200 Pa，流量虚小 25 倍）；f 严格单调递减
        # → g(x) = f(x) − x 严格单调递减、g(0) ≥ 0 > g(dp0)，brentq
        # 全局收敛到唯一根。密度 ρ（flow_fn 用）与 x 外层阻尼定点，
        # 收敛后与"等效静压边界"解的密度定点逐式一致（p̄ 同式）。
        x = 0.0
        for _ in range(8):
            x = brentq(lambda xx: _dyn_of(flow_fn(dp0 - xx, rho)) - xx,
                       0.0, dp0, xtol=1e-9, rtol=1e-12)
            q = flow_fn(dp0 - x, rho)
            v = comp.velocity(abs(q)) if hasattr(comp, "velocity") else 0.0
            if not self._is_gas:
                break
            rho_new = self._local_density(0.5 * (p_up + p_dn - x), v, fluid)
            if abs(rho_new - rho) <= 1e-4 * max(rho, 1e-12):
                rho = rho_new
                break
            rho = 0.5 * rho + 0.5 * rho_new
        # n_side=1：动压只在一侧 → x = dyn_side；n_side=2：两侧同 dyn → x = 2·dyn
        dyn_u = x / n_side if comp.upstream in self._total_bc else 0.0
        dyn_d = x / n_side if comp.downstream in self._total_bc else 0.0
        return dyn_u, dyn_d, q, rho

    def _comp_mass_flow(self, comp, p_up: float, p_dn: float, fluid) -> float:
        """元件质量流量 [kg/s]（带符号，上游->下游为正）。

        液体：ρ_ref·Q(dp)。气体（孔板以外）：所有压降公式对密度线性，
        用当地密度代理定点迭代 2-5 轮——压降用当地 ρ 重估、当地流速
        算动温、理想气体更新密度，收敛即为准一维可压缩解。
        总压边界节点的管口静压换算（−½ρv²）由 _tap_solve 用本元件
        流量自洽完成；静压边界与孔板元件不换算（见 _tap_solve）。
        静压-静压路径与历史版本逐位一致（多解分支网络的落点依赖
        迭代路径，口径一动解就可能翻支）。
        """
        has_total = (comp.upstream in self._total_bc
                     or comp.downstream in self._total_bc)
        if not self._is_gas:
            dp = p_up - p_dn
            if has_total:
                dyn_u, dyn_d, _, _ = self._tap_solve(
                    comp, p_up, p_dn, fluid,
                    lambda d, r: comp.flow_at(d, fluid))
                dp = p_up - dyn_u - (p_dn - dyn_d)
            if self._omega == 0.0:
                q = comp.flow_at(dp, fluid)  # 无旋转：精确一步
            else:
                dp_rot = dp + self._rotation_head(comp, fluid.density)
                k = getattr(comp, "coriolis_k", None)
                k = 1.0 if k is None else k
                d_h = getattr(comp, "hydraulic_diameter", None) \
                    or getattr(comp, "diameter", None)
                # 乘子不适用（孔板 Cd 已综合）或被禁用：一步精确
                if k == 0 or not d_h or hasattr(comp, "Cd"):
                    q = comp.flow_at(dp_rot, fluid)
                else:
                    # M-w 耦合对 M 单调（w 随 M 降、C/w 随 M 增）：求根
                    def g(m: float) -> float:
                        qm = comp.flow_at(dp_rot / m, fluid)
                        return m - 1.0 - k * self._omega * d_h \
                            / comp.velocity(abs(qm))

                    m_sol = brentq(g, 1.0, 1.0e7, xtol=1e-10, rtol=1e-12)
                    q = comp.flow_at(dp_rot / m_sol, fluid)
            self._q_local[comp.component_id] = q  # 变物性 fluid_map 时密度≠参考
            return fluid.density * q
        if hasattr(comp, "march_hydraulic"):
            return self._duct_mass_flow(comp, p_up, p_dn, fluid)
        if _is_orifice_like(comp):
            return self._orifice_mass_flow(comp, p_up, p_dn, fluid)
        p_avg = 0.5 * (p_up + p_dn)
        rho = fluid.density
        q = 0.0
        pu, pd = p_up, p_dn
        if has_total:
            dyn_u, dyn_d, q, rho = self._tap_solve(
                comp, p_up, p_dn, fluid,
                lambda d, r: comp.flow_at(d, _DensityFluid(fluid, r)))
            pu, pd = p_up - dyn_u, p_dn - dyn_d
        if self._omega == 0.0:
            if has_total:
                self._q_local[comp.component_id] = q
                return rho * q
            for _ in range(5):  # 无旋转：密度定点（乘子恒 1，无阻尼需要）
                q = comp.flow_at(pu - pd, _DensityFluid(fluid, rho))
                v = comp.velocity(abs(q)) if hasattr(comp, "velocity") else 0.0
                rho_new = self._local_density(p_avg, v, fluid)
                if abs(rho_new - rho) <= 1e-4 * max(rho, 1e-12):
                    rho = rho_new
                    break
                rho = 0.5 * rho + 0.5 * rho_new
            self._q_local[comp.component_id] = q
            return rho * q
        for _ in range(8):  # 旋转：科氏乘子 M∝1/w 与流量耦合，阻尼防振荡
            dp_eff = (pu - pd) + self._rotation_head(comp, rho)
            q_new = comp.flow_at(dp_eff / self._coriolis_multiplier(comp, q),
                                 _DensityFluid(fluid, rho))
            if abs(q_new - q) <= 1e-9 + 1e-6 * abs(q_new):
                q = q_new
                break
            q = 0.5 * q + 0.5 * q_new
            v = comp.velocity(abs(q)) if hasattr(comp, "velocity") else 0.0
            rho_new = self._local_density(p_avg, v, fluid)
            if abs(rho_new - rho) <= 1e-4 * max(rho, 1e-12):
                rho = rho_new
                continue
            rho = 0.5 * rho + 0.5 * rho_new
        self._q_local[comp.component_id] = q
        return rho * q

    def _node_sets(self) -> tuple[list, list]:
        """划分压力边界节点与未知压力节点。

        边界 = 静压边界（pressure）、总压边界（total_pressure 且未给
        静压；同时给出时静压优先）或压力源元件所在节点。
        """
        src_nodes = set()
        for comp in self.network.components.values():
            if getattr(comp, "pressure_type", None) in ("total", "static"):
                src_nodes.add(comp.upstream)
        known = [n for n, props in self.network.nodes.items()
                 if props.get("pressure") is not None
                 or (props.get("total_pressure") is not None
                     and props.get("pressure") is None)
                 or n in src_nodes]
        known_set = set(known)
        unknown = [n for n in self.network.nodes if n not in known_set]
        return known, unknown

    def _check_topology(self, unknown: list) -> None:
        """校验拓扑：未知节点必须连接元件（源元件的单端口也算连接）。"""
        connected: set[str] = set()
        for c in self.network.components.values():
            connected.add(c.upstream)
            if c.downstream is not None:
                connected.add(c.downstream)
        for n in unknown:
            if n not in connected:
                raise ValueError(f"未知节点 {n} 未连接任何元件")

    def _pressures(self, p_vec: np.ndarray, idx: dict, known_set: set) -> dict:
        """组合边界压力与未知压力向量为 {节点: 压力}。"""
        p_all = {n: self._boundary_pressure(n) for n in known_set}
        p_all.update({n: p_vec[i] for n, i in idx.items()})
        return p_all

    def _comp_flow(self, comp, p_up: float, p_dn: float, fluid) -> float:
        """残差/雅可比用流量：气体 kg/s（质量守恒），液体 m³/s（体积守恒）。

        液体回到体积单位以保持历史行为（容差语义不变）；气体质量
        流量由 _comp_mass_flow 给出。
        """
        if not self._is_gas:
            q = comp.flow_at(p_up - p_dn, fluid)
            self._q_local[comp.component_id] = q
            return q
        return self._comp_mass_flow(comp, p_up, p_dn, fluid)

    def _max_flow(self, p_vec, idx: dict, known_set: set,
                  fluid_map: dict | None = None) -> float:
        """当前节点压力下各元件流量绝对值的最大值（液体 m³/s，气体 kg/s）。"""
        p_all = self._pressures(p_vec, idx, known_set)
        return max((abs(self._comp_flow(
                    comp, p_all[comp.upstream], p_all[comp.downstream],
                    self._fluid_for(comp, fluid_map)))
                    for comp in self.network.components.values()
                    if not getattr(comp, "single_port", False)), default=0.0)

    def _residuals(self, p_vec: np.ndarray, idx: dict,
                   known_set: set, inflow: np.ndarray,
                   fluid_map: dict | None = None) -> np.ndarray:
        """未知节点守恒残差：液体 [m³/s]（体积），气体 [kg/s]（质量）。"""
        p_all = self._pressures(p_vec, idx, known_set)
        F = np.zeros(len(idx))
        for comp in self.network.components.values():
            if getattr(comp, "single_port", False):
                continue  # 源元件：注入已在 inflow 向量中，不构成流动边
            fluid = self._fluid_for(comp, fluid_map)
            f = self._comp_flow(comp, p_all[comp.upstream],
                                p_all[comp.downstream], fluid)
            iu, idn = idx.get(comp.upstream), idx.get(comp.downstream)
            if iu is not None:
                F[iu] -= f  # 流出未知上游节点
            if idn is not None:
                F[idn] += f  # 流入未知下游节点
        return F + inflow

    def _jacobian(self, p_vec: np.ndarray, idx: dict, known_set: set,
                  fluid_map: dict | None = None) -> np.ndarray:
        """数值雅可比：dF_i/dp_j，由元件流量曲线中心差分组装。"""
        p_all = self._pressures(p_vec, idx, known_set)
        J = np.zeros((len(idx), len(idx)))
        for comp in self.network.components.values():
            if getattr(comp, "single_port", False):
                continue  # 源元件不依赖节点压力（强加注入），零导数
            fluid = self._fluid_for(comp, fluid_map)
            iu, idn = idx.get(comp.upstream), idx.get(comp.downstream)
            if iu is None and idn is None:
                continue  # 两端均为压力边界，不影响未知量
            dp = p_all[comp.upstream] - p_all[comp.downstream]
            # 步长随压差缩放：近零阻尼元件的压差可低至 1e-5 Pa，固定
            # 1 Pa 步长会把 dQ/dp 低估几个量级，使迭代停滞
            h = max(1e-6, 1e-4 * abs(dp))  # Pa，差分步长
            df = (self._comp_flow(comp, p_all[comp.upstream] + h,
                                  p_all[comp.downstream], fluid)
                  - self._comp_flow(comp, p_all[comp.upstream] - h,
                                    p_all[comp.downstream], fluid)) / (2.0 * h)
            # f = F(p_up - p_down)：df/dp_up = +df, df/dp_down = -df
            # F[u] -= f, F[d] += f
            if iu is not None:
                J[iu, iu] -= df
                if idn is not None:
                    J[iu, idn] += df
            if idn is not None:
                J[idn, idn] -= df
                if iu is not None:
                    J[idn, iu] += df
        return J
