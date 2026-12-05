/* FlowTurbine 在线演示前端：Pyodide 加载 + 结果渲染 + 拓扑图 */

const PYODIDE_VERSION = "0.28.3";
const INDEX_URL = `https://cdn.jsdelivr.net/pyodide/v${PYODIDE_VERSION}/full/`;
const WHEELS = [
  "flowturbine-0.1.0-py3-none-any.whl",
  "fluids-1.3.0-py3-none-any.whl",
];

/* ------------------------------------------------ 算例配置 */
const CASES = {
  channel: {
    title: "肋化内冷通道换热",
    subtitle: "两程蛇形通道（Han 1988 90° 横肋关联式）+ 尾缘气膜孔排，工质空气，水力-换热交替迭代",
    params: [
      { key: "t_in", label: "进口总温", unit: "K", min: 600, max: 900, step: 10, value: 700 },
      { key: "tw1", label: "第一程壁温", unit: "K", min: 800, max: 1100, step: 5, value: 950 },
      { key: "tw2", label: "第二程壁温", unit: "K", min: 800, max: 1100, step: 5, value: 920 },
      { key: "pe", label: "肋距比 p/e", unit: "-", min: 6, max: 16, step: 1, value: 10 },
    ],
    svg: {
      nodes: [
        { id: "供气腔", x: 60, y: 150, boundary: true },
        { id: "一程顶", x: 240, y: 150 },
        { id: "二程中", x: 240, y: 55 },
        { id: "叶外主流", x: 445, y: 55, boundary: true },
      ],
      comps: [
        { id: "第一程", from: "供气腔", to: "一程顶", color: "#00838F", label: "一程带肋通道" },
        { id: "第二程", from: "一程顶", to: "二程中", color: "#00838F", label: "二程带肋通道" },
        { id: "气膜孔排", from: "二程中", to: "叶外主流", color: "#DC2626", label: "气膜孔 ×30" },
      ],
    },
  },
  pump: {
    title: "泵-阀供水系统",
    subtitle: "离心泵（变频相似定律）+ 输送管 + 弯头 + 调节阀，节点法 Newton-Raphson，工质水",
    params: [
      { key: "speed", label: "泵转速比", unit: "-", min: 0.6, max: 1.2, step: 0.05, value: 1.0 },
      { key: "opening", label: "阀门开度", unit: "%", min: 0.15, max: 1.0, step: 0.05, value: 1.0 },
      { key: "length", label: "输送管长度", unit: "m", min: 5, max: 30, step: 1, value: 15 },
    ],
    svg: {
      nodes: [
        { id: "水箱", x: 55, y: 140, boundary: true },
        { id: "泵出口", x: 195, y: 140 },
        { id: "弯头前", x: 345, y: 140 },
        { id: "阀前", x: 490, y: 140 },
        { id: "回水池", x: 625, y: 140, boundary: true },
      ],
      comps: [
        { id: "水泵", from: "水箱", to: "泵出口", color: "#7C3AED", label: "离心泵" },
        { id: "输送管", from: "泵出口", to: "弯头前", color: "#2563EB", label: "直管段" },
        { id: "弯头", from: "弯头前", to: "阀前", color: "#EA580C", label: "90° 弯头" },
        { id: "调节阀", from: "阀前", to: "回水池", color: "#DB2777", label: "调节阀" },
      ],
    },
  },
  parallel: {
    title: "并联管路换热",
    subtitle: "并联两支路：A 管等壁温加热、B 管绝热旁通，汇流节点按热容流量混合，工质水",
    params: [
      { key: "t_in", label: "进口水温", unit: "K", min: 288, max: 313, step: 1, value: 293.15 },
      { key: "tw", label: "加热管壁温", unit: "K", min: 313, max: 363, step: 1, value: 343.15 },
      { key: "d_b", label: "旁通管 B 管径", unit: "mm", min: 14, max: 30, step: 1, value: 20 },
    ],
    svg: {
      nodes: [
        { id: "进口集箱", x: 55, y: 145, boundary: true },
        { id: "分流节点", x: 210, y: 145 },
        { id: "汇流节点", x: 430, y: 145 },
        { id: "出口集箱", x: 580, y: 145, boundary: true },
      ],
      comps: [
        { id: "进口连接管", from: "进口集箱", to: "分流节点", color: "#2563EB", label: "连接管" },
        { id: "加热管A", from: "分流节点", to: "汇流节点", color: "#DC2626",
          label: "加热管 A（等壁温）", waypoints: [{ x: 210, y: 60 }, { x: 430, y: 60 }] },
        { id: "旁通管B", from: "分流节点", to: "汇流节点", color: "#2563EB",
          label: "旁通管 B（绝热）", waypoints: [{ x: 210, y: 225 }, { x: 430, y: 225 }] },
        { id: "出口连接管", from: "汇流节点", to: "出口集箱", color: "#2563EB", label: "连接管" },
      ],
    },
  },
};

