const $ = id => document.getElementById(id);
const sizes = { quick: 18, standard: 208, deep: 480 };
const presetNames = { quick: "快速试跑", standard: "标准训练", deep: "深入训练" };
const goalNames = { winrate: "提升通关率", target_50: "冲刺 50%+ 目标", boss: "攻克 Boss 与后期", stability: "专项修复薄弱环节" };
const resModeNames = { low: "低负载", balanced: "均衡", high: "高性能", unattended: "无人值守" };

for(let level=1;level<=20;level++){
  $("difficulty").add(new Option("独立规程 "+level+(level===13?" · 默认":""),level));
}
$("difficulty").value="13";
$("difficulty").onchange=async()=>{
  if(!info)return;
  const difficulty=Number($("difficulty").value);
  $("difficulty").disabled=true;
  $("go").disabled=true;
  warn("");
  try{
    await request("task",{method:"POST",headers:{"Content-Type":"application/json","X-Lab":info.token},
      body:JSON.stringify({action:"difficulty",difficulty})});
    location.reload();
  }catch(e){
    $("difficulty").value=String(info.engine.difficulty);
    warn(e.message);
    await refresh();
  }
};
let info, job, modelsData, recData, busy = false, fresh = null;
$("endpoint").textContent = location.origin + "/api/v1/jobs";

async function request(path, options) {
  const r = await fetch("/api/" + path, options);
  if (!r.ok) throw Error((await r.json().catch(() => ({}))).error || "连接已更新，请刷新页面");
  return r.json();
}

function fmtDuration(sec) {
  if (sec == null || !isFinite(sec)) return "估算中";
  sec = Math.max(0, Math.floor(sec));
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = sec % 60;
  if (h > 0) return `${h} 小时 ${m} 分`;
  if (m > 0) return `${m} 分 ${s} 秒`;
  return `${s} 秒`;
}

function readConfig() {
  const goal = $("goal").value;
  const resourceMode = $("resourceMode").value;
  const b = $("budget").value;
  const cfg = { mode: "auto", goal, resourceMode };
  if (b.startsWith("dur:")) {
    cfg.durationMinutes = Number(b.slice(4));
    cfg.preset = cfg.durationMinutes >= 120 ? "deep" : "standard";
  } else if (b.startsWith("preset:")) {
    const [, p, c] = b.split(":");
    cfg.preset = p;
    cfg.cycles = Number(c);
  } else {
    cfg.preset = $("preset").value;
    cfg.cycles = Math.max(1, Math.min(100, Number($("cycles").value) || 1));
    const mg = Number($("maxGames").value);
    if (mg > 0) cfg.maxGames = mg;
  }
  if (goal === "target_50") cfg.targetWinRate = 50.0;
  return cfg;
}

function renderTrend(history) {
  const box = $("trendPlot");
  if (!history || !history.length) {
    box.innerHTML = '<span class="muted">完成首轮独立验证后绘制通关率趋势</span>';
    return;
  }
  const W = 460, H = 136, L = 38, R = W - 14, T = 14, B = H - 22;
  const ptsOld = [], ptsNew = [];
  const n = history.length;
  const maxRate = Math.max(55, ...history.map(h => Math.max((h.old / Math.max(1, h.pairs)) * 100, (h.new / Math.max(1, h.pairs)) * 100)));
  const x = i => (n === 1 ? (L + R) / 2 : L + (R - L) * (i / (n - 1)));
  const y = v => B - (B - T) * (v / maxRate);

  history.forEach((h, i) => {
    const ro = (h.old / Math.max(1, h.pairs)) * 100;
    const rn = (h.new / Math.max(1, h.pairs)) * 100;
    ptsOld.push(`${x(i).toFixed(1)},${y(ro).toFixed(1)}`);
    ptsNew.push(`${x(i).toFixed(1)},${y(rn).toFixed(1)}`);
  });

  let svg = `<svg viewBox="0 0 ${W} ${H}">`;
  [0, 25, 50].forEach(v => {
    if (v <= maxRate) {
      svg += `<line x1="${L}" y1="${y(v)}" x2="${R}" y2="${y(v)}" stroke="${v === 50 ? "#5a7a72" : "#22303f"}" stroke-dasharray="${v === 50 ? "5 4" : "2 3"}"/>`;
      svg += `<text x="2" y="${y(v) + 4}" font-size="10" fill="#8fa3b8">${v}%</text>`;
    }
  });
  if (n > 1) {
    svg += `<polyline fill="none" stroke="#8a9eff" stroke-width="2" points="${ptsOld.join(" ")}"/>`;
    svg += `<polyline fill="none" stroke="#60e6bf" stroke-width="2.5" points="${ptsNew.join(" ")}"/>`;
  }
  history.forEach((h, i) => {
    const ro = (h.old / Math.max(1, h.pairs)) * 100;
    const rn = (h.new / Math.max(1, h.pairs)) * 100;
    svg += `<circle cx="${x(i)}" cy="${y(ro)}" r="3.5" fill="#8a9eff"/>`;
    svg += `<circle cx="${x(i)}" cy="${y(rn)}" r="4" fill="#60e6bf"/>`;
    svg += `<text x="${x(i)}" y="${H - 4}" text-anchor="middle" font-size="10" fill="#8fa3b8">第${h.cycle}轮</text>`;
  });
  svg += `<text x="${R}" y="12" text-anchor="end" font-size="10" fill="#60e6bf">● 候选策略　<tspan fill="#8a9eff">● 原策略</tspan></text>`;
  svg += "</svg>";
  box.innerHTML = svg;
}

