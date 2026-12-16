# Simcenter Flomaster 手册学习笔记（长期参考）

> 来源：《Simcenter Flomaster Components Reference Manual》（用户提供的 PDF，共 3633 页，
> 原件路径 `/workspace/.uploads/483b5a7d-1afe-4f65-813f-f38963f8ff7f_FM_ref.pdf`，
> 沙盒重置会丢失，需要时请用户重新上传）。
> 本笔记是逐页核实后的摘录 + 与 FlowTurbine 对标的结论，作为我们软件对齐 FM 口径的依据。
> 页码均为 PDF 内页索引（fitz 0-based，即手册正文页码）。

## 1. Hydraulic Node（第 45 章，p.3202–3217）

- 节点是元件间的连接点，水力节点"基于质量守恒计算 Node Level 压力"（p.3202）。
- **结果字段**（Table 614, p.3204）：
  - `Pressure` —— 节点压力（无 Total 前缀；FM 报告里的 "Node Pressure"）
  - `Total Temperature Result` —— 节点总温
  - `Pressure at Node Level` —— 标高修正压力：`P_datum = P_node + ρgZ`（p.3217, Eq 45-2423 附近）
  - 其余：Quality / Specific Humidity / Cavity Volume / Swirl 等
- 节点温度输入 `Temperature (T)` 仅用于物性评估（p.3207）。
- **Pressure-specifying Nodes**（p.3217）：与"零摩擦损失臂"的元件（如压力源）相连的节点，
  求解器直接钳位节点压力。**压力源钉死节点压力**——这是源-节点交互的基本语义。

## 2. Source: Pressure（Sources 章，p.2582–2597）——关键口径定义

输入参数（p.2588–2589）：

| 参数 | 定义 |
|---|---|
| **Pressure Defined at** | 1 = Datum Level / 2 = Node Level（压力给定所在的标高基准，默认 1） |
| **Total Pressure (P)** | 零标高下节点处的绝对压力，"irrespective of flow conditions"——直接钳位节点总压 |
| **Static Pressure (P)** | 分两种状态：<br>• **Reference Diameter 未设**：相邻元件臂内静压<br>• **Reference Diameter 已设**：**源元件内部**静压（以参考直径换算面积） |
| **Reference Diameter** | 静压源口径的参考直径，FM 按圆截面换算面积；也作为静压/静温结果的参考截面 |
| **Constant Temperature (Tc)** | 总温（若给静压则为臂内静温） |

仿真语义（p.2597）：

- "a pressure source **applies a constant pressure to the connecting node** irrespective of
  the other conditions"
- 可压缩仿真中压力可定义为 **absolute total pressure or static pressure**。

### ★ 静压源 + Reference Diameter 的节点压力机制（本轮对标的谜底）

> **节点压力 = 源给定静压 + 源臂速度头 ½ρ(Q/A_ref)²**

物理图像：给定静压 P_s 定义在**源元件内部**；流体被源吸走时从节点（腔室，v≈0）加速到
源口速度 v_ref = Q/A_ref 进入源内，入口无损失贝努利要求节点侧静压高出源内静压一个
速度头。因此 FM 报告的 Node Pressure（= 源口滞止压力）**高于**源面板给定值。

**数值验证**（两份 FM 报告反推 Reference Diameter，均为干净整数）：

| 案例 | ṁ [kg/s] | Q [m³/s] | 节点−源给定 | 反推 D_ref |
|---|---|---|---|---|
| Duct（K 口径） | 0.01662 | 0.0015154 | +50 Pa | **25.3 mm ≈ 25 mm** |
| Cd 孔板 | 0.0028 | 4.21e-4 | +20 Pa | **14.8 mm ≈ 15 mm** |

交叉验证：以报告节点压力为背压，两案例的元件压降都精确吻合
（Cd：10.9300−10.9282=180 Pa = 报告 0.0018 bar；Duct：10.9300−10.9285=150 Pa = 0.0015 bar）。

### 对 FlowTurbine 对标的操作结论

1. **静压源口径两边一致**（都钉死节点压力），无隐藏算法差异。
2. FM 导出表的压力显示是 **5 位有效数字截断**（10.9285→"10.928"），曾造成
   "+20/+50 Pa 神秘压升"的假象——真相是 Reference Diameter 动压头（见上表）。