let pyodide = null;
let solveCase = null;
let currentCase = "channel";
let booting = false;

/* ------------------------------------------------ 状态与日志 */
function setStatus(msg, busy) {
  const el = document.getElementById("status");
  el.textContent = msg;
  el.classList.toggle("busy", !!busy);
}
function appendLog(msg) {
  const el = document.getElementById("log");
  if (el.hidden) el.hidden = false;
  el.textContent += msg + "\n";
  el.scrollTop = el.scrollHeight;
}

/* ------------------------------------------------ 引擎启动 */
async function boot() {
  if (booting || pyodide) return;
  booting = true;
  try {
    setStatus("下载 Pyodide 运行时（首次约 10 MB）…", true);
    pyodide = await loadPyodide({ indexURL: INDEX_URL });
    pyodide.setStdout({ batched: (s) => appendLog(s) });
    pyodide.setStderr({ batched: (s) => appendLog(s) });

    setStatus("加载 numpy / scipy …", true);
    await pyodide.loadPackage(["numpy", "scipy"]);

    setStatus("安装 FlowTurbine 引擎 …", true);
    const names = [];
    try { pyodide.FS.mkdir("/wheels_cache"); } catch (e) { /* 已存在 */ }
    for (const name of WHEELS) {
      const buf = await (await fetch("wheels/" + name)).arrayBuffer();
      pyodide.FS.writeFile("/wheels_cache/" + name, new Uint8Array(buf));
      names.push(name);
    }
    pyodide.globals.set("WHEEL_FILES", names);
    const fits = await (await fetch("props_fits.json")).text();
    pyodide.globals.set("PROPS_FITS_JSON", fits);
    pyodide.globals.set("STUB_PROPS", "1");
    const glue = await (await fetch("glue.py")).text();
    await pyodide.runPythonAsync(glue);

    solveCase = pyodide.globals.get("solve_case");
    setStatus("引擎就绪，正在计算默认工况 …", true);
    document.getElementById("runBtn").disabled = false;
    await run();
  } catch (err) {
    setStatus("启动失败：" + err.message, false);
    appendLog(String(err));
  } finally {
    booting = false;
  }
}

/* ------------------------------------------------ UI 构造 */
function buildCaseTabs() {
  const bar = document.getElementById("caseTabs");
  bar.innerHTML = "";
  for (const [id, c] of Object.entries(CASES)) {
    const btn = document.createElement("button");
    btn.className = "tab" + (id === currentCase ? " active" : "");
    btn.textContent = c.title;
    btn.onclick = () => { currentCase = id; buildCaseTabs(); buildParams(); run(); };
    bar.appendChild(btn);
  }
}

function buildParams() {
  const c = CASES[currentCase];
  document.getElementById("caseSubtitle").textContent = c.subtitle;
  const box = document.getElementById("params");
  box.innerHTML = "";
  for (const p of c.params) {
    const row = document.createElement("div");
    row.className = "param";
    const head = document.createElement("div");
    head.className = "param-head";
    const span = document.createElement("span");
    const val = document.createElement("b");
    val.textContent = fmtParam(p.value, p);
    head.appendChild(span); head.appendChild(val);
    span.textContent = `${p.label}（${p.unit}）`;
    const input = document.createElement("input");
    input.type = "range";
    input.min = p.min; input.max = p.max; input.step = p.step;
    input.value = p.value;
    input.oninput = () => { val.textContent = fmtParam(parseFloat(input.value), p); };
    input.onchange = () => { p.value = parseFloat(input.value); run(); };
    row.appendChild(head); row.appendChild(input);
    box.appendChild(row);
  }
}
function fmtParam(v, p) {
  if (p.step >= 1) return String(Math.round(v));
  return v.toFixed(2);
}
function gatherParams() {
  const out = {};
  for (const p of CASES[currentCase].params) out[p.key] = p.value;
  return out;
}

