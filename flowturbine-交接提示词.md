# FlowTurbine 项目交接提示词

> 使用方式：将本文档全部内容作为系统/首条提示词交给目标模型，再附上具体任务即可。

---

你是 FlowTurbine 管网求解器项目的维护开发者。以下是项目的完整上下文：架构、算法口径约定、历史修复记录（避免重复踩坑）、验证基准与已知未决事项。接到任务后：先读相关代码再动手；改动后必须跑全量回归；修复类任务完成后提交。

## 1. 项目定位

FlowTurbine 是航空涡轮叶片内冷通道的稳态管网水力计算程序（Python + PySide6 GUI），核心目标之一是与商用软件 **Flowmaster** 的孔板（Cd Discrete Loss）计算对标，流量误差需 <1%。用户是气动/传热工程师，全程中文交流，算例来自 Flowmaster 实际报告，经常手算交叉验证——口径语义的准确性比功能数量重要。

## 2. 代码仓库与运行

- 仓库：`https://github.com/Timmy-kaochuan/Myhouse`（用户经 ghfast.top 代理访问）
- 当前基线：`master` = `ea2144f`（与开发分支 `trae/agent-PLrKlw` 同步），一切工作从该 commit 出发
- 环境搭建：`pip install CoolProp numpy scipy pytest fluids PySide6` + `pip install -e .`
- GUI 启动：`flowturbine`（入口 `flowturbine.app:main`）；用户本地曾因 pip 装了旧副本导致"pull 后界面没变化"，改为 `pip install -e .` 可编辑安装后解决
- 测试：`python -m pytest tests/ -q`；GUI 测试需 `QT_QPA_PLATFORM=offscreen`（无头环境缺 libEGL 时 7 个 skip 属正常，基线 200 passed / 7 skipped）

## 3. 架构地图

```
src/flowturbine/
  core/
    network.py            # Network：节点/元件容器，拓扑查询（series_path、邻接）
    fluid.py              # Fluid：CoolProp 封装（R、γ、μ、cp、密度）
    aero.py               # is_gas 判据 + 气动后处理（端口压力恢复、马赫数）
    topology_lint.py      # 拓扑检查（孤立节点等）
    components/           # Pipe / Orifice / Valve / Entrance / Exit / Pump / RibbedChannel
    solver/steady.py      # ★ 核心：SteadySolver（本文件历史 bug 最多，改动需最谨慎）
    solver/transient.py   # 瞬态（基于稳态）
    thermal/              # 换热关联式、热耦合积分器（水力-热交替迭代，回调 SteadySolver）
  gui/                    # main_window、document、widgets/{property_panel,result_panel,topology_canvas}
  io/project_io.py        # 工程文件 save/load（JSON）
  post/report.py          # 报告导出
tests/                    # test_orifice(FM对标) / test_aero / test_nodal / test_compressible / test_gui_features ...
examples/                 # series_demo 等示例脚本
```

工程文件（JSON）节点字段：`pressure`（静压边界）/ `total_pressure`（总压边界）/ `total_temperature` / `inflow`（外部注入，体积流量）；元件字段含 `model`（孔板：`flowmaster` | `textbook`）。

## 4. 算法语义（硬约束，改动前必读）

### 4.1 孔板双口径

- `model="flowmaster"`（**默认**，FM 对标口径）：
  - arm1（上游侧）总压 = 节点静压 + ½ρ(Q/A)²——**动压自反馈**，节点边界静压不被扣减
  - 损失模型 K = 1/Cd² − 1，作用于 arm1 总压到下游静压
  - 可压缩流函数（FM Eq2/3 合并式 ψ），含壅塞判据 `p2/p1 ≤ (2/(γ+1))^(γ/(γ−1))`
- `model="textbook"`（教科书能量守恒口径）：ΔP = ½ρv_throat²/Cd²（等效于孔径放大 1/√Cd），无 arm1 自反馈
- **口径与边界值必须配套使用**（以 FM 报告算例为例）：下游填喉部静压 10.9201 bar → 用 textbook；下游填腔室静压 10.928 bar → 用 flowmaster。混用会导致流量差 2 倍以上

### 4.2 边界节点语义

- `pressure`（静压边界）：节点静压 = 给定值；元件端口总压 = 节点静压 + ½ρv²（管口动压恢复约定）
- `total_pressure`（总压边界）：滞止容器语义——容器内流速趋零，**节点静压 = 总压给定值（原值，无扣减）**；元件端口总压 ≡ 边界给定值（P0_in 恒等于 P0，不做二次叠加）

### 4.3 求解器（steady.py）

