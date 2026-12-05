"""生成在线演示用物性拟合系数（以 CoolProp 为真值源）。

产出 props_fits.json（与本脚本同目录）：
- Air:   T 300-1000 K, P 0.1-2.0 MPa；密度按 Z(T,P) 双二次修正，
         V/C/L 为 T 六次多项式 × 压力修正（pi^1..3 × theta^0..2）；
- Water: T 285-370  K, P 0.2-1.0 MPa（液态）；rho/slope T 多项式 + 线性压力项，
         V/C/L 为 T 六次多项式。

随机网格验证（600 点）：Air 最大相对误差 <0.8%，Water <0.1%，
密度误差 <0.01%。桌面版使用 CoolProp 全量物性，此拟合仅服务浏览器演示。
"""

import json
import os

import numpy as np
from CoolProp.CoolProp import PropsSI

AIR_R = 287.058  # J/(kg·K)


def sample(fluid, T, P):
    return {p: PropsSI(p, "T", T, "P", P, fluid)
            for p in ("D", "V", "C", "L")}


# ---------------------------------------------------------------- Air
Ta = np.linspace(300, 1000, 29)
Pa = np.array([0.1, 0.3, 0.6, 1.0, 1.5, 2.0])
theta = 300.0 / Ta
Z = np.zeros((len(Ta), len(Pa)))
rho_at = {}
for j, p_mpa in enumerate(Pa):
    for i, t in enumerate(Ta):
        rho_at[(i, j)] = sample("Air", float(t), p_mpa * 1e6)["D"]
        Z[i, j] = p_mpa * 1e6 / (rho_at[(i, j)] * AIR_R * t)
pi = Pa
M = np.zeros((len(Ta) * len(Pa), 6))
y = np.zeros(len(Ta) * len(Pa))
k = 0
for i in range(len(Ta)):
    for j in range(len(Pa)):
        th, x = theta[i], pi[j]
        M[k] = [x, x * th, x * th ** 2, x ** 2, x ** 2 * th, x ** 2 * th ** 2]
        y[k] = Z[i, j] - 1.0
        k += 1
coef_z, *_ = np.linalg.lstsq(M, y, rcond=None)

ref = {p: np.array([sample("Air", float(t), 1.0e6)[p] for t in Ta])
       for p in ("V", "C", "L")}
air_poly = {p: np.polynomial.polynomial.polyfit(Ta / 1000.0, v, 6).tolist()
            for p, v in ref.items()}
basis = [(k, m) for k in (1, 2, 3) for m in (0, 1, 2)]
air_pcorr = {}
for p in ("V", "C", "L"):
    M = np.zeros((len(Ta) * len(Pa), len(basis)))
    y = np.zeros(len(Ta) * len(Pa))
    k = 0
    base = np.polynomial.polynomial.polyval(Ta / 1000.0, air_poly[p])
    for i in range(len(Ta)):
        for j, p_mpa in enumerate(Pa):
            s = sample("Air", float(Ta[i]), p_mpa * 1e6)
            th, x = theta[i], p_mpa
            M[k] = [x ** bk * th ** bm for bk, bm in basis]
            y[k] = s[p] / base[i] - 1.0
            k += 1
    air_pcorr[p] = np.linalg.lstsq(M, y, rcond=None)[0].tolist()

# ---------------------------------------------------------------- Water
Tw = np.linspace(285, 370, 35)
rho_06 = np.array([sample("Water", float(t), 0.6e6)["D"] for t in Tw])
rho_02 = np.array([sample("Water", float(t), 0.2e6)["D"] for t in Tw])
rho_10 = np.array([sample("Water", float(t), 1.0e6)["D"] for t in Tw])
water_rho = np.polynomial.polynomial.polyfit(Tw, rho_06, 6).tolist()
slope = (rho_10 - rho_02) / 0.8
water_slope = np.polynomial.polynomial.polyfit(Tw, slope, 3).tolist()
wat_poly = {}
for p in ("V", "C", "L"):
    v = np.array([sample("Water", float(t), 0.6e6)[p] for t in Tw])
    wat_poly[p] = np.polynomial.polynomial.polyfit(Tw, v, 6).tolist()

# ---------------------------------------------------------------- 验证


def eval_air(T, P):
    pi_ = P / 1e6
    th = 300.0 / T
    z = 1.0 + coef_z[0] * pi_ + coef_z[1] * pi_ * th + coef_z[2] * pi_ * th ** 2 \
        + coef_z[3] * pi_ ** 2 + coef_z[4] * pi_ ** 2 * th + coef_z[5] * pi_ ** 2 * th ** 2
    out = {"D": P / (AIR_R * T) / z}
    for p in ("V", "C", "L"):
        base = np.polynomial.polynomial.polyval(T / 1000.0, air_poly[p])
        c = air_pcorr[p]
        r = 1.0 + sum(ci * pi_ ** bk * th ** bm
                      for ci, (bk, bm) in zip(c, basis))
        out[p] = base * r
    return out


def eval_water(T, P):
    out = {"D": np.polynomial.polynomial.polyval(T, water_rho)
           + np.polynomial.polynomial.polyval(T, water_slope) * (P / 1e6 - 0.6)}
    for p in ("V", "C", "L"):
        out[p] = np.polynomial.polynomial.polyval(T, wat_poly[p])
    return out


rng = np.random.default_rng(42)
errs = {("Air", p): 0.0 for p in ("D", "V", "C", "L")} | \
       {("Water", p): 0.0 for p in ("D", "V", "C", "L")}
for _ in range(600):
    T = rng.uniform(300, 1000)
    P = rng.uniform(0.1, 2.0) * 1e6
    truth = sample("Air", T, P)
    fit = eval_air(T, P)
    for p in ("D", "V", "C", "L"):
        errs[("Air", p)] = max(errs[("Air", p)], abs(fit[p] / truth[p] - 1.0))
    T = rng.uniform(285, 370)
    P = rng.uniform(0.2, 1.0) * 1e6
    truth = sample("Water", T, P)
    fit = eval_water(T, P)
    for p in ("D", "V", "C", "L"):
        errs[("Water", p)] = max(errs[("Water", p)], abs(fit[p] / truth[p] - 1.0))

print("=== 最大相对误差 ===")
for k, v in sorted(errs.items()):
    print(f"{k[0]:6s} {k[1]}: {v * 100:6.3f} %")

fits = {
    "air": {"coef_z": coef_z.tolist(), "poly": air_poly, "pcorr": air_pcorr},
    "water": {"rho": water_rho, "slope": water_slope, "poly": wat_poly},
}
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "props_fits.json")
with open(out, "w") as f:
    json.dump(fits, f)
print("saved", out)
