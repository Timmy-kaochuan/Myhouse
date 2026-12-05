"""关联式库测试：手算锚点 + combaero 对拍（装则跑）。"""

import math
import pytest

from flowturbine.core.thermal.correlations import (
    CorrelationLibrary,
    RibCorrelationSet,
    RibTerm,
    evaluate_rib,
    han_1988_orthogonal,
    han_park_1988_angled,
    han_zhang_lee_1991,
    rallabandi_2009_high_re,
    rib_channel_friction,
    rib_channel_nusselt,
    ribbed_wall_fraction,
    validate_set,
)

# 独立重算锚点（Han 1988 @ Re=20000, eD=0.0625, pe=10, WH=1, alpha=90，
# 含 e+ 光滑地板项 sqrt(e+^2+1)）
H1988_F = 0.0574820          # 四壁 Fanning：2/(3.2-2.5*ln(0.125)-2.5)^2
H1988_EPLUS = 211.9146       # 0.0625*20000*sqrt(f/2)
H1988_G = 16.5778            # 3.7*(sqrt(e+^2+1))^0.28
H1988_ST = 0.00879475        # f/(2(1+(G-R)sqrt(f/2)))
H1988_NU = 123.1266          # St*Re*Pr @ Pr=0.7


def test_han1988_machinery():
    s = han_1988_orthogonal()
    r = evaluate_rib(s, 0.0625, 10.0, 1.0, 90.0, 20000.0)
    assert r.R == pytest.approx(3.2, rel=1e-12)
    assert r.f == pytest.approx(H1988_F, rel=1e-4)
    assert r.e_plus == pytest.approx(H1988_EPLUS, rel=1e-4)
    assert r.G == pytest.approx(H1988_G, rel=1e-4)
    assert r.St == pytest.approx(H1988_ST, rel=1e-4)
    assert not r.extrapolated
    # f 与 Re 无关（R 无 e+ 项）
    f2 = evaluate_rib(s, 0.0625, 10.0, 1.0, 90.0, 60000.0).f
    assert f2 == pytest.approx(r.f, rel=1e-12)


def test_han1988_ribbed_nusselt():
    s = han_1988_orthogonal()
    _, nu_rib = rib_channel_nusselt(s, 0.0625, 10.0, 1.0, 90.0,
                                    20000.0, 0.7, n_ribbed_walls=4)
    assert nu_rib == pytest.approx(H1988_NU, rel=1e-4)
    # 增强比 ~2.2，物理量级合理
    nu0 = 0.023 * 20000 ** 0.8 * 0.7 ** 0.4
    assert nu_rib / nu0 == pytest.approx(2.2375, rel=1e-3)


def test_rallabandi_eplus_corners():
    """valid_eplus 角点 542/25340 由 combaero 从有效域四角导出，作精确锚点。"""
    s = rallabandi_2009_high_re()
    lo = evaluate_rib(s, 0.1, 10.0, 1.0, 45.0, 3e4).e_plus
    hi = evaluate_rib(s, 0.18, 5.0, 1.0, 45.0, 4e5).e_plus
    assert lo == pytest.approx(542.0, rel=1e-2)
    assert hi == pytest.approx(25321.0, rel=1e-2)


def test_han_park_square_vs_rect_switch():
    s = han_park_1988_angled()
    # 方形（W/H=1）：G 带 (alpha/90)^0.35 与 (pe/10)^0.1 项
    g_sq = evaluate_rib(s, 0.0625, 10.0, 1.0, 60.0, 20000.0).G
    assert g_sq == pytest.approx(13.510, rel=1e-3)
    # 矩形（W/H=2，W/H 项 (W/H)^0.1 始终在，alpha/pe 指数取 0）
    g_rect = evaluate_rib(s, 0.0625, 10.0, 2.0, 60.0, 20000.0).G
    assert g_rect == pytest.approx(16.840, rel=1e-3)
    # W/H 超 2 按源文献规定截断到 2
    g_cap = evaluate_rib(s, 0.0625, 10.0, 3.5, 60.0, 20000.0).R
    assert g_cap == pytest.approx(2.201111 * 2.0 ** 0.35, rel=1e-6)


def test_hzl_1991_transverse_90():
    s = han_zhang_lee_1991("transverse", 90.0)
    r = evaluate_rib(s, 0.0625, 10.0, 1.0, 90.0, 20000.0)
    assert r.R == pytest.approx(3.18, rel=1e-12)
    assert r.f == pytest.approx(0.0578755, rel=1e-4)
    assert r.G == pytest.approx(17.809, rel=1e-3)


def test_hzl_invalid_combination():
    with pytest.raises(ValueError, match="无此"):
        han_zhang_lee_1991("vee", 90.0)