3. **已实现**：PressureSource 新增 `reference_diameter` 参数（静压口径专用），
   节点压力 = 给定静压 + 源臂速度头，与 FM 逐项一致：
   - 求解：割线外循环（p_eff 依赖源臂流量，g(p)=p_target−p 单调递减，
     割线法 3 轮内收敛；定点格式在源口面积接近管面积时环路增益 >1 会
     振荡发散，故不用）
   - 防倒灌：吸收源（s<0）的 p_eff 受 clamp（≤ 对端压力 −1 Pa）——速度头
     方程的平方形式在倒灌支另有数学根，FM 报告的解始终在吸收支；供给源
     （s>0）不受限
   - ρ 口径：源温度物性（气体 total_temperature，退 _t0_ref）；
     FM 用节点侧实际温度，温差大时带来 ~±2% 口径带宽
   - 注入方向（s>0）的速度头语义按吸收支同式（+coeff·s²），无 FM 实测
     数据裁决；如需严格方向性（注入 = 源口加速损失，−coeff·s²）再扩展
4. 数值验证（duct K 算例，p_s=1092800、D_ref=0.025）：
   ṁ = 17.08 g/s vs FM 16.6（+2.9%，带宽内）；p_eff 偏移 +45.6 Pa vs
   FM +50。级联解析交叉验证（D_ref=0.015 → 10.74 g/s）✓。
5. 不设 reference_diameter 时行为与旧版完全一致（钉死节点静压）。

## 3. Source: Flow（p.2582, 2596）

- 强加质量流量（Mass Flow Rate，源→节点为正），温度为总温口径（Constant Temperature）。
- 流量源不钉死节点压力；节点压力由其他臂的能量方程反算（p.2596）。

## 4. Cd Discrete Loss（p.3254–3264）

- 气体流量：`ṁ = Cd·A·P_t1·ψ(P_stat2/P_t1)·sqrt(2/(R·T_t1·Z))`，壅塞时按临界压比封顶。
- 面板只有 Cd 输入；报告中的 Loss Coefficient（2Δp/ρv²）是后处理反算量，不是输入。
- 驱动 = arm1 总压 → arm2 静压；射流出口动压全额回收（arm2 静压 = 下游节点静压）。
- **已知局限**：动压正反馈增益 Cd²，闭环放大 1/(1−Cd²)；FM 自身同配置重复运行
  解漂移（实测：Cd 案例 2.86 vs 1.21 g/s，同参数两次结果差 2.4 倍，且其结果表
  内部不自洽 63%）。对 FM 交数注明口径与带宽。
- 我们 Orifice 默认 `model="flowmaster"` 即复刻此口径；`"textbook"`（纯静压差）为
  设计选型口径；K 驱动为厂家数据入口。

## 5. Internal Duct（p.1444–1480，前序会话核实）

- 连续/动量/能量方程（Eq 25-771~773）：绝热不旋转时滞止温度守恒（Fanno 型）。
- 摩擦选项：1 = Colebrook-White（层流 64/Re、过渡插值、湍流 Swamee-Jain）；
  2 = 湍流定值；**3 = 损失系数 K**（Δp = K·½ρv²，替代摩擦；我们 duct 的
  `friction_option="loss_k"` 复刻，纯代数解无进口动压头）。
- 扇区平均摩擦、旋转 Cf_rot、四类热边界、Dittus-Boelter + Ch_rot 旋转强化——
  详见 duct.py 文档串与 tests/test_duct.py。

## 6. FM 对标经验教训汇总

1. **导出表显示截断**：FM 导出表数值有有效位数截断，与报告冲突时以 Results 页为准。
2. **源给定 ≠ 节点生效值**：静压源 + Reference Diameter 时节点压力 = 给定 + 速度头。
3. **FM 解不唯一场景**：孔口直连双压力源（无其他阻力）时 Cd 口径动压反馈使方程退化，
   FM 结果是迭代路径快照——对标前先给网络加确定约束（管道/损失元件）。
4. **单位陷阱**：FM 报告出现过 Heat Flux "196.76 W/m²"（实为 kW/m²，与 h·ΔT 差 1000 倍）、
   面积 "0.0002"（1 位小数截断）等，交叉验算后再采信。