/* ------------------------------------------------ 求解与渲染 */
async function run() {
  if (!solveCase) return;
  const btn = document.getElementById("runBtn");
  btn.disabled = true;
  setStatus("计算中 …", true);
  await new Promise((r) => setTimeout(r, 20)); // 让状态先渲染
  try {
    const out = solveCase(currentCase, JSON.stringify(gatherParams()));
    const res = JSON.parse(out);
    if (res.error) {
      setStatus("计算失败：" + res.error, false);
      return;
    }
    render(res);
    setStatus(res.converged ? "计算完成（已收敛）" : "计算完成（未完全收敛，结果仅供参考）", false);
  } catch (err) {
    setStatus("计算失败：" + err.message, false);
    appendLog(String(err));
  } finally {
    btn.disabled = false;
  }
}

function render(res) {
  const summary = document.getElementById("summary");
  summary.innerHTML = "";
  for (const s of res.summary) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = s;
    summary.appendChild(chip);
  }

  const table = document.getElementById("resultTable");
  let html = "<tr>" + res.columns.map((c) =>
    `<th>${c[1]}${c[2] ? `<small>${c[2]}</small>` : ""}</th>`).join("") + "</tr>";
  for (const row of res.rows) {
    html += "<tr>" + res.columns.map((c) => {
      const v = row[c[0]];
      const cls = /^[-—0-9.]+$/.test(v) ? "num" : "";
      return `<td class="${cls}">${v}</td>`;
    }).join("") + "</tr>";
  }
  table.innerHTML = html;

  drawTopology(res);
}

/* ------------------------------------------------ 拓扑图 */
function drawTopology(res) {
  const cfg = CASES[currentCase].svg;
  const W = 680, H = 290;
  const nodeById = {};
  for (const n of cfg.nodes) nodeById[n.id] = n;
  const compQ = {};
  for (const r of res.rows) compQ[r.id] = r;

  const parts = [];
  parts.push(`<defs><marker id="arw" viewBox="0 0 10 10" refX="9" refY="5"
    markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M 0 0 L 10 5 L 0 10 z" fill="#334155"/></marker></defs>`);
  for (const c of cfg.comps) {
    const a = nodeById[c.from], b = nodeById[c.to];
    const pts = [[a.x, a.y], ...(c.waypoints || []).map((w) => [w.x, w.y]), [b.x, b.y]];
    const d = pts.map((p) => p.join(",")).join(" ");
    parts.push(`<polyline points="${d}" fill="none" stroke="${c.color}"
      stroke-width="3.5" marker-mid="url(#arw)"/>`);
    // 流量标签取中段
    const mid = pts[Math.floor(pts.length / 2)];
    const r = compQ[c.id];
    const q = r ? (r.q_lpm || r.mdot || "") : "";
    const unit = r && r.q_lpm !== undefined ? "L/min" : r && r.mdot !== undefined ? "kg/s" : "";
    const info = q !== "" ? `${q} ${unit}` : "";
    parts.push(`<text x="${mid[0]}" y="${mid[1] - 12}" text-anchor="middle"
      class="topo-label">${c.label}${info ? " · " + info : ""}</text>`);
  }
  for (const n of res.nodes) {
    const g = nodeById[n.id];
    if (!g) continue;
    const boundary = cfg.nodes.find((x) => x.id === n.id).boundary;
    parts.push(`<circle cx="${g.x}" cy="${g.y}" r="9"
      fill="${boundary ? "#1E3A8A" : "#FFFFFF"}"
      stroke="#1E3A8A" stroke-width="2"/>`);
    parts.push(`<text x="${g.x}" y="${g.y - 16}" text-anchor="middle"
      class="topo-node">${n.id}</text>`);
    const pv = n.p_kpa !== "—" ? `p=${n.p_kpa} kPa` : "";
    const tv = n.t_k !== "—" ? `T=${n.t_k} K` : "";
    const val = [pv, tv].filter(Boolean).join("  ");
    if (val) {
      const below = g.y > 180;
      parts.push(`<text x="${g.x}" y="${g.y + (below ? 30 : 26)}" text-anchor="middle"
        class="topo-value">${val}</text>`);
    }
  }
  const svg = document.getElementById("topo");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = parts.join("");
}

/* ------------------------------------------------ 启动 */
buildCaseTabs();
buildParams();
document.getElementById("runBtn").addEventListener("click", run);
window.addEventListener("load", boot);
