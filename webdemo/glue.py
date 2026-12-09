"""FlowTurbine 在线演示粘合层（在浏览器 Pyodide 中运行）。

前置条件（由 JS 端准备）：
- numpy / scipy 已通过 loadPackage 加载；
- 全局变量 WHEEL_FILES: [文件名...]，对应 wheel 已写入 Pyodide FS 的
  /wheels_cache/<文件名>；
- 全局变量 PROPS_FITS_JSON: 物性拟合系数 JSON 字符串（CoolProp 真值拟合）。

职责：安装 wheel -> 用拟合物性桩替换 CoolProp -> 定义演示算例与求解入口
solve_case(preset_id, params_json) -> json 字符串。
"""

import io
import json
import sys
import time
import types
import zipfile

import numpy as np  # noqa: F401  （fluids/scipy 依赖，确保已就位）

print("安装 flowturbine / fluids ...")
try:
    import flowturbine  # noqa: F401  （CPython 环境已安装则跳过）

    print("已安装，跳过 wheel 安装")
except ModuleNotFoundError:
    import sysconfig as _sysconfig

    _sp = _sysconfig.get_paths()["purelib"]
    for name in WHEEL_FILES:  # noqa: F821
        path = "/wheels_cache/" + name
        with open(path, "rb") as f:
            data = f.read()
        zipfile.ZipFile(io.BytesIO(data)).extractall(_sp)
    print("安装完成")

# ---------------------------------------------------------------- 物性桩
# 以 CoolProp 为真值源离线拟合的多项式（见 webdemo/gen_props_fits.py）。
# Air:   T 300-1000 K, P 0.1-2.0 MPa（最大误差 <0.8%）
# Water: T 285-370  K, P 0.2-1.0 MPa（最大误差 <0.1%）
# STUB_PROPS="0" 时不打桩（CPython 对拍验证用真实 CoolProp）。
_FITS = json.loads(PROPS_FITS_JSON)  # noqa: F821
_AIR_R = 287.058
_RANGE = {"Air": (300.0, 1000.0, 1.0e5, 2.0e6),
          "Water": (285.0, 370.0, 2.0e5, 1.0e6)}
_ALIAS = {"AIR": "Air", "WATER": "Water", "H2O": "Water"}


def _polyval(coef, x):
    acc = 0.0
    for c in reversed(coef):
        acc = acc * x + c
    return acc


def _propsi(prop, n1, v1, n2, v2, fluid):
    key = _ALIAS.get(fluid.upper().split(".")[0])
    if key is None:
        raise ValueError(f"在线演示仅支持 Air / Water，不支持 {fluid}")
    t_lo, t_hi, p_lo, p_hi = _RANGE[key]
    T = min(max(v1, t_lo), t_hi)
    P = min(max(v2, p_lo), p_hi)
    if key == "Air":
        pi_, th = P / 1e6, 300.0 / T
        cz = _FITS["air"]["coef_z"]
        z = 1.0 + cz[0] * pi_ + cz[1] * pi_ * th + cz[2] * pi_ * th ** 2 \
            + cz[3] * pi_ ** 2 + cz[4] * pi_ ** 2 * th + cz[5] * pi_ ** 2 * th ** 2
        if prop == "D":
            return P / (_AIR_R * T) / z
        base = _polyval(_FITS["air"]["poly"][prop], T / 1000.0)
        c = _FITS["air"]["pcorr"][prop]
        basis = [(k, m) for k in (1, 2, 3) for m in (0, 1, 2)]
        r = 1.0 + sum(ci * pi_ ** bk * th ** bm
                      for ci, (bk, bm) in zip(c, basis))
        return base * r
    if prop == "D":
        return (_polyval(_FITS["water"]["rho"], T)
                + _polyval(_FITS["water"]["slope"], T) * (P / 1e6 - 0.6))
    return _polyval(_FITS["water"]["poly"][prop], T)


if str(STUB_PROPS) != "0":  # noqa: F821  浏览器演示: 物性拟合桩
    _m1 = types.ModuleType("CoolProp")
    _m2 = types.ModuleType("CoolProp.CoolProp")
    _m2.PropsSI = _propsi
    _m1.CoolProp = _m2
    sys.modules["CoolProp"] = _m1
    sys.modules["CoolProp.CoolProp"] = _m2
    print("物性: 内置拟合桩（Air ≤0.8% / Water ≤0.1% 相对 CoolProp）")