function renderFailures(failures) {
  const list = failures?.breakdown || [];
  const box = $("failureBars");
  if (!list.length) {
    box.innerHTML = '<span class="muted">暂无失败分析样本，训练首轮后自动生成</span>';
    return;
  }
  box.innerHTML = list.slice(0, 5).map(item => `
    <div class="f-row">
      <div class="f-head"><span>${item.label}（均值第 ${item.avgTargetRound} 轮）</span><b>${item.share}%</b></div>
      <div class="f-track"><div class="f-fill" style="width:${Math.min(100, item.share)}%"></div></div>
    </div>
  `).join("");
}

function renderModels(data) {
  const box = $("modelList");
  const activeTag = $("modelActiveTag");
  const models = data?.models || [];
  const active = data?.active;
  activeTag.textContent = active ? `当前：${active.id}（${active.bestRate}%）` : "当前：基础策略 M6.5/M7";
  if (!models.length) {
    box.innerHTML = '<span class="muted">尚无已保存的模型版本，通过独立验证后将自动建档</span>';
    return;
  }
  box.innerHTML = models.slice(0, 8).map(m => `
    <div class="m-item ${m.active ? "active" : ""}">
      <div>
        <strong>${m.id}</strong> · <b>${m.winRate.toFixed(2)}%</b>
        <span class="muted"> (${m.wilsonCI[0]}–${m.wilsonCI[1]}% · ${m.pairs}对)</span>
      </div>
      <div>
        ${m.active ? '<span class="tag">当前使用</span>' : `<button data-rollback="${m.id}">一键回滚</button>`}
      </div>
    </div>
  `).join("");
}