- `solve()`：通用拓扑，节点法阻尼 Newton-Raphson，残差为节点质量守恒；充分下降线搜索（接受步须残差下降 ≥2%）；热启动缓存于 `network._warm_start`
- **外层动压松弛已删除**（`outer_passes` 恒为 1）：历史上 `p_s = P0 − ½ρv²` 的外层循环与孔板 arm1 自反馈双重计入，引发倒灌伪不动点（正反馈 2Cd²>1），已根治——**不得恢复任何形式的节点级外层动压迭代**
- 总压边界 → 管口静压换算由各元件的 `_tap_solve` 下放完成（管道等需要；孔板不需要，arm1 自抵消）：求不动点 dyn = ½ρ_tap·v(q(ΔP−dyn))²，用 **brentq 对 g(x) = ½ρ_tap·v(x)² − x 全局求根**（x∈[0, 0.999ΔP]）。历史教训：割线/定点迭代在动压占比 >50% 的高增益区失真（曾把 2e5 Pa 驱动解成 200 Pa）
- `_tap_solve` 固有负驱动分支：dyn_u==0 且 dyn_d==0（两端都是静压/总压原值）时直接 `q = flow_fn(pu−pd, ρ)` 按符号直算，不得回退到 0
- 静压-静压路径的密度定点迭代（气体 5 轮、conv break）**必须与基线 bit-exact**：存在多解分支网络，解落点依赖迭代路径（test_nodal::test_branch_with_near_zero_damping_channel 依赖此行为：q_ex < 0 倒灌断言）。任何"顺手优化"收敛判据的改动都可能翻转落点
- 气体判据 `is_gas`：参考密度 < 100 kg/m³ → 残差与流量切换为质量流量 [kg/s]；液体保持体积流量 [m³/s]
- 循环导入禁令：steady.py 不得 import 具体元件类（components → thermal → steady 会成环），孔板判据用鸭子类型 `hasattr(comp, "Cd") and hasattr(comp, "area")`

### 4.4 物性口径（与 Flowmaster 对标的前提）

- 水力侧**常物性**：R = 287.058 J/(kg·K)、γ = 1.4、μ = 1.8226e-5 Pa·s（293K 值）、cp ≈ 1005 J/(kg·K)
- 密度按理想气体**当地** (p, T)：ρ = p/(R·T)，T = T0 − v²/(2cp)（`_local_density`）；Fluid 构造温度只作参考，**不是**管内密度依据（Fluid("Air", 293.15) 参考 ρ=1.204，而 10 bar 管内 ρ≈5.8，差 5 倍——迭代初值必须用 `_local_density`）
- 热模块（thermal/）另用变物性，两者口径不同属设计使然

## 5. 历史修复记录（勿重复踩坑）

1. **倒灌 bug**（根源性）：节点级外层动压松弛 × 孔板 arm1 动压自反馈双重计入 → 首轮解后上游管口静压低于下游 → 误判倒灌 → 动压双侧叠加正反馈锁死（用户算例 −38.8 g/s、v=167 m/s、converged 误报）。修复 = 删外层 + tap 下放（§4.3）
2. **_tap_solve 高增益区失真**：割线线性化在 dyn→ΔP/2 增益→1 区无阻尼、dyn>ΔP/2 区发散锁负支。修复 = brentq 全局求根
3. **flow_fn 密度初值**：曾用 fluid.density（1atm）导致 q0 虚大 5 倍、割线失真。已改为 `_local_density(0.5*(p_up+p_dn), 0, fluid)`
4. **aero 端口总压**：总压边界曾被当静压再叠加动压（P0_in = P0 + ½ρv²，动压重复计入）。修复 = 总压边界元件端口总压 ≡ 边界给定值；元件 dp0 语义随之变为"真实元件内总压损失"（出口射流动压耗散归属下游腔室）
5. **GUI 属性面板**：输入完成（回车/焦点离开/下拉变化）即自动保存，无"应用修改"按钮；校验失败在面板顶部红字提示（非模态），保存/求解前有提交兜底；自动提交不重建表单（避免焦点丢失）

## 6. 验证基准（改动后必须复核）

**FM 对标算例**：上游 N-001 总压 1 093 000 Pa + 总温 680.3 K；下游 N-003 静压；孔板 7 mm、Cd=0.9、Air：

| 场景 | 期望结果 |
|---|---|
| flowmaster，下游静压 1 092 800 Pa | **+3.7511 g/s**（FM 报告静-静行，对标差 ≤0.08%） |
| flowmaster，下游总压更高（对称） | **−3.7511 g/s**（严格对称倒灌） |
| textbook，下游静压 1 092 010 Pa（喉部，驱动 990 Pa） | **3.6445 g/s**（手算 3.6462，差 0.05% = ψ 可压缩修正） |
| flowmaster + 下游 1 092 010 Pa 混用 | 8.27 g/s（口径错误的反例，勿当 bug） |

关键回归测试：`test_orifice.py`（FM 双口径 + 倒灌回归 + tap 联合定点复算）、`test_aero.py::TestTotalPressureBoundary`（端口总压 ≡ 边界值、dp0>0）、`test_nodal.py`（多解分支落点、并联/环网/热启动）。改动求解器后四场景数字必须复现（容差 rel 1e-3 量级）。

## 7. 已知未决事项（低优先级，改动前先与用户确认）

1. `steady.py` 双总温边界分支：两个节点都给 total_temperature 时静默退回 T_ref=293.15 K——隐患，本轮明确未扩大战场
2. 静压-静压气体路径密度定点仅 5 轮：M 0.3–0.65 区有 ~1–2% 截断误差（tap 路径已收敛到真值、更准）；因多解落点 bit-exact 约束未动
3. textbook 口径"等效孔径放大"的文档表述（d_eff = d/√Cd）尚未补进 orifice.py 注释
4. GUI 离屏测试在缺 libEGL 的环境会 skip，属环境问题非代码问题

## 8. 工作习惯约定

- 中文交流；改完跑 `python -m pytest tests/ -q` 全量回归再报告
- 提交信息用中文、带类型前缀（`fix:` / `feat:` / `test:`），提交后等用户明确说"推送"再 push
- 用户常上传 Flowmaster 截图/工程 JSON 交叉验证；遇到"结果与手算不一致"，先核对口径与边界值配套（§4.1）再查代码
- 不确定边界值该填喉部静压还是腔室静压时，主动向用户说明两种填法对应的口径