else:
    from CoolProp.CoolProp import PropsSI  # noqa: F401
    print("物性: CoolProp")

from flowturbine.core.components import (  # noqa: E402
    Elbow, Orifice, Pipe, Pump, RibbedChannel, Valve)
from flowturbine.core.fluid import Fluid  # noqa: E402
from flowturbine.core.network import Network  # noqa: E402
from flowturbine.core.solver.steady import SteadySolver  # noqa: E402
from flowturbine.core.thermal import ThermalSolver  # noqa: E402

print("引擎就绪")


# ---------------------------------------------------------------- 工具
def _f(x, nd=3):
    return "—" if x is None else f"{x:.{nd}f}"


def _re(comp, q, fluid):
    """元件雷诺数（按各自特征直径/流速）。"""
    if hasattr(comp, "reynolds"):
        return comp.reynolds(q, fluid)
    d = getattr(comp, "diameter", None) or getattr(comp, "d_ref", None)
    if d is None or not hasattr(comp, "velocity"):
        return None
    return fluid.density * comp.velocity(q) * d / fluid.viscosity


# ---------------------------------------------------------------- 算例
def _case_channel(p):
    """P1 肋化内冷通道换热（空气, Han 1988 90°横肋）。"""
    kw = dict(hydraulic_diameter=0.010, flow_area=1.0e-4,
              eD=0.0625, pe=float(p.get("pe", 10.0)), angle=90.0,
              aspect=1.0, n_ribbed_walls=2, correlation="han_1988_orthogonal")
    t_in = float(p.get("t_in", 700.0))
    net = Network()
    net.add_node("供气腔", pressure=1.55e6)
    net.add_node("叶外主流", pressure=1.50e6)
    net.add_node("一程顶")
    net.add_node("二程中")
    net.add_component(RibbedChannel("第一程", "供气腔", "一程顶",
                                    length=0.08, wall_temperature=float(p.get("tw1", 950.0)), **kw))
    net.add_component(RibbedChannel("第二程", "一程顶", "二程中",
                                    length=0.08, wall_temperature=float(p.get("tw2", 920.0)), **kw))
    net.add_component(Orifice("气膜孔排", "二程中", "叶外主流",
                              diameter=0.00085, Cd=0.7, count=30))
    solver = ThermalSolver(net, "Air", inlet_temperature=t_in,
                           reference_pressure=1.525e6, segments=20, max_outer=10)
    t0 = time.perf_counter()
    res = solver.solve()
    ms = (time.perf_counter() - t0) * 1e3

    cols = [("id", "元件"), ("type", "类型"), ("mdot", "质量流量", "g/s"),
            ("dp", "压降", "kPa"), ("tin", "进口温度", "K"),
            ("tout", "出口温度", "K"), ("re", "Re"), ("nu", "Nu"),
            ("h", "h", "W/(m²·K)"), ("q", "换热量", "W"), ("flag", "提示")]
    rows = []
    total_q = 0.0
    for cid, r in res.components.items():
        comp = net.components[cid]
        flag = "超出关联式范围" if r.get("extrapolated") else ""
        rows.append({"id": cid, "type": comp.__class__.__name__,
                     "mdot": _f(r.get("mass_flow", 0.0) * 1e3, 2),
                     "dp": _f(r["pressure_drop"] / 1e3, 2),
                     "tin": _f(r.get("t_in"), 1), "tout": _f(r.get("t_out"), 1),
                     "re": _f(r.get("re"), 0), "nu": _f(r.get("nu"), 1),
                     "h": _f(r.get("h"), 1), "q": _f(r.get("q_watt"), 1),
                     "flag": flag})
        total_q += r.get("q_watt") or 0.0
    nodes = [{"id": nid, "p_kpa": _f(props.get("pressure", float("nan")) / 1e3, 1)
              if props.get("pressure") is not None else "—",
              "t_k": _f(res.node_temperatures.get(nid), 1)}
             for nid, props in net.nodes.items()]
    mdot_in = res.components["第一程"]["mass_flow"] * 1e3
    summary = [
        f"外迭代{'收敛' if res.converged else '未收敛'}（{res.outer_iterations} 轮）",
        f"供气流量 {mdot_in:.2f} g/s",
        f"总换热量 {total_q:.1f} W",
        f"气膜孔排气 {res.components['气膜孔排']['t_out']:.1f} K",
        f"耗时 {ms:.0f} ms",
    ]
    return {"converged": res.converged, "summary": summary,
            "columns": cols, "rows": rows, "nodes": nodes}