function render() {
  const j = job || {};
  const other = j.active && j.mode !== "auto";
  const running = Boolean(j.active);
  const resume = ["paused", "failed", "stopped"].includes(j.state) && fresh !== j.id;
  const locked = running || resume;
  const cfg = readConfig();

  $("simpleConfig").hidden = locked;
  $("customRow").hidden = locked || $("budget").value !== "custom";
  $("fresh").hidden = !resume;
  $("stopBtn").hidden = !running;
  $("stopBtn").disabled = busy || j.state === "stopping";
  $("reportBtn").hidden = !j.id || !j.done;

  $("go").disabled = busy || j.state === "pausing" || j.state === "stopping";
  $("go").textContent = other ? "打开高级工作台"
    : j.state === "pausing" ? "正在暂停…"
    : j.state === "stopping" ? "正在安全停止…"
    : running ? "暂停训练"
    : resume ? "继续训练"
    : j.current ? "开始新一轮训练" : "开始训练";

  $("stage").textContent = other ? "高级任务运行中"
    : running ? (j.stage || "训练中")
    : resume ? ({ failed: "训练中断", paused: "已暂停", stopped: "已安全停止" }[j.state] + " · " + (j.stage || ""))
    : j.state === "done" ? `${goalNames[j.goal] || "自主训练"} · 已完成`
    : "准备训练";

  const curText = j.curriculum?.rationale || (j.stopReason || (locked ? "自主课程调度运行中" : "已就绪 · 自动选择最优调度"));
  $("curriculumFocus").textContent = curText;

  $("counter").textContent = (locked || j.state === "done") && j.total ? `${j.done} / ${j.total} 局` : "";
  document.querySelector("progress").value = j.total ? j.done / j.total : 0;
  document.querySelectorAll("#steps span").forEach((s, i) => s.classList.toggle("current",
    j.state === "done" || (locked && (j.stage || "").endsWith(["回溯学习", "复选", "独立验证"][i]))));

  if (locked) {
    const durText = j.durationMinutes ? `${j.durationMinutes} 分钟预算 · ` : "";
    $("plan").textContent = `${j.goalLabel || "自主训练"} · ${durText}${resModeNames[j.resourceMode] || "均衡"}模式`;
    $("hint").textContent = `已用 ${fmtDuration(j.elapsed)} · 可关闭网页，服务会在后台自动保存与切换策略`;
  } else {
    const durText = cfg.durationMinutes ? `限时 ${cfg.durationMinutes} 分钟` : `${cfg.cycles} 轮 · ${cfg.cycles * sizes[cfg.preset]} 局`;
    $("plan").textContent = `${goalNames[cfg.goal]} · ${durText} · ${resModeNames[cfg.resourceMode]}`;
    $("hint").textContent = (j.activeModelId ? `自动继承模型 ${j.activeModelId}` : j.current ? "自动继承上次成果" : "从 M7 自主决策基线起步") + " · 动态资源调度";
  }

  $("link").href = "/advanced" + (j.id ? "?id=" + j.id : "");

  // KPI cards
  const bestRate = j.bestRate || j.historicalBestRate || 0;
  $("kpiBest").textContent = bestRate ? `${bestRate.toFixed(2)}%` : "待验证";
  const lastQ = j.quality;
  $("kpiBestSub").textContent = lastQ?.wilsonCI
    ? `95% CI ${lastQ.wilsonCI[0]}%–${lastQ.wilsonCI[1]}% · 历史最高 ${(j.historicalBestRate || bestRate).toFixed(2)}%`
    : "目标：稳定超过 50%";

  if (lastQ) {
    const g = lastQ.roundGain;
    $("kpiGain").textContent = (g >= 0 ? "+" : "") + g.toFixed(2) + "%";
    $("kpiDiag").textContent = `${lastQ.diagnosis?.label || "评估完成"} · 行为变化 ${lastQ.behaviorChangeRate}%`;
    $("qualityTag").textContent = lastQ.diagnosis?.label || "已评估";
  } else {
    $("kpiGain").textContent = "—";
    $("kpiDiag").textContent = locked ? "等待本轮独立验证" : "尚无验证轮次";
    $("qualityTag").textContent = "待评估";
  }

  $("kpiProgress").textContent = `${j.done || 0} 局`;
  const speedText = j.gamesPerHour ? `${j.gamesPerHour} 局/小时` : "计算中";
  $("kpiEta").textContent = running ? `预计剩余 ${fmtDuration(j.etaSeconds)} · ${speedText}` : (j.stopReason || "就绪");

  const res = j.resources || {};
  if (res.total_ram_mib) {
    const usedG = ((res.total_ram_mib - res.free_ram_mib) / 1024).toFixed(1);
    const totalG = (res.total_ram_mib / 1024).toFixed(1);
    const freeG = (res.free_ram_mib / 1024).toFixed(1);
    const pwr = res.power_state === "Battery" ? "电池" : "交流电";
    $("kpiRes").textContent = `CPU ${res.cpu_percent}% · ${res.activeWorkers}/${res.targetWorkers} 路`;
    $("kpiResSub").textContent = `内存 ${usedG}/${totalG}G (余 ${freeG}G) · ${pwr} · ${res.throttleReason || "正常"}`;
    $("resPill").textContent = `CPU ${res.cpu_percent}% · 余 ${freeG}G · ${res.activeWorkers || res.targetWorkers}路`;
  }

  const last = j.history?.at(-1);
  $("finding").textContent = last
    ? (last.promoted ? `第 ${last.cycle} 轮候选通过独立验证（p=${last.p}），已自动晋级为最佳策略。` : `第 ${last.cycle} 轮保持原策略（挽回 ${last.rescued} / 退步 ${last.regressed}，p=${last.p}）。`)
    : locked ? "完成首轮独立验证后显示配对检验结论。" : "首轮完成后，这里会显示新旧策略在相同随机种子上的配对胜负。";

  $("rounds").replaceChildren(...(j.history || []).map(h => {
    const row = document.createElement("div");
    const q = h.quality || {};
    const diag = q.diagnosis?.label ? ` · ${q.diagnosis.label}` : "";
    row.textContent = `第 ${h.cycle} 轮 [${h.variant}]　原 ${h.old}/${h.pairs} vs 候选 ${h.new}/${h.pairs}　挽回 ${h.rescued} 退步 ${h.regressed}　p=${Number(h.p).toFixed(4)}${diag}　${h.promoted ? "✓ 已晋级" : "保留"}`;
    return row;
  }));

  $("memory").textContent = j.mode === "auto"
    ? `经验库 ${j.memorySize || 0} 条 · ${(j.hasGenome || j.championSize) ? "已启用 M7 策略模型" : "基础策略"}${j.source ? " · 已继承历史成果" : ""}`
    : "";

  renderTrend(j.history);
  renderFailures(j.failures);

  if (recData) {
    const hyps = recData.hypotheses?.length ? " " + recData.hypotheses[0] : "";
    $("aiPlanText").textContent = recData.summary + hyps;
  }
  renderModels(modelsData);

  if (j.error && resume) warn(j.error);
}

