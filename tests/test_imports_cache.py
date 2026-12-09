"""导入顺序与物性缓存回归测试。"""

import subprocess
import sys


def test_no_circular_import_steady_first():
    """steady 最先导入（app.py/main_window 的顺序）不得触发循环导入。

    曾因 steady -> components -> ribbed_channel -> thermal -> steady
    部分初始化而崩溃；修复后 steady 以鸭子类型识别孔板，不再依赖
    components 包。
    """
    code = (
        "import flowturbine.core.solver.steady as s;"
        "import flowturbine.core.thermal.solver;"
        "import flowturbine.gui.main_window;"
        "import flowturbine.app;"
        "print('OK')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=120, check=False)
    assert out.returncode == 0, out.stderr[-800:]
    assert "OK" in out.stdout


def test_thermal_first_import_also_fine():
    """反向顺序（thermal 先于 steady）同样无循环导入。"""
    code = (
        "from flowturbine.core.thermal.solver import ThermalSolver;"
        "from flowturbine.core.solver.steady import SteadySolver;"
        "print('OK')"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, timeout=120, check=False)
    assert out.returncode == 0, out.stderr[-800:]


def test_fluid_global_cache_hits(monkeypatch):
    """同 (流体, T, P) 的新实例复用全局缓存：PropsSI 只调一次。"""
    from flowturbine.core import fluid as fluid_mod

    calls = []
    real = fluid_mod.PropsSI

    def counting(key, *args):
        calls.append(key)
        return real(key, *args)

    monkeypatch.setattr(fluid_mod, "PropsSI", counting)
    fluid_mod.Fluid._GLOBAL_CACHE.clear()
    for _ in range(200):  # 200 个新实例（热求解器每轮迭代如此创建）
        f = fluid_mod.Fluid("Water", 350.0)
        _ = f.density, f.viscosity, f.cp, f.conductivity
    # 同一 (T, P) 下每个物性码只允许一次真实 CoolProp 调用
    assert len(calls) == 4, f"CoolProp 被调用了 {len(calls)} 次"


def test_fluid_cache_invalidates_on_state_change():
    from flowturbine.core.fluid import Fluid

    Fluid._GLOBAL_CACHE.clear()
    f = Fluid("Air", 300.0)
    rho1 = f.density
    f.temperature = 900.0  # 状态变更必须失效重取
    rho2 = f.density
    assert rho1 != rho2
    assert f.density == rho2  # 同状态再取一致
