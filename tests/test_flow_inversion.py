"""流量反演加速（解析/不动点）与基类 brentq 参考的等价性测试。"""

import pytest

from flowturbine.core.components import (
    Component,
    Elbow,
    Entrance,
    Exit,
    Orifice,
    Pipe,
    Pump,
    Reducer,
    RibbedChannel,
    Tee,
    Valve,
)
from flowturbine.core.fluid import Fluid

_AIR = Fluid("Air", 473.15)
_WATER = Fluid("Water", 293.15)


def _build_cases() -> list[tuple]:
    """(标签, 元件, 流体, 压差列表)：覆盖湍流/层流/负压差/边界工况。"""
    return [
        ("Pipe 湍流", Pipe("P", "a", "b", length=5.0, diameter=0.05,
                           roughness=4.6e-5), _WATER,
         [1.0, 1e3, 1e5, -2500.0]),
        ("Pipe 层流", Pipe("PL", "a", "b", length=2.0, diameter=0.002,
                           roughness=1.5e-6), _AIR, [0.1, 2.0, 50.0, -5.0]),
        ("Pipe 过渡区", Pipe("PT", "a", "b", length=3.0, diameter=0.01,
                             roughness=4.6e-5), _AIR, [5.0, 200.0, -40.0]),
        ("RibbedChannel", RibbedChannel("RC", "a", "b", length=0.8,
                                        hydraulic_diameter=0.01,
                                        flow_area=8e-5, eD=0.05, pe=10.0),
         _AIR, [10.0, 5e3, -800.0]),
        ("RibbedChannel 光滑", RibbedChannel("RS", "a", "b", length=0.5,
                                             hydraulic_diameter=0.008,
                                             flow_area=5e-5,
                                             correlation="smooth_db"),
         _AIR, [15.0, 2e3, -300.0]),
        ("Elbow", Elbow("E", "a", "b", diameter=0.05), _AIR,
         [50.0, 5e3, -800.0]),
        ("Tee", Tee("T", "a", "b", diameter=0.05), _WATER,
         [100.0, 1e4, -2e3]),
        ("Reducer", Reducer("RD", "a", "b", d_upstream=0.05, d_downstream=0.03),
         _WATER, [500.0, 2e4, -5e3]),
        ("Entrance", Entrance("EN", "a", "b", diameter=0.05, rounded=False),
         _AIR, [30.0, 3e3, -600.0]),
        ("Entrance 圆角", Entrance("ENR", "a", "b", diameter=0.05,
                                   rounded=True, rc=0.2), _AIR,
         [30.0, 3e3, -600.0]),
        ("Exit", Exit("EX", "a", "b", diameter=0.05), _AIR,
         [50.0, 5e3, -900.0]),
        ("Orifice", Orifice("O", "a", "b", diameter=5e-4, Cd=0.7, count=30),
         _AIR, [1e2, 1e4, -3e3]),
        ("Valve 全开", Valve("V", "a", "b", kv=10.0, opening=1.0), _WATER,
         [1e3, 1e5, -2e4]),
        ("Valve 部分开度", Valve("V30", "a", "b", kv=10.0, opening=0.3),
         _WATER, [1e3, 1e5, -2e4]),
    ]


_CASES = _build_cases()


@pytest.mark.parametrize("label,comp,fluid,dps", _CASES,
                         ids=[c[0] for c in _CASES])
def test_flow_at_matches_brentq_reference(label, comp, fluid, dps):
    """加速版 flow_at 与基类 brentq 参考一致（相对偏差 < 1e-9）。"""
    for dp in dps:
        fast = comp.flow_at(dp, fluid)
        ref = Component.flow_at(comp, dp, fluid)  # 基类通用反演（brentq）
        assert fast == pytest.approx(ref, rel=1e-9), (label, dp, fast, ref)


def test_fixed_point_converges_quickly():
    """不动点迭代实际摩擦调用次数应远少于 brentq 路径（性能目标）。"""
    pipe = Pipe("P", "a", "b", length=5.0, diameter=0.05, roughness=4.6e-5)
    calls = {"n": 0}
    orig = pipe.friction

    def counting_friction(q, fl):
        calls["n"] += 1
        return orig(q, fl)

    pipe.friction = counting_friction
    pipe.flow_at(1e5, _WATER)
    assert calls["n"] <= 12  # brentq 路径约需 50+ 次压降求值


def test_pump_flow_at_roundtrip():
    """泵的解析逆与特性曲线往返一致（基类 brentq 对负压降泵不适用）。"""
    pu = Pump("PU", "a", "b", shutoff_head=30.0, rated_flow=0.01,
              rated_head=20.0)
    for dp in (-1e4, -2e4, -2.5e4):
        q = pu.flow_at(dp, _WATER)
        assert pu.pressure_drop(q, _WATER) == pytest.approx(dp, rel=1e-12)
    # 压不动（dp=0 与正压差）工况：流量取走水极限
    assert pu.flow_at(0.0, _WATER) == pytest.approx(pu.runout_flow())
    assert pu.flow_at(5e3, _WATER) == pytest.approx(pu.runout_flow())