def _case_pump(p):
    """P2 泵-阀供水系统（水，纯水力）。"""
    speed = float(p.get("speed", 1.0))
    opening = float(p.get("opening", 1.0))
    length = float(p.get("length", 15.0))
    net = Network()
    net.add_node("水箱", pressure=2.5e5)
    net.add_node("泵出口")
    net.add_node("弯头前")
    net.add_node("阀前")
    net.add_node("回水池", pressure=1.5e5)
    net.add_component(Pump("水泵", "水箱", "泵出口",
                           shutoff_head=30.0, rated_flow=0.006,
                           rated_head=25.0, speed=speed, efficiency=0.72))
    net.add_component(Pipe("输送管", "泵出口", "弯头前",
                           length=length, diameter=0.065))
    net.add_component(Elbow("弯头", "弯头前", "阀前", diameter=0.065))
    net.add_component(Valve("调节阀", "阀前", "回水池",
                            kv=45.0, opening=opening))
    fluid = Fluid("Water", 293.15, 2.0e5)
    solver = SteadySolver(net, fluid)
    t0 = time.perf_counter()
    hyd = solver.solve()
    ms = (time.perf_counter() - t0) * 1e3

    pump = net.components["水泵"]
    q_pump = hyd["components"]["水泵"]["flow_rate"]
    cols = [("id", "元件"), ("type", "类型"), ("q_lpm", "体积流量", "L/min"),
            ("v", "流速", "m/s"), ("dp", "压降/压升", "kPa"),
            ("re", "Re"), ("note", "备注")]
    rows = []
    for cid, r in hyd["components"].items():
        comp = net.components[cid]
        note = ""
        if isinstance(comp, Pump):
            note = f"扬程 {comp.head(q_pump):.1f} m @ 转速比 {comp.speed:.2f}"
        elif isinstance(comp, Valve):
            note = f"开度 {comp.opening * 100:.0f}%，Kv_eff {comp.kv * comp.opening:.1f}"
        elif isinstance(comp, Elbow):
            note = f"90° 圆弯，K = {comp.K:.2f}"
        elif isinstance(comp, Pipe):
            note = f"摩擦因子 f = {comp.friction(abs(r['flow_rate']), fluid):.4f}"
        re = _re(comp, abs(r["flow_rate"]), fluid) if not isinstance(comp, Pump) else None
        rows.append({"id": cid, "type": comp.__class__.__name__,
                     "q_lpm": _f(abs(r["flow_rate"]) * 60000.0, 2),
                     "v": _f(comp.velocity(abs(r["flow_rate"]))
                             if hasattr(comp, "velocity") else None, 2),
                     "dp": _f(r["pressure_drop"] / 1e3, 2),
                     "re": _f(re, 0), "note": note})
    nodes = [{"id": nid, "p_kpa": _f(props.get("pressure", float("nan")) / 1e3, 1)
              if props.get("pressure") is not None else "—", "t_k": "—"}
             for nid, props in net.nodes.items()]
    shaft = pump.shaft_power(q_pump, fluid)
    summary = [
        f"{'收敛' if hyd['converged'] else '未收敛'}（{hyd['iterations']} 次迭代）",
        f"系统流量 {q_pump * 3600.0:.2f} m³/h",
        f"泵扬程 {pump.head(q_pump):.1f} m，轴功率 {shaft:.0f} W",
        f"阀门开度 {opening * 100:.0f}%（试试拖动滑块看流量变化）",
        f"耗时 {ms:.0f} ms",
    ]
    return {"converged": hyd["converged"], "summary": summary,
            "columns": cols, "rows": rows, "nodes": nodes}


