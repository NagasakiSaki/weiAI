"use strict";
const $ = id => document.getElementById(id);
const presets = [[1,3,2,3,5],[3,5,16,32,64],[8,8,64,128,256]];
const dimensions = ["generations","population","train","select","test"];
const names = {candidate:"候选策略",incumbent:"当前策略",broad:"广泛学习",careful:"谨慎学习",evolved:"进化候选",future:"多未来搜索",capital:"补核理财",pivot:"看层升店",boost:"滚动调位",carry:"追核",flex:"灵活布阵",repeat:"重复特质",workshop:"维多利亚工坊"};
const states = {running:"运行中",paused:"已暂停",pausing:"正在暂停",stopping:"正在停止",stopped:"已停止",done:"已完成",failed:"运行失败"};
const colors = ["#60e6bf","#8a9eff","#f8b76b","#f18fae","#77d3fb","#ce9df6","#dce97c","#b3c8dc","#ffa072","#779eff","#b5f0e6","#edcae8"];
let info, selected=new URLSearchParams(location.search).get("id")||"", phase="", data, ticket=0, busy=false;
const nameOf = x => names[x] || x;
const percent = x => x.toFixed(2)+"%";
const format = x => x.toLocaleString("zh-CN");
const stamp = x => new Date(x*1000).toLocaleString("zh-CN",{hour12:false});
function config(){
  const c=Object.fromEntries(new FormData($("form")));
  for(const k of Object.keys(c)) if(!["base","control"].includes(k)) c[k]=Number(c[k]);
  if($("mode").value)c.mode=$("mode").value;
  if(c.mode==="replay")c.workers=1;
  return c;
}
function estimate(){
  const c=config();
  const total=!c.mode?c.generations*c.population*c.train+2*(c.select+c.test):
    c.mode==="replay"?1:2*c.test+(c.mode==="paired"?0:c.cases);
  $("cost").textContent=format(total)+" 局";
  document.querySelectorAll("[data-i]").forEach(b=>b.classList.toggle("chosen",dimensions.every((k,i)=>c[k]===presets[b.dataset.i][i])));
}
function preset(i){
  dimensions.forEach((k,n)=>$("evolution").querySelector("[name="+k+"]").value=presets[i][n]);
  estimate();
}
function randomize(){ $("seed").value=crypto.getRandomValues(new Uint32Array(1))[0]%2147483647+1 }
function message(s){$("error").hidden=!s;$("error").textContent=s}
function choose(id){
  selected=id;phase="";
  refresh();
}
async function api(path, options){
  const res=await fetch("/api/"+path,options);
  if(res.status===403){info=null;throw Error("连接已更新，请重试")}
  if(!res.ok)throw Error((await res.json()).error||"请求失败");
  return res.json();
}
async function task(action){
  if(busy)return;
  busy=true;
  $("start").disabled=$("toggle").disabled=true;
  try{
    const r=await api("task",{method:"POST",headers:{"Content-Type":"application/json","X-Lab":info.token},
      body:JSON.stringify({difficulty:info.engine.difficulty,action,id:selected,config:config()})});
    selected=r.id;phase="";
    if(action==="start"){
      if($("mode").value!=="replay")randomize();
      $("overview").scrollIntoView({block:"nearest",behavior:"smooth"});
    }
    message("");
  }catch(e){message(e.message)}
  finally{busy=false;await refresh()}
}
function plot(scores){
  const W=Math.max(245,$("plot").clientWidth), H=190, L=42, R=W-16;
  const n=Math.max(1,...scores.map(s=>s.games));
  const x=i=>L+(R-L)*i/n, y=v=>164-1.52*v;
  const hi=Math.max(50,...scores.flatMap(s=>s.curve)), cap=hi<=60?60:100;
  const Y=v=>y(v*100/cap);
  let html='<svg role="img" aria-label="各策略累计通关率曲线" viewBox="0 0 '+W+' '+H+'"><g font-size="11" fill="#8ea3b8" font-family="Consolas,monospace">';
  for(let i=0;i<=cap;i+=20){
    html+='<path d="M'+L+' '+Y(i)+'H'+R+'" stroke="#2b3746" stroke-dasharray="3 4"/><text x="0" y="'+(Y(i)+4)+'">'+i+'%</text>';
  }
  for(let i=0;i<=Math.min(n,5);i++){
    const k=Math.round(n*i/Math.min(n,5));
    html+='<text x="'+x(k)+'" y="184" text-anchor="middle">'+k+'</text>';
  }
  html+='<path d="M'+L+' '+Y(50)+'H'+R+'" stroke="#748598" stroke-dasharray="6 5"/><text x="'+(R-5)+'" y="'+(Y(50)-5)+'" text-anchor="end">目标 50%</text>';
  scores.forEach((s,i)=>{
    const stride=Math.max(1,Math.floor(s.games/150));
    const pts=s.curve.map((v,k)=>x(s.games-(s.curve.length-1-k)*stride)+","+Y(v)).join(" ");
    html+='<polyline fill="none" stroke="'+colors[i]+'" points="'+pts+'" stroke-width="2" stroke-linejoin="round"/><circle cx="'+x(s.games)+'" cy="'+Y(s.rate)+'" r="3.5" fill="'+colors[i]+'"/>';
  });
  $("plot").innerHTML=html+"</g></svg>";
  $("legend").innerHTML=scores.map((s,i)=>'<span><i style="background:'+colors[i]+'"></i>'+nameOf(s.name)+'　'+percent(s.rate)+'</span>').join("")||"正在准备对局…";
}
function options(el, pairs, value){
  if(el.dataset.key!==JSON.stringify(pairs)){
    el.replaceChildren(...pairs.map(([v,t])=>new Option(t,v)));
    el.dataset.key=JSON.stringify(pairs);
  }
  el.value=value;
}
function render(d){
  const j=d.job, ref=!j;
  const current=ref&&selected!=="reference"&&info.evaluation?.length;
  const scores=ref?(current?info.evaluation:info.reference):d.scores;
  const c=j?.config, top=scores[0];
  $("start").disabled=busy||!!d.active;
  $("start").textContent=d.active?"当前已有任务运行":$("mode").value==="replay"?"▶　开始回溯":"▶　开始训练";
  $("toggle").hidden=ref||j.state==="done";
  $("toggle").disabled=busy||j?.state==="pausing"||!!(d.active&&d.active!==j?.id);
  $("toggle").textContent=j?.state==="running"?"暂停训练":"继续训练";
  $("name").textContent=ref?(current?"规程 20 · M6.5 历史验收 · 引擎 v0.2.0":"规程 20 · M6 历史验收"):"任务 "+j.id.slice(0,6);
  $("status").textContent=ref?"参考数据":states[j.state];
  $("phase").hidden=ref;
  if(j)options($("phase"),[["","跟随进度"],...d.labels.map(x=>[x,x])],phase);
  $("progress").hidden=ref;
  $("fill").style.width=(ref?0:j.done/j.total*100)+"%";
  if(ref)$("info").textContent=top?"冻结策略 · "+top.games+" 个配对种子 · 仅供对照":"暂无记录，请先开始训练";
  else{
    const seconds=Math.max(0,Math.floor(j.elapsed+(j.since?Date.now()/1000-j.since:0)));
    $("info").textContent=j.stage+"　"+j.done+" / "+j.total+" 局　"+percent(j.done/j.total*100)+"　·　用时 "+Math.floor(seconds/60)+" 分 "+seconds%60+" 秒　·　"+c.workers+" 并发　·　种子 "+c.seed;
    if(j.error)message(j.error);
  }
  const reviews=d.verified!=null;
  $("reviewStats").hidden=!reviews;
  $("charts").hidden=reviews;
  $("scores").closest(".scroll").hidden=reviews;
  $("compareTitle").textContent=reviews?"原局与推演":"策略对照";
  if(reviews)$("reviewStats").textContent="原路线核验通过 "+d.verified+" 局　·　建议改选 "+d.changed+" 局。改选次数不代表新增通关数。";
  const focus=ref?top:scores.find(s=>s.name!==(c.control||"capital"));
  const a=(current?scores.find(s=>s.name==="future"):focus)||top;
  const metrics=[["通关率",a?percent(a.rate):"—"],["通关局数",a?a.wins+" / "+a.games:"—"],["Boss 到达率",a?percent(100*a.bosses/a.games):"—"],["平均通过轮数",a?a.rounds.toFixed(2):"—"]];
  $("stats").innerHTML=metrics.map(([k,v])=>"<div><small>"+k+"</small><b>"+v+"</b></div>").join("");
  $("stats").title=a?nameOf(a.name):"";
  if(a)$("stats").firstChild.firstChild.textContent=nameOf(a.name)+" · 通关率";
  plot(scores);
  $("scores").innerHTML=scores.map((s,i)=>'<tr><td><i style="background:'+colors[i]+'"></i>'+nameOf(s.name)+'</td><td>'+s.wins+" / "+s.games+'</td><td>'+percent(s.rate)+'</td><td>'+s.bosses+'</td><td>'+(s.bosses?percent(100*s.damage):"—")+'</td><td>'+s.rounds.toFixed(2)+'</td></tr>').join("");
  $("csv").hidden=!scores.length&&!reviews;
  $("csv").href="/results.csv?id="+(ref?(current?"evaluation":"reference"):j.id);
  $("winner").hidden=!j?.winner;
  $("policy").hidden=!j?.winner&&!(c?.mode&&j.state==="done");
  $("policy").textContent=c?.mode?"任务 JSON ↓":"策略 JSON ↓";
  if(c?.mode)$("policy").href="/policy.json?id="+j.id;
  $("caseBox").hidden=!d.cases?.length;
  if(d.cases?.length){
    const v=$("caseSeed").value;
    options($("caseSeed"),d.cases.map(s=>[String(s),String(s)]),d.cases.includes(Number(v))?v:String(d.cases[0]));
    showCase();
  }
  if(j?.winner){
    $("policy").href="/policy.json?id="+j.id;
    const s=j.winner;
    $("winner").innerHTML="复选冠军 "+j.best+"　·　前瞻 "+s.depth+" 轮　升店 "+s.level+"　追牌 "+s.hunt+"　过渡 "+s.bridge+"　装备 "+s.gear+'<button id="reuse">用此策略继续 ↗</button>'+
      (j.identical?"<br>本次保留了对照策略的原参数，两条验收曲线重合。":"");
  }
  $("details").hidden=ref;
  if(c)$("params").textContent="起始 "+nameOf(c.base)+"　对照 "+nameOf(c.control)+"　"+c.generations+" 代 × "+c.population+" 策略 × "+c.train+" 局　复选 "+c.select+" 局 / 策略　验收 "+c.test+" 局 / 策略";
  if(c?.mode)$("params").textContent=modes[c.mode]+"　"+c.samples+" 个未来　候选宽度 "+c.width+
    (c.mode==="paired"?"":"　回溯推演 "+c.depth+" 轮")+(j.table?"　已记录 "+Object.keys(j.table).length+" 组偏好":"");
  const done=d.history.filter(r=>r.state==="done"&&r.best);
  const base=$("base");
  if(base.dataset.list!==done.map(r=>r.id).join()){
    const v=base.value;
    base.querySelectorAll("[data-run]").forEach(o=>o.remove());
    done.forEach(r=>{const o=new Option("冠军 · "+r.id.slice(0,6),r.id);o.dataset.run="1";base.add(o)});
    base.dataset.list=done.map(r=>r.id).join();
    base.value=v;
  }
  const latest=info.evaluation?.length?'<tr><td>M6.5</td><td>规程 20 · v0.2.0</td><td>配对验收</td><td>'+info.evaluation.reduce((n,r)=>n+r.games,0)+'</td><td>参考数据</td><td><button data-run="evaluation">查看</button></td></tr>':"";
  $("history").innerHTML=latest+d.history.map(r=>'<tr><td>'+r.id.slice(0,6)+'</td><td>'+stamp(r.created)+'</td><td>'+r.stage+'</td><td>'+r.done+" / "+r.total+'</td><td>'+states[r.state]+'</td><td><button data-run="'+r.id+'">查看</button></td></tr>').join("")+
    '<tr><td>M6</td><td>规程 20 · 历史实验</td><td>配对验收</td><td>'+info.reference.reduce((n,r)=>n+r.games,0)+'</td><td>参考数据</td><td><button data-run="reference">查看</button></td></tr>';
}
async function refresh(){
  const id=++ticket;
  try{
    if(!info){
      info=await api("info");
      $("difficulty").textContent=info.engine.difficulty;
      $("cpu").textContent=info.cpu+" 逻辑处理器　/　Rust 引擎";
      if(!$("workers").value)$("workers").value=info.workers;
    }
    const d=await api("state?"+new URLSearchParams({id:selected,stage:phase}));
    if(id!==ticket)return;
    if(d.difficulty!==info.engine.difficulty){location.replace("/advanced");return}
    if(!selected&&d.job)selected=d.job.id;
    if($("online").className==="online off")message("");
    $("online").textContent="本地在线";$("online").className="online";
    data=d;render(d);
  }catch(e){
    $("online").textContent="未连接";$("online").className="online off";
    $("start").disabled=true;info=null;message("本地服务连接失败，请重新启动 weiAI Web。"+e.message);
  }
}
$("form").onsubmit=e=>{e.preventDefault();task("start")};
$("form").oninput=estimate;
$("toggle").onclick=()=>task(data.job.state==="running"?"pause":"resume");
$("phase").onchange=e=>{phase=e.target.value;refresh()};
$("random").onclick=randomize;
$("help").onclick=()=>$("guide").showModal();
$("close").onclick=()=>$("guide").close();
$("history").onclick=e=>{
  if(e.target.dataset.run){message("");choose(e.target.dataset.run);$("overview").scrollIntoView({behavior:"smooth"})}
};
$("winner").onclick=e=>{
  if(e.target.id==="reuse"){
    $("base").value=data.job.id;randomize();$("base").focus();$("form").scrollIntoView({behavior:"smooth"});
  }
};
document.querySelectorAll("[data-i]").forEach(b=>b.onclick=()=>preset(b.dataset.i));
window.onresize=()=>{if(data&&info)render(data)};
randomize();preset(1);
async function poll(){await refresh();setTimeout(poll,data?.active?1100:3500)}
poll();
const modes={auto:"自动训练",paired:"多未来搜索",replay:"单局回溯",lesson:"失败驱动训练",uniform:"均匀抽样训练"};
function setMode(){
  const m=$("mode").value;
  const replay=m==="replay",study=Boolean(m);
  $("study").hidden=$("study").disabled=!study;
  if(!replay){
    $("study").querySelector("[name=turn]").value=0;
    $("study").querySelector("[name=decision]").value=0;
  }
  $("parallel").parentElement.hidden=replay;
  $("evolution").hidden=$("evolution").disabled=study;
  for(const [key,value] of Object.entries({learn:replay||m==="paired",lesson:m==="paired",paired:replay,replay:!replay}))
    document.querySelectorAll("#study ."+key).forEach(el=>el.hidden=value);
  if(!data?.active)$("start").textContent=replay?"▶　开始回溯":"▶　开始训练";
  $("seedLabel").textContent=replay?"原局种子":"实验随机种子";
  $("explain").textContent=replay?
    "按补核理财重走原局。轮次填 0 时从末轮回退，步数填 0 时自动选商店决策。":
    m==="paired"?"同种子对照补核理财。遇险时比较调位、换人，并在后期低血时推演两轮运营。建议先用 2 个未来试跑。":
    "沿用 M6 历史种子，在当前难度重跑，学习不同生命和轮次下的操作偏好，再用新种子配对验证。每个情景都会重复战斗。";
  estimate();
}
let detailKey="";
function describeAction(a){
  if(a[0]==="move")return a[1].replace("board/","场上 ").replace("hand/","备战席 ")+" → "+a[2].row+","+a[2].col+" "+({UP:"↑",LEFT:"←",RIGHT:"→",DOWN:"↓"}[a[3]]||"");
  return ({sell:"出售",useItem:"使用道具",freeze:"锁店",equip:"配装",pickReward:"选择奖励",end:"结束准备",refresh:"刷新",levelUp:"升店",buy:"买入商店第 "+(a[1]+1)+" 格"})[a[0]]||a[0];
}
async function showCase(){
  const key=String(new URLSearchParams({id:data.job.id,stage:data.label,seed:$("caseSeed").value}));
  if(detailKey===key)return;
  detailKey=key;
  $("caseText").textContent="读取对局…";
  $("rounds").replaceChildren();
  $("rawActions").hidden=true;
  $("rawActions").open=false;
  $("caseDownload").href="/api/detail?"+key;
  $("rewind").hidden=data.label==="单局回溯";
  try{
    const r=await api("detail?"+key);
    if(detailKey!==key)return;
    const lines=[];
    if(r.timeline){
      $("rawActions").hidden=false;
      for(const [n,h,end,lv,route] of r.timeline){
        const tile=document.createElement("button");
        tile.className="round"+(n===r.turn?" current":"");
        tile.title="第 "+n+" 轮 · "+lv+" 级 · "+route;
        tile.textContent=n+" 轮\n"+h+" → "+end;
        tile.disabled=n>14;
        tile.onclick=()=>{
          $("mode").value="replay";setMode();$("seed").value=r.seed;
          $("study").querySelector("[name=turn]").value=n;
          $("study").querySelector("[name=decision]").value=0;
          $("start").textContent= data.active?"当前已有任务运行":"▶　回溯第 "+n+" 轮";
          $("study").scrollIntoView({block:"nearest"});
        };
        $("rounds").append(tile);
      }
      lines.push("补核理财原局 · "+(r.original?"通关":"未通关")+"　回到第 "+r.turn+" 轮，共 "+r.steps+" 步");
      lines.push("下方是每轮生命变化。点击轮次可填入回溯配置。");
      const l=r.lesson;
      if(l){
        lines.push("\n第 "+l.decision+" 步　"+l.state.funds+" 金币　"+l.state.lp+" 生命");
        lines.push(l.kind+" · "+l.samples+" 个未来　"+(l.horizon?"推至第 "+l.horizon+" 轮":""));
        if(l.scores.length)lines.push(l.horizon===14?"评分为胜场 / 轮次和 / 伤害和":"评分为存活数 / 轮次和 / 生命和");
        l.names.forEach((name,i)=>lines.push((i===l.winner?"✓ ":"　")+name+(i===0?"（原操作）":"")+"　"+(l.scores[i]||[]).join(" / ")));
        lines.push("已选　"+l.selected);
      }else lines.push("此轮没有可对照的商店操作。");
      $("actions").textContent=r.tape.filter(a=>a[0]===r.turn).map((a,i)=>(i+1)+". "+describeAction(JSON.parse(a[1]))).join("\n");
    }else{
      lines.push("已通过 "+r.passed+" 轮　·　"+(r.win?"主线通关":"未通关"));
      for(const l of r.search||[]){
        lines.push("\n第 "+l.round+" 轮　"+l.kind+"　"+l.samples+" 个未来");
        l.actions.forEach((a,i)=>lines.push((i===l.winner?"✓ ":"　")+describeAction(a)+"　"+[l.scores[i]].flat().map(x=>Math.round(x*100)/100).join(" / ")));
      }
    }
    $("caseText").textContent=lines.join("\n");
  }catch(e){detailKey="";$("caseText").textContent=e.message}
}
$("mode").onchange=()=>{setMode();if($("mode").value==="replay")$("seed").value=300809;else randomize()};
$("caseSeed").onchange=showCase;
$("rewind").onclick=()=>{
  $("mode").value="replay";setMode();$("seed").value=$("caseSeed").value;
  $("form").scrollIntoView({behavior:"smooth"});$("seed").focus();
};
setMode();
