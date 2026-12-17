# FlowTurbine 开发记录（压缩版）

> 2026-12-17 整理。用途：脱离对话上下文与 GitHub 后，本地开发可独立
> 续接的全部状态快照。配合 `docs/fm_manual_notes.md`（FM 口径笔记）
> 使用。最后同步提交：e33490c（master）。

## 1. 项目定位

涡轮叶片冷却管网一维热流体求解器，与 Simcenter Flomaster（FM 7.9.0）
**逐项对标**：元件物理口径、边界语义、结果数值均以 FM 报告/手册为
基准，落入 ±8% 对标带宽视为命中。

- 技术栈：Python 3.11+ / numpy / scipy / CoolProp（工质物性）/
  PySide6（GUI）/ pytest（回归）
- 运行入口：`src/flowturbine/app.py`、`__main__.py`
- 测试：`tests/`（254 passed + 7 skipped @ e33490c），跑法
  `python -m pytest tests/ -q`

## 2. 架构地图

```
src/flowturbine/
├─ core/
│  ├─ network.py            Network：节点/元件容器、series_path、_warm_start
│  ├─ fluid.py              Fluid（CoolProp 封装，气/液判定 is_gas ρ<100）
│  ├─ aero.py               is_gas 等物性判定
│  ├─ topology_lint.py      拓扑校验（孤立节点/边界缺失/源冲突警告）
│  ├─ solver/steady.py      SteadySolver：串联一维求根 + 通用节点法
│  │                        Newton-Raphson（核心，见 §4.1）
│  ├─ solver/transient.py   瞬态求解器
│  ├─ thermal/solver.py     ThermalSolver：换热-水力交替迭代
│  ├─ thermal/integrator.py、correlations.py（Nu/HTC 关联式）
│  └─ components/
│     ├─ base.py            元件基类（flow_at Q(dp) 反演接口）
│     ├─ pipe.py、fittings.py、valve.py、pump.py
│     ├─ orifice.py         孔板：Cd 口径 = FM arm1 总压 → arm2 静压
│     │                     （可压缩 ψ 公式 + 壅塞），割线解 m=f(arm1(m))
│     ├─ duct.py            InternalDuct：FM Eq 25-771~799 全套
│     ├─ ribbed_channel.py  带肋通道
│     └─ sources.py         FlowSource / PressureSource（单端口源）
├─ io/project_io.py         工程序列化：按构造函数签名自动收发参数
│                           （新增元件参数默认免改序列化）
├─ gui/                     PySide6：main_window/document/units/theme
│  └─ widgets/              topology_canvas（画布）、property_panel
│                           （属性面板：签名驱动+单位/悬停/留空提示）、
│                           result_panel（结果表）
└─ post/report.py           结果报表
```

## 3. 开发时间线（里程碑压缩）

1. **串联求解**：两压力边界间串联路径一维求根（brentq），可压缩
   外层当地密度定点。
2. **通用节点法**：任意拓扑 Newton-Raphson；残差 = 节点质量守恒；
   中心差分雅可比；充分下降线搜索（≥2%，治平方根阻力曲线的边际
   振荡）；收敛判据绝对 tol + 相对 rtol 双轨；热启动
   `network._warm_start`。
3. **可压缩准一维**：气体（ρ<100）按质量流量求解，密度取当地
   静压/静温（_DensityFluid 代理 + 孔板含壅塞）。
4. **InternalDuct**：行进求解（RK4 动量+能量）；摩擦三选项
   Colebrook-White / 定值 f_turb / 总损失系数 K（代数口径）；
   四类热边界（绝热/热流/内壁温/外壁温+外换热）；固体层串联导热；
   旋转行进方程内计；端口语义见 §4.2。
5. **源元件**：FlowSource（强加流量+注入温度，补节点 inflow 无法
   定温的缺口）/ PressureSource（总压/静压口径）单端口源，
   求解器/GUI/序列化/lint 全链路。
6. **reference_diameter**（FM Source: Pressure 静压口径 Reference
   Diameter）：p_eff = p_s + ½ρ(Q/A_ref)² 外循环自洽（按源割线
   求根 + 多源 Gauss-Seidel + 联合终解校验；倒灌 clamp 为 0；
   ref_source_converged 标记不适定工况）。
7. **参考总温源优先**：PS total_temperature 自动覆盖节点旧值。
8. **FM duct 算例恢复与对标**（e33490c）：报告照片重传 → 全参数
   恢复 → `tests/test_fm_benchmark.py` 全链路命中（§5）。
9. **文档**：`docs/fm_manual_notes.md`（FM 手册口径笔记 + 对标
   教训，页码为 fitz 0-based，PDF 待重传复核）。

## 4. 求解口径（关键设计决策，改代码前必读）

### 4.1 SteadySolver.solve()

- 残差：节点 Σ流入 − Σ流出 + 外部注入 = 0；气体 kg/s、液体 m³/s。
- 边界映射优先级：静压源（_src_static）> 总压边界（_total_bc）>
  节点 props pressure。参考直径静压源走 `_solve_ref_sources` 外循环。