def _case_parallel(p):
    """P3 并联管路换热（水，等壁温加热 + 汇流混合）。"""
    t_in = float(p.get("t_in", 293.15))
    tw = float(p.get("tw", 343.15))
    d_b = float(p.get("d_b", 20.0)) / 1000.0
    net = Network()
    net.add_node("进口集箱", pressure=4.0e5)
    net.add_node("分流节点")
    net.add_node("汇流节点")
    net.add_node("出口集箱", pressure=3.2e5)
    net.add_component(Pipe("进口连接管", "进口集箱", "分流节点",
                           length=0.5, diameter=0.040))
    net.add_component(Pipe("加热管A", "分流节点", "汇流节点",
                           length=10.0, diameter=0.025, wall_temperature=tw))
    net.add_component(Pipe("旁通管B", "分流节点", "汇流节点",
                           length=6.0, diameter=d_b))
    net.add_component(Pipe("出口连接管", "汇流节点", "出口集箱",
                           length=0.5, diameter=0.040))
    solver = ThermalSolver(net, "Water", inlet_temperature=t_in,
                           reference_pressure=3.6e5, segments=20, max_outer=10)
    t0 = time.perf_counter()
    res = solver.solve()
    ms = (time.perf_counter() - t0) * 1e3

    cols = [("id", "元件"), ("type", "类型"), ("mdot", "质量流量", "kg/s"),
            ("v", "流速", "m/s"), ("dp", "压降", "kPa"),
            ("tin", "进口温度", "°C"), ("tout", "出口温度", "°C"),
            ("re", "Re"), ("h", "h", "W/(m²·K)"), ("q", "换热量", "kW")]
    rows = []
    qa = res.components["加热管A"]
    qb = res.components["旁通管B"]
    for cid, r in res.components.items():
        comp = net.components[cid]
        rows.append({"id": cid, "type": comp.__class__.__name__,
                     "mdot": _f(abs(r.get("mass_flow", 0.0)), 3),
                     "v": _f(r.get("velocity"), 2),
                     "dp": _f(r["pressure_drop"] / 1e3, 2),
                     "tin": _f(r.get("t_in", 273.15) - 273.15, 1),
                     "tout": _f(r.get("t_out", 273.15) - 273.15, 1),
                     "re": _f(r.get("re"), 0),
                     "h": _f(r.get("h"), 0),
                     "q": _f((r.get("q_watt") or 0.0) / 1e3, 2)})
    nodes = [{"id": nid, "p_kpa": _f(props.get("pressure", float("nan")) / 1e3, 1)
              if props.get("pressure") is not None else "—",
              "t_k": _f(res.node_temperatures.get(nid), 1)}
             for nid, props in net.nodes.items()]
    ratio = abs(qa["mass_flow"]) / max(1e-12, abs(qa["mass_flow"]) + abs(qb["mass_flow"]))
    summary = [
        f"外迭代{'收敛' if res.converged else '未收敛'}（{res.outer_iterations} 轮）",
        f"总流量 {(abs(qa['mass_flow']) + abs(qb['mass_flow'])):.3f} kg/s",
        f"A/B 分流比 {ratio * 100:.0f}% : {100 - ratio * 100:.0f}%",
        f"汇流混合温度 {res.node_temperatures['汇流节点'] - 273.15:.1f} °C",
        f"加热功率 {((qa.get('q_watt') or 0.0) / 1e3):.2f} kW",
        f"耗时 {ms:.0f} ms",
    ]
    return {"converged": res.converged, "summary": summary,
            "columns": cols, "rows": rows, "nodes": nodes}


_CASES = {"channel": _case_channel, "pump": _case_pump,
          "parallel": _case_parallel}


def solve_case(preset_id: str, params_json: str) -> str:
    """演示入口：按算例与参数求解，返回结果 JSON 字符串。"""
    params = json.loads(params_json) if params_json else {}
    try:
        return json.dumps(_CASES[preset_id](params), ensure_ascii=False)
    except Exception as exc:  # 演示页面友好报错
        return json.dumps({"error": f"{type(exc).__name__}: {exc}"},
                          ensure_ascii=False)
