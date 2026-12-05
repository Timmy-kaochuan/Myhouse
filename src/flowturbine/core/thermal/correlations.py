"""肋化通道关联式库：R/G 壁面律粗糙度函数（Han 形式）。

公式结构与系数数值对齐开源库 combaero（MIT 协议）的 rib_correlation
模块，作为对拍基准；本实现为独立 Python 版本，全部系数数据驱动：

    R = C_R · (e/D)^a · (p/e)^b · (W/H)^c · (α/90)^d        （无 e+ 项，
                                                             f 与 Re 无关）
    f_ribbed(4壁 Fanning) = 2 / (R − 2.5·ln(g) − 2.5)^2
        g = (2·e/D) · (2·(W/H)/(W/H+1))
    e+ = (e/D) · Re · sqrt(f/2)
    G = C_G · (e/D)^a · (p/e)^b · (W/H)^c · (α/90)^d · (e+)^n
    St_ribbed = f / (2·(1 + (G − R)·sqrt(f/2)))
    Nu_ribbed = St_ribbed · Re · Pr

通道级摩擦/换热按肋化壁面积占比 φ 加权光滑壁份额（光滑管
f_s = 0.046·Re^-0.2 Fanning、Nu_s = Dittus-Boelter），与 combaero 的
rib_channel_friction 处理一致。

预设系数组（数值逐一取自 combaero，源文献如下）：
- han_1988_orthogonal   Han (1988)，90° 横肋，双对壁矩形通道
- han_park_1988_angled  Han & Park (1988) Eq.4.17/4.18，斜肋宽通道
- rallabandi_2009_high_re  Rallabandi et al. (2009) Eq.17/18，45° 肋高 Re
- han_zhang_lee_1991(shape, alpha)  Han, Zhang & Lee (1991) Table 2，
  90°/60°/45° 平行、交叉、V、Λ 肋

系数组可通过 CorrelationLibrary.load_json 注册/覆盖，后期修系数只改
JSON，不动代码。
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field

# ---------------------------------------------------------------- 数值保护
# 对齐 combaero evaluate_rib：光滑地板避免求解路径上的奇异与不可导。
EPLUS_FLOOR = 1.0        # e+ 光滑地板
BRACKET_FLOOR = 1e-3     # 壁面律括号 (2/f)^(1/2) 下限
ST_DENOM_FLOOR = 1e-3    # Stanton 分母下限（防负 Stanton）
SMOOTH_RE_FLOOR = 1.0    # 光滑壁 f_s 的 |Re| 光滑地板

HAN_SMOOTH_FANNING_COEF = 0.046    # 光滑管 Fanning f_s = 0.046·Re^-0.2
HAN_SMOOTH_FANNING_RE_EXP = -0.2
DARCY_PER_FANNING = 4.0


@dataclass
class RibTerm:
    """单项幂律：value = (x / reference)^exponent。"""

    exponent: float = 0.0
    reference: float = 1.0

    def value(self, x: float) -> float:
        if self.exponent == 0.0:
            return 1.0
        y = x / self.reference
        if not (y > 0.0) or not math.isfinite(y):
            return 1.0
        return y ** self.exponent

    def to_json(self) -> dict:
        return {"exponent": self.exponent, "reference": self.reference}

    @staticmethod
    def from_json(data: dict | None) -> RibTerm:
        data = data or {}
        t = RibTerm(float(data.get("exponent", 0.0)),
                    float(data.get("reference", 1.0)))
        if not (t.reference > 0.0) or not math.isfinite(t.reference):
            raise ValueError(
                f"RibTerm.reference 必须为有限正数，got {t.reference}")
        if not math.isfinite(t.exponent):
            raise ValueError("RibTerm.exponent 必须有限")
        return t


@dataclass
class RibResult:
    """evaluate_rib 输出（对齐 combaero RibResult，Fanning 口径）。"""

    R: float            # 摩擦粗糙度函数
    f: float            # 四壁全肋化 Fanning 摩擦因子（与 Re 无关）
    e_plus: float       # 粗糙度雷诺数（带流向符号）
    G: float            # 换热粗糙度函数
    St: float           # 肋化壁 Stanton 数
    extrapolated: bool  # 超出提示性有效范围


@dataclass
class RibCorrelationSet:
    """一组肋关联式系数（数据驱动，可 JSON 序列化）。"""

    name: str
    source: str
    # ---- R（摩擦粗糙度函数）----
    C_R: float = 0.0
    R_eD: RibTerm = field(default_factory=RibTerm)
    R_pe: RibTerm = field(default_factory=RibTerm)
    R_WH: RibTerm = field(default_factory=RibTerm)
    # Han & Park Eq.4.17 二次角形式：R/[(pe/10)^R_pe (WH)^m] = c0+c1·u+c2·u²
    # （u = α/90）。非 None 时完全取代 C_R/R_eD/R_pe/R_WH 幂律。
    R_quad: tuple[float, float, float] | None = None
    R_quad_WH_exp_at_90: float = 0.0
    R_quad_WH_exp_off_90: float = 0.35
    R_quad_WH_cap: float = 0.0          # >0 时 W/H 上限（源文献规定）
    # ---- G（换热粗糙度函数）----
    C_G: float = 0.0
    G_eD: RibTerm = field(default_factory=RibTerm)
    G_pe: RibTerm = field(default_factory=RibTerm)
    G_WH: RibTerm = field(default_factory=RibTerm)
    G_alpha: RibTerm = field(default_factory=RibTerm)
    G_eplus_exponent: float = 0.0
    # Han & Park Eq.4.18 方形/矩形切换：W/H==1 时 α、pe 指数取 square 值，
    # 否则取 rect 值。None 表示不启用（用通用幂律项）。
    G_square_alpha_exp: float | None = None
    G_square_pe_exp: float | None = None
    # ---- 提示性有效范围 {量: (lo, hi) 或 Pr: 标量}，hi=None 表示无上限 ----
    valid: dict = field(default_factory=dict)

    # ------------------------------------------------------------------ R
    def roughness_R(self, e_d: float, p_e: float,
                    w_h: float, alpha_deg: float) -> float:
        if self.R_quad is not None:
            u = alpha_deg / 90.0
            poly = self.R_quad[0] + self.R_quad[1] * u + self.R_quad[2] * u * u
            w_h_c = w_h
            if self.R_quad_WH_cap > 0.0 and w_h_c > self.R_quad_WH_cap:
                w_h_c = self.R_quad_WH_cap
            m = (self.R_quad_WH_exp_at_90
                 if abs(alpha_deg - 90.0) < 1e-9 else self.R_quad_WH_exp_off_90)
            wh_term = w_h_c ** m if (w_h_c > 0.0 and m != 0.0) else 1.0
            return poly * self.R_pe.value(p_e) * wh_term
        return (self.C_R * self.R_eD.value(e_d) * self.R_pe.value(p_e)
                * self.R_WH.value(w_h))

    # ------------------------------------------------------------------ G
    def roughness_G(self, e_d: float, p_e: float, w_h: float,
                    alpha_deg: float, e_plus_safe: float) -> float:
        ep_term = e_plus_safe ** self.G_eplus_exponent
        if self.G_square_alpha_exp is not None:
            # 方形/矩形切换（W/H==1 判据带浮点容差）
            square = abs(w_h - 1.0) < 1e-9
            m = self.G_square_alpha_exp if square else 0.0
            n = self.G_square_pe_exp if square else 0.0
            alpha_term = (alpha_deg / 90.0) ** m if m != 0.0 else 1.0
            pe_term = (p_e / 10.0) ** n if (n != 0.0 and p_e / 10.0 > 0.0) else 1.0
            return self.C_G * self.G_WH.value(w_h) * alpha_term * pe_term * ep_term
        return (self.C_G * self.G_eD.value(e_d) * self.G_pe.value(p_e)
                * self.G_WH.value(w_h) * self.G_alpha.value(alpha_deg / 90.0)
                * ep_term)


def _soft_floor(x: float, floor_value: float) -> float:
    """光滑单侧地板：x 远大于 floor 时等于 x，其下趋近 floor，处处可导。"""
    return 0.5 * (x + math.sqrt(x * x + floor_value * floor_value))


def _is_extrapolated(valid: dict, re: float, e_d: float, p_e: float,
                     w_h: float, alpha_deg: float, e_plus: float) -> bool:
    def outside(key: str, v: float) -> bool:
        rng = valid.get(key)
        if rng is None:
            return False
        lo, hi = rng
        if lo and v < lo:
            return True
        return bool(hi and v > hi)

    return (outside("Re", abs(re)) or outside("eD", e_d)
            or outside("pe", p_e) or outside("WH", w_h)
            or outside("alpha", alpha_deg) or outside("eplus", abs(e_plus)))


def evaluate_rib(s: RibCorrelationSet, e_d: float, p_e: float, w_h: float,
                 alpha_deg: float, re: float) -> RibResult:
    """计算四壁全肋化的 R、f（Fanning）、e+、G、St。

    与 combaero evaluate_rib 同构：f 由壁面律反解，与 Re 无关；
    St = f/(2(1+(G−R)√(f/2)))；Nu_ribbed = St·Re·Pr 由调用方合成。
    """
    R = s.roughness_R(e_d, p_e, w_h, alpha_deg)
    geom_group = (2.0 * e_d) * (2.0 * w_h / (w_h + 1.0))
    bracket = 0.0
    if geom_group > 0.0 and math.isfinite(geom_group):
        bracket = R - 2.5 * math.log(geom_group) - 2.5
    bracket = _soft_floor(bracket, BRACKET_FLOOR)
    f = 2.0 / (bracket * bracket)

    e_plus = e_d * re * math.sqrt(f / 2.0)
    ep_safe = math.sqrt(e_plus * e_plus + EPLUS_FLOOR * EPLUS_FLOOR)
    G = s.roughness_G(e_d, p_e, w_h, alpha_deg, ep_safe)

    root_f2 = math.sqrt(f / 2.0)
    denom = _soft_floor(1.0 + (G - R) * root_f2, ST_DENOM_FLOOR)
    st = f / (2.0 * denom)

    return RibResult(R=R, f=f, e_plus=e_plus, G=G, St=st,
                     extrapolated=_is_extrapolated(
                         s.valid, re, e_d, p_e, w_h, alpha_deg, e_plus))


def ribbed_wall_fraction(w_h: float, n_ribbed_walls: int) -> float:
    """肋化壁湿周占（总湿周 2(W+H)）比。肋布置在宽度为 W 的壁上。"""
    if not (w_h > 0.0) or not math.isfinite(w_h):
        raise ValueError("W/H 必须为有限正数")
    share = w_h / (w_h + 1.0)   # W / (W + H)
    if n_ribbed_walls == 1:
        return 0.5 * share
    if n_ribbed_walls == 2:
        return share
    if n_ribbed_walls == 4:
        return 1.0
    raise ValueError("n_ribbed_walls 只能为 1、2 或 4")


def smooth_fanning(re: float) -> float:
    """光滑管 Fanning 摩擦（Han 体系基准）：f_s = 0.046·Re^-0.2。"""
    re_safe = math.sqrt(re * re + SMOOTH_RE_FLOOR * SMOOTH_RE_FLOOR)
    return HAN_SMOOTH_FANNING_COEF * re_safe ** HAN_SMOOTH_FANNING_RE_EXP


def smooth_stanton(re: float, pr: float) -> float:
    """光滑管 Stanton（Dittus-Boelter 加热）：St_s = 0.023·Re^-0.2·Pr^-0.6。"""
    re_safe = math.sqrt(re * re + SMOOTH_RE_FLOOR * SMOOTH_RE_FLOOR)
    return 0.023 * re_safe ** HAN_SMOOTH_FANNING_RE_EXP * pr ** -0.6


def smooth_db_nusselt(re: float, pr: float) -> float:
    """光滑通道 Dittus-Boelter（加热流体）：Nu0 = 0.023·Re^0.8·Pr^0.4。"""
    return smooth_stanton(re, pr) * re * pr


def rib_channel_friction(s: RibCorrelationSet, e_d: float, p_e: float,
                         w_h: float, alpha_deg: float, re: float,
                         n_ribbed_walls: int = 2) -> float:
    """通道 Darcy 摩擦因子：肋化壁份额 φ 加权光滑壁 f_s（Fanning）×4。"""
    phi = ribbed_wall_fraction(w_h, n_ribbed_walls)
    f_rib = evaluate_rib(s, e_d, p_e, w_h, alpha_deg, re).f
    return DARCY_PER_FANNING * (phi * f_rib
                                + (1.0 - phi) * smooth_fanning(re))


def rib_channel_nusselt(s: RibCorrelationSet, e_d: float, p_e: float,
                        w_h: float, alpha_deg: float, re: float, pr: float,
                        n_ribbed_walls: int = 2) -> tuple[float, float]:
    """通道平均 Nu：St 按 φ 加权（肋化壁 G 律 + 光滑壁 Dittus-Boelter）。

    返回 (Nu_channel, Nu_ribbed_wall)。
    """
    phi = ribbed_wall_fraction(w_h, n_ribbed_walls)
    st_rib = evaluate_rib(s, e_d, p_e, w_h, alpha_deg, re).St
    st_mix = phi * st_rib + (1.0 - phi) * smooth_stanton(re, pr)
    return st_mix * re * pr, st_rib * re * pr


# ------------------------------------------------------------------ 预设


def han_1988_orthogonal() -> RibCorrelationSet:
    """Han (1988)，90° 横肋、双对壁矩形通道（Eq. 4.15/4.16）。"""
    return RibCorrelationSet(
        name="han_1988_orthogonal",
        source="Han, J.C. (1988). ASME J. Heat Transfer 110, 321; via Han, "
               "Dutta & Ekkad (2012) 2nd ed. Eq. 4.15/4.16",
        C_R=3.2,
        R_pe=RibTerm(0.35, 10.0),
        C_G=3.7,
        G_eplus_exponent=0.28,
        valid={"Re": (1e4, 6e4), "eD": (0.047, 0.078), "pe": (10.0, 20.0),
               "WH": (1.0, 4.0), "alpha": (90.0, 90.0),
               "eplus": (50.0, None), "Pr": 0.7},
    )


def han_park_1988_angled() -> RibCorrelationSet:
    """Han & Park (1988)，斜肋宽通道（Eq. 4.17/4.18，α=30~90°，W/H=1~4）。"""
    return RibCorrelationSet(
        name="han_park_1988_angled",
        source="Han, J.C. & Park, J.S. (1988). IJHMT 31(1), 183; via Han, "
               "Dutta & Ekkad (2012) 2nd ed. Eq. 4.17/4.18",
        R_quad=(12.31, -27.07, 17.86),
        R_pe=RibTerm(0.35, 10.0),
        R_quad_WH_exp_at_90=0.0,
        R_quad_WH_exp_off_90=0.35,
        R_quad_WH_cap=2.0,
        C_G=2.24,
        G_WH=RibTerm(0.1, 1.0),
        G_eplus_exponent=0.35,
        G_square_alpha_exp=0.35,
        G_square_pe_exp=0.1,
        valid={"Re": (1e4, 6e4), "eD": (0.047, 0.078), "pe": (10.0, 20.0),
               "WH": (1.0, 4.0), "alpha": (30.0, 90.0),
               "eplus": (50.0, None), "Pr": 0.7},
    )


def rallabandi_2009_high_re() -> RibCorrelationSet:
    """Rallabandi, Yang & Han (2009)，45° 方肋方形通道、高 Re（Eq. 17/18）。"""
    return RibCorrelationSet(
        name="rallabandi_2009_high_re",
        source="Rallabandi, A.P., Yang, H. & Han, J.-C. (2009). ASME J. Heat "
               "Transfer 131(7), 071703, Eq. (17)/(18)",
        C_R=1.13,
        R_eD=RibTerm(-0.17, 1.0),
        R_pe=RibTerm(0.38, 1.0),
        C_G=1.24,
        G_eD=RibTerm(0.014, 1.0),
        G_pe=RibTerm(-0.02, 1.0),
        G_eplus_exponent=0.42,
        valid={"Re": (3e4, 4e5), "eD": (0.1, 0.18), "pe": (5.0, 10.0),
               "WH": (1.0, 1.0), "alpha": (45.0, 45.0),
               "eplus": (542.0, 25340.0), "Pr": 0.7},
    )


# Han, Zhang & Lee (1991) Table 2：R = R_a（与 e+ 无关），G = G_a·(e+)^G_b。
# (肋形, 角度) -> (R_a, G_a, G_b)
HZL_TABLE2 = {
    ("transverse", 90.0): (3.18, 3.97, 0.28),
    ("parallel", 60.0): (2.05, 1.52, 0.41),
    ("crossed", 60.0): (3.18, 3.24, 0.32),
    ("vee", 60.0): (1.72, 1.35, 0.42),
    ("lambda", 60.0): (1.42, 1.59, 0.43),
    ("parallel", 45.0): (3.05, 2.07, 0.36),
    ("crossed", 45.0): (4.40, 2.11, 0.37),
    ("vee", 45.0): (2.04, 1.36, 0.43),
    ("lambda", 45.0): (1.70, 1.83, 0.41),
}


def han_zhang_lee_1991(shape: str, alpha_deg: float) -> RibCorrelationSet:
    """Han, Zhang & Lee (1991) Table 2：90° 横肋与 45°/60° 平行、交叉、V、Λ 肋。"""
    key = (shape.lower(), float(alpha_deg))
    if key not in HZL_TABLE2:
        tested = ", ".join(f"{s}@{a:g}°" for (s, a) in HZL_TABLE2)
        raise ValueError(
            f"han_zhang_lee_1991: 无此 (肋形, 角度) 组合 {key}，已测配置：{tested}")
    r_a, g_a, g_b = HZL_TABLE2[key]
    tag = f"{shape}_{alpha_deg:g}"
    return RibCorrelationSet(
        name=f"han_zhang_lee_1991_{tag}",
        source="Han, J.C., Zhang, Y.M. & Lee, C.P. (1991). ASME J. Heat "
               "Transfer 113, 590, Table 2",
        C_R=r_a,
        C_G=g_a,
        G_eplus_exponent=g_b,
        valid={"Re": (1.5e4, 9e4), "eD": (0.0625, 0.0625),
               "pe": (10.0, 10.0), "WH": (1.0, 1.0),
               "alpha": (alpha_deg, alpha_deg),
               "eplus": (50.0, None), "Pr": 0.7},
    )


def default_presets() -> dict[str, RibCorrelationSet]:
    """内置预设系数组。"""
    sets = [han_1988_orthogonal(), han_park_1988_angled(),
            rallabandi_2009_high_re()]
    sets.append(han_zhang_lee_1991("transverse", 90.0))
    for shape in ("parallel", "crossed", "vee", "lambda"):
        for alpha in (45.0, 60.0):
            sets.append(han_zhang_lee_1991(shape, alpha))
    return {s.name: s for s in sets}


def validate_set(s: RibCorrelationSet) -> None:
    """校验系数组可求值（对齐 combaero validate_rib_set 的硬错误）。"""
    if not s.name:
        raise ValueError("关联式系数组必须有 name")
    if not s.source:
        raise ValueError(f"系数组 '{s.name}' 缺少 source：来源不明的系数"
                         f"不允许入库")
    if s.R_quad is None and not (s.C_R > 0.0 and math.isfinite(s.C_R)):
        raise ValueError(f"系数组 '{s.name}': C_R 必须为有限正数")
    if not (s.C_G > 0.0 and math.isfinite(s.C_G)):
        raise ValueError(f"系数组 '{s.name}': C_G 必须为有限正数")
    if not math.isfinite(s.G_eplus_exponent):
        raise ValueError(f"系数组 '{s.name}': G_eplus_exponent 必须有限")
    for t, field_name in ((s.R_eD, "R_eD"), (s.R_pe, "R_pe"),
                          (s.R_WH, "R_WH"), (s.G_eD, "G_eD"),
                          (s.G_pe, "G_pe"), (s.G_WH, "G_WH"),
                          (s.G_alpha, "G_alpha")):
        if not (t.reference > 0.0) or not math.isfinite(t.reference):
            raise ValueError(f"系数组 '{s.name}': {field_name}.reference "
                             f"必须为有限正数")


# ------------------------------------------------------------------ 系数库


class CorrelationLibrary:
    """关联式系数组注册表：内置预设 + JSON 注册/覆盖。"""

    def __init__(self) -> None:
        self._sets: dict[str, RibCorrelationSet] = default_presets()

    def register(self, s: RibCorrelationSet, overwrite: bool = False) -> None:
        validate_set(s)
        if s.name in self._sets and not overwrite:
            raise ValueError(f"系数组 '{s.name}' 已存在，overwrite=True 可覆盖")
        self._sets[s.name] = s

    def get(self, name: str) -> RibCorrelationSet:
        if name not in self._sets:
            raise KeyError(f"未知关联式系数组: {name}，已注册："
                           f"{sorted(self._sets)}")
        return self._sets[name]

    def names(self) -> list[str]:
        return sorted(self._sets)

    @staticmethod
    def set_to_json(s: RibCorrelationSet) -> dict:
        data = {"name": s.name, "source": s.source,
                "C_R": s.C_R,
                "R_eD": s.R_eD.to_json(), "R_pe": s.R_pe.to_json(),
                "R_WH": s.R_WH.to_json(),
                "R_quad": list(s.R_quad) if s.R_quad else None,
                "R_quad_WH_exp_at_90": s.R_quad_WH_exp_at_90,
                "R_quad_WH_exp_off_90": s.R_quad_WH_exp_off_90,
                "R_quad_WH_cap": s.R_quad_WH_cap,
                "C_G": s.C_G,
                "G_eD": s.G_eD.to_json(), "G_pe": s.G_pe.to_json(),
                "G_WH": s.G_WH.to_json(), "G_alpha": s.G_alpha.to_json(),
                "G_eplus_exponent": s.G_eplus_exponent,
                "G_square_alpha_exp": s.G_square_alpha_exp,
                "G_square_pe_exp": s.G_square_pe_exp,
                "valid": {k: list(v) if isinstance(v, tuple) else v
                          for k, v in s.valid.items()}}
        return data

    @staticmethod
    def set_from_json(data: dict) -> RibCorrelationSet:
        quad = data.get("R_quad")
        valid = {}
        for k, v in (data.get("valid") or {}).items():
            valid[k] = tuple(v) if isinstance(v, list) else v
        return RibCorrelationSet(
            name=str(data["name"]), source=str(data.get("source", "")),
            C_R=float(data.get("C_R", 0.0)),
            R_eD=RibTerm.from_json(data.get("R_eD")),
            R_pe=RibTerm.from_json(data.get("R_pe")),
            R_WH=RibTerm.from_json(data.get("R_WH")),
            R_quad=tuple(float(x) for x in quad) if quad else None,
            R_quad_WH_exp_at_90=float(data.get("R_quad_WH_exp_at_90", 0.0)),
            R_quad_WH_exp_off_90=float(data.get("R_quad_WH_exp_off_90", 0.35)),
            R_quad_WH_cap=float(data.get("R_quad_WH_cap", 0.0)),
            C_G=float(data.get("C_G", 0.0)),
            G_eD=RibTerm.from_json(data.get("G_eD")),
            G_pe=RibTerm.from_json(data.get("G_pe")),
            G_WH=RibTerm.from_json(data.get("G_WH")),
            G_alpha=RibTerm.from_json(data.get("G_alpha")),
            G_eplus_exponent=float(data.get("G_eplus_exponent", 0.0)),
            G_square_alpha_exp=(float(data["G_square_alpha_exp"])
                                if data.get("G_square_alpha_exp") is not None
                                else None),
            G_square_pe_exp=(float(data["G_square_pe_exp"])
                             if data.get("G_square_pe_exp") is not None
                             else None),
            valid=valid,
        )

    def load_json(self, path: str, overwrite: bool = False) -> list[str]:
        """从 JSON 文件注册一个或多个系数组，返回注册的名字列表。

        文件可以是单个系数组对象，或 {"sets": [...]} 形式的列表容器。
        """
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        items = data["sets"] if isinstance(data, dict) and "sets" in data \
            else [data]
        loaded = []
        for item in items:
            s = self.set_from_json(item)
            self.register(s, overwrite=overwrite)
            loaded.append(s.name)
        return loaded

    def save_json(self, names: list[str], path: str) -> None:
        """把指定系数组写出为 JSON 文件（{"sets": [...]} 容器）。"""
        data = {"sets": [self.set_to_json(self.get(n)) for n in names]}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)


# 元件共享的全局系数库：自定义系数组注册一次，全部元件可见。
GLOBAL_LIBRARY = CorrelationLibrary()