- **总压边界不做外层动压扣减**：管口动压在元件方程内自洽
  （arm1/滞止换算）。外层再扣会双重计入 → 倒灌正反馈发散
  （flowmaster_test4 教训，2Cd²>1 伪不动点）。
- **loss_k duct 端口**：进口跳过滞止换算（节点值即行进起点静压）、
  出口静压直连——FM 报告实证 Δp = K·½ρv²(冷进口) 为节点到节点
  全压差（146.7 ≈ 150 Pa）。
- K 口径 duct 的传热由 march_thermal 行进积分承担（march_hydraulic
  为代数解，q_wall=0 是预期行为）。

### 4.2 与 FM 对齐的口径（已验证）

- 孔板：mdot = Cd·A·P_t1·ψ·sqrt(2/(R·T_t1·Z))，arm1 总压含孔口
  动压头+旋转增压；割线解（大 Cd 时定点增益≈1）。
- 节点 = 滞止腔室（dry node）：端口动压在腔室耗散/自洽，不跨元件
  传递。
- 静压源节点值 = 设定值原值（duct 算例实证：10.93/10.9285 bar 圆整
  设定）；reference_diameter 是可选的动压自反馈机制。
- Nu 关联式默认 Dittus-Boelter 0.023/0.8/0.4——与 FM 报告
  Nu=209.0377（Re=1.0377e5）精确吻合。

## 5. FM 对标状态

### duct 算例（同事报告 2026-12-16，tests/test_fm_benchmark.py）

设置：双 Source: Pressure（1.0930/1.09285 MPa 静压）+ Duct Internal
（L=0.159 m、D_h=0.02、A=1.753e-4 m²（显示 0.0002 截断，站点
ṁ=ρvA 反推）、K=0.4336、800 °C 壁温偏心环腔、P_wet=4A/D_h）。

| 量 | FM | 本求解器 | 偏差 |
| --- | --- | --- | --- |
| ṁ | 16.6 g/s | 16.77 g/s | +1.0% |
| 出口总温 | 80.67 °C | 82.60 °C | +1.9 K |
| 总吸热 | ~1100 W | 1160 W | +5% |
| Nu / Re | 209.04 / 1.038e5 | 196.2 / 9.72e4 | −6% |

- Re/Nu −6% 系统差：FM 用冷进口常物性报告，本求解器沿程当地
  CoolProp——已知带宽，不修。
- **报告阅读教训**：`Pipe Length 0.1590` 就是 0.159 m（NTU 判据）；
  `Heat Flux Referred (W/m2)` 196.7 实为 kW/m² 量级。所有打印值须
  用 ṁ·cp·ΔT0、K·½ρv² 等独立恒等式交叉验证后再入对标表。

### Cd 孔板算例

FM 自身解漂移 2.86/1.21 g/s（解不唯一场景），带宽 ±8% 内命中。

### 待验证项（docs/fm_manual_notes.md §7.2）

1. 注入方向速度头语义（现实现：倒灌 clamp 为 0）无 FM 实测裁决。
2. ρ 口径：源温度 vs 节点侧实际温度（±2% 带宽）；现用参考截面
   当地密度（T0 − v²/2cp）。
3. 吸收侧源温度设置的作用（duct 算例节点 T0 = 到达流总温）。

## 6. 开发约定

- commit 用中文，说清口径依据；全量测试通过后直接提交（现在本地
  开发：测试通过即 commit，不再经 GitHub）。
- FM 对标问题先查 `docs/fm_manual_notes.md`；手册 PDF 未重传，
  页码引用（fitz 0-based）待复核。
- 新元件参数走构造函数签名：序列化（project_io）与 GUI 属性面板
  自动收发；单位补 `property_panel._UNITS`、悬停提示 `_TOOLTIPS`、
  留空提示 `_OPTIONAL_HINTS`。
- 测试即回归：FM 对标数字固化在 tests 里（test_fm_benchmark.py、
  test_sources.py、test_duct.py、test_orifice.py 等），改口径必须
  同步改测试并在 commit message 说明依据。

## 7. 本地开发环境（Windows）

```bat
cd D:\BaiduNetdiskDownload\flowturbine\flowturbine-src
git pull                 :: 最后一次同步到 e33490c（此后不再经 GitHub）
python -m venv .venv
.venv\Scripts\activate
pip install -e .
python -m pytest tests/ -q   :: 期望 254 passed, 7 skipped
python -m flowturbine        :: 启动 GUI
```

- GUI 若报 Qt 平台插件错误：确认 Python 为 64 位、PySide6 完整安装。
- CoolProp 需要 wheel 匹配 Python 版本。

## 8. 下一步候选（未排期）

- Cd 孔板算例报告照片化恢复（若有），固化为第二个 FM 回归。
- 手册 PDF 重传后复核 fm_manual_notes.md 页码引用与三条待验证口径。
- 瞬态求解器（solver/transient.py）与换热耦合迭代深化。
- GUI 结果面板展示 pressure_eff（参考直径源有效压力）。