def test_channel_friction_and_nu_weighting():
    """φ=0.5（方形通道双对壁）加权光滑壁份额，手算对照。"""
    s = han_1988_orthogonal()
    f_darcy = rib_channel_friction(s, 0.0625, 10.0, 1.0, 90.0, 20000.0, 2)
    fs = 0.046 * 20000 ** -0.2
    assert f_darcy == pytest.approx(4.0 * (0.5 * H1988_F + 0.5 * fs), rel=1e-6)
    nu_mix, _ = rib_channel_nusselt(s, 0.0625, 10.0, 1.0, 90.0, 20000.0, 0.7, 2)
    st_s = 0.023 * 20000 ** -0.2 * 0.7 ** -0.6
    assert nu_mix == pytest.approx(
        (0.5 * H1988_ST + 0.5 * st_s) * 20000 * 0.7, rel=1e-5)


def test_ribbed_wall_fraction():
    assert ribbed_wall_fraction(1.0, 2) == pytest.approx(0.5)
    assert ribbed_wall_fraction(3.0, 2) == pytest.approx(0.75)
    assert ribbed_wall_fraction(1.0, 4) == pytest.approx(1.0)
    assert ribbed_wall_fraction(1.0, 1) == pytest.approx(0.25)
    with pytest.raises(ValueError):
        ribbed_wall_fraction(1.0, 3)


def test_json_roundtrip():
    lib = CorrelationLibrary()
    for name in lib.names():
        s = lib.get(name)
        data = CorrelationLibrary.set_to_json(s)
        s2 = CorrelationLibrary.set_from_json(data)
        r1 = evaluate_rib(s, 0.0625, 10.0, 1.0, 60.0, 20000.0)
        r2 = evaluate_rib(s2, 0.0625, 10.0, 1.0, 60.0, 20000.0)
        assert (r1.f, r1.G, r1.St) == (r2.f, r2.G, r2.St)


def test_library_register_and_load(tmp_path):
    lib = CorrelationLibrary()
    custom = RibCorrelationSet(
        name="my_rig", source="本试验台拟合（示例）",
        C_R=3.0, R_pe=RibTerm(0.35, 10.0),
        C_G=3.5, G_eplus_exponent=0.29,
        valid={"Re": (1e4, 6e4)},
    )
    lib.register(custom)
    assert "my_rig" in lib.names()
    with pytest.raises(ValueError, match="已存在"):
        lib.register(custom)
    lib.register(custom, overwrite=True)

    path = tmp_path / "custom.json"
    lib.save_json(["my_rig"], str(path))
    lib2 = CorrelationLibrary()
    loaded = lib2.load_json(str(path))
    assert loaded == ["my_rig"]
    assert lib2.get("my_rig").C_G == 3.5


def test_validate_rejects_bad_sets():
    with pytest.raises(ValueError, match="C_R"):
        validate_set(RibCorrelationSet(name="bad", source="x", C_R=-1.0, C_G=2.0))
    with pytest.raises(ValueError, match="reference"):
        validate_set(RibCorrelationSet(
            name="bad", source="x", C_R=3.0, C_G=2.0,
            R_pe=RibTerm(0.35, 0.0)))
    with pytest.raises(ValueError, match="source"):
        validate_set(RibCorrelationSet(name="bad", source="", C_R=3.0, C_G=2.0))


# ---------------------------------------------------------------- combaero 对拍

try:
    import combaero.cooling as _combaero_cooling
except ImportError:
    _combaero_cooling = None

combaero_skip = pytest.mark.skipif(_combaero_cooling is None,
                                   reason="对拍基准需安装 combaero")


@combaero_skip
@pytest.mark.parametrize("re", [1e4, 2e4, 4e4, 6e4])
def test_benchmark_han1988_vs_combaero(re):
    """同公式同系数：自研 evaluate_rib 应与 combaero evaluate_rib 严格一致。"""
    geom = _combaero_cooling.RibGeometry()
    geom.e_D = 0.0625
    geom.p_e = 10.0
    geom.W_H = 1.0
    geom.alpha_deg = 90.0
    ref = _combaero_cooling.evaluate_rib(
        _combaero_cooling.han_1988_orthogonal(), geom, re)
    ours = evaluate_rib(han_1988_orthogonal(), 0.0625, 10.0, 1.0, 90.0, re)
    assert ours.f == pytest.approx(ref.f, rel=1e-10)
    assert ours.G == pytest.approx(ref.G, rel=1e-10)
    assert ours.St == pytest.approx(ref.St, rel=1e-10)
    assert ours.e_plus == pytest.approx(ref.e_plus, rel=1e-10)


@combaero_skip
@pytest.mark.parametrize("re", [3e4, 1e5, 4e5])
def test_benchmark_rallabandi_vs_combaero(re):
    geom = _combaero_cooling.RibGeometry()
    geom.e_D = 0.15
    geom.p_e = 8.0
    geom.W_H = 1.0
    geom.alpha_deg = 45.0
    ref = _combaero_cooling.evaluate_rib(
        _combaero_cooling.rallabandi_2009_high_re(), geom, re)
    ours = evaluate_rib(rallabandi_2009_high_re(), 0.15, 8.0, 1.0, 45.0, re)
    assert ours.f == pytest.approx(ref.f, rel=1e-10)
    assert ours.G == pytest.approx(ref.G, rel=1e-10)
    assert ours.St == pytest.approx(ref.St, rel=1e-10)