function warn(s) { $("error").hidden = !s; $("error").textContent = s; }

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    if (!info) info = await request("info");
    const e = info.engine;
    if (e) {
      $("engine").textContent = "模拟器 " + e.release + (e.profile==="shipped"?" · 原表倍率":" · 拟合倍率") + " · " + e.game +
        (e.missing.length ? " · " + e.missing.length + " 项时序采用默认值或估算" : "") +
        (Object.keys(e.settings).length ? " · 自定义规则" : "") + " · 成绩仅供模拟参考";
      $("engine").title = e.digest + "  " + e.missing.join(", ");
    }
    const [sumRes, modRes, recRes] = await Promise.all([
      request("summary"),
      request("models").catch(() => null),
      request("recommendations").catch(() => null),
    ]);
    if(sumRes.difficulty!==info.engine.difficulty){location.reload();return}
    job = sumRes;
    if(document.activeElement!==$("difficulty") || $("difficulty").disabled)
      $("difficulty").value=String(job.difficulty);
    $("difficulty").disabled=!!job.active;
    if (modRes) modelsData = modRes;
    if (recRes) recData = recRes;
    $("online").textContent = "本机在线";
    $("online").classList.remove("off");
    if (!job.error && $("error").textContent.startsWith("服务未连接")) warn("");
  } catch (e) {
    info = null;
    $("online").textContent = "离线";
    $("online").classList.add("off");
    warn("服务未连接，请重新启动桌面工作台。");
  } finally {
    busy = false;
    if (job && info) render();
    else $("go").disabled = true;
  }
}

$("go").onclick = async () => {
  if (busy || !info) return;
  if (job?.active && job.mode !== "auto") { location.href = "/advanced"; return; }
  busy = true; $("go").disabled = true; warn("");
  const action = job?.active ? "pause" : ["failed", "paused", "stopped"].includes(job?.state) && fresh !== job?.id ? "resume" : "start";
  try {
    await request("task", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Lab": info.token },
      body: JSON.stringify({ difficulty:info.engine.difficulty, action, id: job?.id, config: readConfig() }),
    });
    fresh = null;
  } catch (e) { warn(e.message); info = null; }
  finally { busy = false; await refresh(); }
};

$("stopBtn").onclick = async () => {
  if (busy || !info || !job?.id) return;
  busy = true; $("stopBtn").disabled = true; warn("");
  try {
    await request("task", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Lab": info.token },
      body: JSON.stringify({ difficulty:info.engine.difficulty, action: "stop", id: job.id }),
    });
  } catch (e) { warn(e.message); }
  finally { busy = false; await refresh(); }
};

$("reportBtn").onclick = async () => {
  if (!job?.id) return;
  try {
    const r = await fetch(`/api/report?id=${job.id}&format=markdown`);
    const md = await r.text();
    $("reportBody").textContent = md;
    $("downloadMd").href = `/api/report?id=${job.id}&format=markdown`;
    $("reportDialog").showModal();
  } catch (e) { warn(e.message); }
};
$("closeReport").onclick = () => $("reportDialog").close();

$("modelList").onclick = async e => {
  const vid = e.target?.dataset?.rollback;
  if (!vid || busy || !info) return;
  busy = true; warn("");
  try {
    await request("task", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Lab": info.token },
      body: JSON.stringify({ difficulty:info.engine.difficulty, action: "rollback", versionId: vid }),
    });
  } catch (err) { warn(err.message); }
  finally { busy = false; await refresh(); }
};

$("fresh").onclick = () => { fresh = job.id; warn(""); render(); };
["goal", "budget", "resourceMode", "preset", "cycles", "maxGames"].forEach(id => {
  $(id).onchange = () => { if (job) render(); };
});

refresh();
setInterval(refresh, 2000);
