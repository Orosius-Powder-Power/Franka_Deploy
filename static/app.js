"use strict";

const $ = id => document.getElementById(id);
const inactive = new Set(["idle", "completed", "stopped", "error"]);
const phaseName = {idle:"空闲", running:"运行中", stopping:"正在停止", completed:"已完成", stopped:"已停止", error:"出错"};
const phaseActive = () => !snapshot || !inactive.has(snapshot.phase);
let deskReady = false;
let stopDictation = null;
let snapshot, models = [], ownedId = null, pending = false, observing = false, connected = false;
let recentActions = [], lastActionKey = "", lastEventKey = "", modelRequest = 0;
const form = $("task");
const cams = Array.from(document.querySelectorAll(".camera"));

async function api(path, body, timeout = 10000) {
  const cancel = new AbortController();
  const timer = setTimeout(() => cancel.abort(), timeout);
  try {
    const options = {cache:"no-store", signal:cancel.signal};
    if (body !== undefined) {
      options.method = "POST";
      options.headers = {"Content-Type":"application/json"};
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    const result = await response.json();
    if (!response.ok || result.ok === false) throw new Error(result.error || "请求失败 HTTP " + response.status);
    return result;
  } finally { clearTimeout(timer); }
}
function note(el, str) { el.textContent = str || ""; el.hidden = !str; }
function tell(str) { note($("notice"), str); }
function opt(text, value) { return new Option(text, value); }
function selected() { return models.find(m => modelKey(m) === $("model").value && m.compatible === true); }
function modelKey(m) { return JSON.stringify([m.provider,m.id]); }
function controls() {
  const busy = phaseActive() || pending || observing;
  const model = selected();
  const wristOnline = document.querySelector('.camera[data-role="wrist"]').classList.contains("online");
  const awomo = model?.provider === "awomo";
  $("piper-options").hidden = !awomo;
  $("rotate-wrist").disabled = $("include-front").disabled = busy || !awomo;
  const front = awomo && $("include-front").checked;
  const missingFront = front && !document.querySelector('.camera[data-role="front"]').classList.contains("online");
  if (awomo) {
    const stats = model.id === "awomo0.5-piper-digua" ? "地瓜版暂用 T0034 左臂中点，统计文件待核实。" : "左臂按归一化中点占位。";
    $("piper-note").textContent = (front ? "前视和右腕" : "仅右腕") + " · 请在指令中指定右夹爪。只执行右臂动作。" + stats +
      (missingFront ? " 正在等待前视相机上线。" : "");
  }
  $("start").title = !wristOnline ? "等待腕部相机上线" : missingFront ? "等待前视相机上线" : "";
  $("start").disabled = busy || !!stopDictation || !model || !connected ||
    (form.elements.mode.value === "live" && !deskReady) || !wristOnline || missingFront;
  $("model").disabled = busy;
  $("home").disabled = busy || !connected || !deskReady;
  $("observe").disabled = busy || !connected || observing;
  $("stop").disabled = !snapshot || inactive.has(snapshot.phase) || snapshot.phase === "stopping";
}
function printable(value) {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(v => typeof v === "number" ? number(v) : printable(v)).join(", ");
  return Object.entries(value).map(([k,v]) => k + "  " + printable(v)).join("\n");
}
function number(v) { return Number.isFinite(v) ? String(Number(v.toFixed(5))) : "—"; }
async function loadModels() {
  const seq = ++modelRequest;
  $("reload").disabled = true;
  note($("model-notice"), "正在读取模型及输入要求…");
  try {
    const result = await api("/api/models",undefined,120000);
    if (seq !== modelRequest) return;
    const previous = $("model").value;
    models = result.models || [];
    const select = $("model");
    select.replaceChildren();
    const groups = new Map();
    for (const m of models) {
      if (!groups.has(m.provider)) {
        const g = document.createElement("optgroup");
        g.label = m.provider === "awomo" ? "Awomo · Piper 跨本体" : m.provider;
        groups.set(m.provider,g);
        select.append(g);
      }
      const choice = opt((m.label || m.id) + (m.compatible ? "" : " · " + (m.reason || "与当前工位不兼容")), modelKey(m));
      choice.title = m.id;
      choice.disabled = !m.compatible;
      groups.get(m.provider).append(choice);
    }
    const available = models.filter(m => m.compatible);
    if (available.length) select.value = available.some(m => modelKey(m) === previous) ? previous : modelKey(available[0]);
    else select.prepend(opt("没有适合此 FR3 的可用模型",""));
    const errors = (result.errors || []).map(printable).join(" · ");
    note($("model-notice"),errors || (available.length ? "" : "请核对服务端模型配置和访问权限。"));
  } catch (e) {
    if (seq !== modelRequest) return;
    models = [];
    $("model").replaceChildren(opt("模型列表不可用",""));
    note($("model-notice"),"载入失败 · " + e.message);
  } finally { if (seq === modelRequest) { $("reload").disabled = false; controls(); } }
}
function ask(title, body, yes) {
  const d = $("confirm");
  $("confirm-title").textContent = title;
  $("confirm-body").textContent = body;
  $("confirm-ok").textContent = yes;
  d.returnValue = "cancel";
  return new Promise(resolve => {
    d.addEventListener("close",() => resolve(d.returnValue === "confirm"),{once:true});
    d.showModal();
  });
}
async function command(path, body) {
  pending = true;
  tell("");
  controls();
  try {
    const result = await api(path, body);
    ownedId = result.id;
    if (ownedId == null) throw new Error("服务未返回任务编号，请检查任务状态。");
    await refresh();
  } catch (e) { tell(e.message); }
  finally { pending = false; controls(); }
}
form.addEventListener("submit", async evt => {
  evt.preventDefault();
  if (pending || phaseActive() || stopDictation) return;
  const model = selected();
  const instruction = $("instruction").value.trim();
  const rounds = $("rounds").valueAsNumber;
  const mode = form.elements.mode.value;
  if (!model || !instruction || !Number.isInteger(rounds) || rounds < 1 || rounds > 48) { tell("请选择模型，填写指令及 1–48 的整数轮数。"); return; }
  const views = model.provider === "awomo" ? {
    include_front: $("include-front").checked, rotate_wrist: $("rotate-wrist").checked
  } : {};
  if (mode === "live") {
    const transfer = model.provider === "awomo"
      ? (model.label || model.id) + (views.include_front ? " 上传前视和腕部" : " 仅上传腕部") +
        (views.rotate_wrist ? "，腕部旋转 180°。" : "，腕部保持原方向。") +
        "仅按虚拟 Piper 右臂控制 FR3，左臂输出丢弃。跨本体映射尚需现场验证。" : "";
    const ok = await ask("执行模型动作", transfer + "机械臂可离开 Home 附近。标定触台高度只约束法兰中心，系统不会自动避障。请确认人员已离开机械臂和工具的运动范围，工位及线缆净空已核实，现场可操作急停。机械臂及夹爪将按模型输出动作。", "确认并执行");
    if (!ok || phaseActive() || pending) return;
  }
  await command("/api/start",{provider:model.provider,model:model.id,instruction,rounds,mode,clearance:mode==="live",...views});
});
form.addEventListener("change", controls);
async function refreshDesk() {
  if (!phaseActive() && !pending) {
    try {
      const d = await api("/api/desk", undefined, 11000);
      deskReady = d.issues.length === 0;
      $("desk").textContent = [d.mode, d.unlocked + "/7 轴解锁", "FCI " + d.fci,
        "末端电源 " + d.end_effector_power, ...d.issues].join(" · ");
    } catch (e) {
      deskReady = false;
      $("desk").textContent = "Desk 状态不可用 · " + e.message;
    }
    $("desk").classList.toggle("blocked", !deskReady);
    controls();
  }
  setTimeout(refreshDesk, 5000);
}
$("home").onclick = async () => {
  if (observing || pending || phaseActive()) return;
  observing = true;
  controls();
  try {
    const {measured} = await api("/api/observe", {}, 15000);
    const angle = (measured.max_home_error_rad * 180 / Math.PI).toFixed(2);
    const ok = await ask("复位到实验 Home",
      "当前最大关节偏差 " + angle + "°。请核实回程中连杆、空载夹爪、相机和线缆均有净空，且现场可操作急停。已在容差内时只做静止验收。",
      "确认复位");
    if (ok && !phaseActive() && deskReady) {
      await command("/api/home", {clearance:true, start_q:measured.q});
    }
  } catch(e) {
    tell("复位前读取失败 · " + e.message);
  } finally {
    observing = false;
    controls();
  }
};
$("stop").onclick = async () => {
  try { await api("/api/stop",{}); tell("已请求停止，等待机械臂反馈。"); await refresh(); }
  catch(e) { tell("停止请求失败 · " + e.message); }
};
$("observe").onclick = async () => {
  if (observing) return;
  observing = true;
  controls();
  try {
    const result = await api("/api/observe",{},20000);
    $("measured").textContent = printable(result.measured);
    tell("已读取真机状态。");
    await refresh();
  } catch(e) { tell("读取真机状态失败 · " + e.message); }
  finally { observing=false; controls(); }
};
$("reload").onclick = loadModels;
$("model").onchange = () => {
  $("include-front").checked = false;
  form.elements.mode.value = "preview";
  controls();
};
for (const id of ["rotate-wrist", "include-front"]) {
  $(id).onchange = () => { form.elements.mode.value = "preview"; controls(); };
}
$("wrist-detail").onclick = () => {
  const enabled = $("wrist-detail").getAttribute("aria-pressed") !== "true";
  $("wrist-detail").setAttribute("aria-pressed", String(enabled));
  $("wrist-detail").textContent = enabled ? "查看完整拼图" : "放大右腕";
  render(snapshot);
};
function imageSource(value) {
  if (typeof value !== "string") return "";
  if (/^data:image\/(png|jpeg|webp);base64,/i.test(value)) return value;
  if (value.startsWith("/frames/") && new URL(value,location.href).origin === location.origin) return value;
  return "";
}
function setImage(id, value, marker) {
  const im = $(id), src = imageSource(value);
  if (!src) {
    im.hidden = true;
    im.removeAttribute("src");
    delete im.dataset.marker;
    return;
  }
  if (im.getAttribute("src") !== src || im.dataset.marker !== marker) {
    im.dataset.marker = marker;
    im.hidden = true;
    im.onload = () => { im.hidden = false; };
    im.onerror = () => { im.hidden = true; };
    im.src = src;
  }
}
function textCell(tag, str) { const el = document.createElement(tag); el.textContent = str; return el; }
const fr3Channels = ["X (m)", "Y (m)", "Z (m)", "qx", "qy", "qz", "qw", "开度"];
const piperChannels = ["左", "右"].flatMap(side => [
  ...Array.from({length:6}, (_,i) => side + " J" + (i+1) + " (rad)"), side + "开口 (m)"
]);
let channels = fr3Channels;
function showActions(s) {
  const source = $("action-source");
  source.hidden = !s.raw_actions?.length;
  if (s.mapping_error) source.value = "piper";
  source.disabled = !!s.mapping_error;
  refreshActions(!source.hidden && source.value === "piper" ? s.raw_actions : s.actions || []);
}
$("action-source").onchange = () => showActions(snapshot);
function refreshActions(rows) {
  const key = JSON.stringify(rows);
  if (lastActionKey === key) return;
  lastActionKey = key;
  recentActions = rows;
  $("action-count").textContent = rows.length + " 步";
  const dst = $("action-table"), selector = $("plot-column");
  dst.replaceChildren();
  if (!rows.length) { dst.textContent = "等待模型输出"; $("chart").hidden = true; return; }
  const dims = rows[0].length;
  const next = dims === 14 ? piperChannels : fr3Channels;
  const which = next === channels ? selector.value : dims === 14 ? "7" : "0";
  channels = next;
  selector.replaceChildren(...Array.from({length:dims},(_,i) => opt(channels[i],i)));
  if (which && Number(which)<dims) selector.value = which;
  $("chart").hidden = false;
  draw();
  const t = document.createElement("table"), hr = t.createTHead().insertRow(), body=t.createTBody();
  hr.append(textCell("th","步"), ...Array.from({length:dims},(_,i)=>textCell("th",channels[i])));
  rows.forEach((row,i) => body.insertRow().append(textCell("th",i+1),...row.map(n=>textCell("td",number(n)))));
  dst.append(t);
}
function draw() {
  const cv = $("plot");
  const col = Number($("plot-column").value);
  const values = recentActions.map(row=>row[col]);
  if (!values.length || !values.every(Number.isFinite)) return;
  const w = Math.max(60,cv.clientWidth), h = Math.max(30,cv.clientHeight), dpr = Math.min(devicePixelRatio || 1,2);
  cv.width = Math.round(w*dpr);
  cv.height = Math.round(h*dpr);
  const ctx = cv.getContext("2d");
  ctx.scale(dpr,dpr);
  const lo = Math.min(...values), hi = Math.max(...values);
  $("plot-range").textContent = channels[col]+" 范围  "+number(lo)+" … "+number(hi);
  ctx.strokeStyle = "#d2ddd3"; ctx.lineWidth = 1;
  for(let j=0;j<3;j++) {const y=9+j*(h-18)/2;ctx.beginPath();ctx.moveTo(7,y);ctx.lineTo(w-7,y);ctx.stroke();}
  ctx.strokeStyle = "#15724f";ctx.lineWidth = 2;ctx.beginPath();
  values.forEach((v,i) => {
    const x=8+i*(w-16)/Math.max(1,values.length-1), y=hi===lo ? h/2 : 8+(hi-v)*(h-16)/(hi-lo);
    if(values.length===1) {ctx.fillStyle=ctx.strokeStyle;ctx.fillRect(x-2,y-2,4,4);}
    if(i===0) ctx.moveTo(x,y); else ctx.lineTo(x,y);
  }); ctx.stroke();
}
$("plot-column").onchange = draw;
window.addEventListener("resize",draw);
function render(s) {
  snapshot = s;
  const live = s.mode === "live";
  const total = s.actions?.length || 0;
  const summary = [];
  if (s.phase === "running" && s.stage) summary.push(s.stage);
  if (live && total) {
    summary.push("已派发 " + s.executed_steps + "/" + total);
    if (Number.isInteger(s.verified_steps)) summary.push("已验收 " + s.verified_steps + " 步");
    if (Number.isFinite(s.displacement_mm)) summary.push("本轮法兰净位移 " + s.displacement_mm.toFixed(2) + " mm");
    else if (s.executed_steps && s.phase === "error") summary.push("中断后位移未知");
  }
  note($("motion-feedback"), summary.join(" · "));
  let failure = s.error || "";
  if (failure.includes("Motion planner failed with error code -111")) {
    const step = live && s.executed_steps > s.verified_steps ? "第 " + s.round + " 轮第 " + s.executed_steps + " 步未验收。" : "";
    failure = step + "轨迹规划器无法同步各轴运动时间（-111），已中断。请先核对实际位置和 Desk 状态，系统不会自动重试。";
  } else if (failure.includes("Motion finished commanded") || failure.includes("motion_generator_velocity_discontinuity")
      || failure.includes("motion_generator_acceleration_discontinuity")) {
    failure = "运动中断，控制器报告轨迹未平稳结束或速度、加速度不连续。请检查机械臂反馈和 Desk 状态，勿直接重试。详细错误见运行记录。";
  }
  note($("task-error"), failure ? (s.phase === "stopped" ? "已停止 · " : "任务出错 · ") + failure
    : s.mapping_error ? "仅显示原始动作 · " + s.mapping_error : "");
  const home = s.home_result;
  note($("home-result"), home && s.phase === "completed"
    ? (home.moved ? "已回到 Home" : "已在 Home") + " · " + home.samples + " 次反馈 · 最大误差 " +
      home.max_joint_error_rad.toFixed(6) + " rad · 最大速度 " + home.max_speed_rad_s.toFixed(5) + " rad/s"
    : "");
  const active = !inactive.has(s.phase);
  if (ownedId != null && (s.id !== ownedId || !active)) ownedId = null;
  $("phase").textContent = phaseName[s.phase] || s.phase;
  $("turn").textContent = s.rounds ? (s.round || 0)+" / "+s.rounds : "—";
  $("executed").textContent = s.executed_steps ?? "—";
  const marker = String(s.id)+"/"+s.round;
  const mosaic = s.provider === "awomo" && !!s.model_image;
  const pair = document.querySelector(".images .pair");
  pair.classList.toggle("multiview", mosaic);
  $("wrist-detail").hidden = !mosaic;
  pair.classList.toggle("wrist-detail", mosaic && $("wrist-detail").getAttribute("aria-pressed") === "true");
  setImage("observed",s.model_image || s.observation?.image,marker);
  setImage("predicted",s.predicted_image,marker);
  $("input-caption").textContent = s.model_image ? "模型输入预览" : "本轮腕部帧";
  $("prediction-caption").textContent = s.predicted_image && Number.isFinite(s.prediction_offset_s)
    ? "模型预测图 · +" + s.prediction_offset_s + " 秒" : "模型预测图";
  const label = models.find(m => m.id === s.model && m.provider === s.provider)?.label || s.model;
  $("image-round").textContent = s.round ? (label ? label+" · " : "")+"第 "+s.round+" 轮" : "";
  let missing = "等待模型返回";
  if (s.prediction_status === "error") missing = "预测图解码失败";
  else if (s.actions?.length || s.raw_actions?.length) {
    missing = s.provider === "pokebot" ? "当前接口仅返回动作" : "本轮未返回预测图";
  }
  $("prediction-empty").textContent = missing;
  const state = s.observation?.state;
  $("state").textContent = state?.length === 14
    ? "左臂占位  " + printable(state.slice(0,7)) + "\n虚拟右臂  " + printable(state.slice(7))
    : state?.length ? printable(state) : "等待本轮观测";
  $("measured").textContent = s.measured && Object.keys(s.measured).length ? printable(s.measured) : "等待实测反馈";
  showActions(s);
  const events = [...(s.events || [])];
  if (s.error && events[events.length - 1] !== s.error) events.push(s.error);
  const eventKey = JSON.stringify(events);
  if (eventKey !== lastEventKey) {
    const list=$("events");
    const stick=list.scrollTop+list.clientHeight+10>=list.scrollHeight;
    list.replaceChildren(...(events.length ? events : ["暂无运行记录"]).map(event => textCell("li",printable(event))));
    if (stick) list.scrollTop=list.scrollHeight;
    lastEventKey=eventKey;
  }
  controls();
}
let polling;
function refresh() {
  if (polling) return polling;
  polling = (async () => {
    try {
      const state=await api("/api/status",undefined,4500);
      connected=true; $("connection").textContent="服务在线"; $("connection").classList.add("online"); render(state);
    } catch(e) {
      connected=false; $("connection").textContent="服务失联";$("connection").classList.remove("online");controls();
    } finally { polling=null; }
  })();
  return polling;
}
async function poll() { await refresh(); setTimeout(poll,750); }
async function heartbeat() {
  const id=ownedId;
  if (id != null && document.visibilityState==="visible") {
    try { await api("/api/heartbeat",{id},1800); }
    catch(e) { if (ownedId===id) tell("控制心跳异常 · "+e.message); }
  }
  setTimeout(heartbeat,500);
}
function cameraCount() {
  controls();
  $("camera-count").textContent = cams.filter(c => c.classList.contains("online")).length + " / 3 在线";
}
async function camera(el) {
  const img=el.querySelector("img"), empty=el.querySelector(".cam-empty");
  const abort=new AbortController(), timer=setTimeout(()=>abort.abort(),2600);
  let url;
  try {
    if(document.visibilityState!=="visible") throw new Error("后台暂停");
    const r=await fetch("/camera/"+el.dataset.role+".jpg",{cache:"no-store",signal:abort.signal});
    if(!r.ok || !(r.headers.get("Content-Type")||"").startsWith("image/")) throw new Error("暂无画面");
    const blob=await r.blob(); url=URL.createObjectURL(blob);
    const decoded=new Image(); decoded.src=url; await decoded.decode();
    const age = r.headers.get("X-Frame-Age-Ms");
    const label = el.querySelector("figcaption");
    label.dataset.roleName ||= label.textContent;
    label.textContent = label.dataset.roleName + " · " + decoded.naturalWidth + "×" + decoded.naturalHeight +
      (age ? " · " + age + " ms" : "");
    label.title = "采集到控制服务发送时的帧龄，单位毫秒";
    const old=img.getAttribute("src");
    img.src=url; url=null;img.hidden=false;empty.hidden=true;
    el.classList.add("online");
    if(old) URL.revokeObjectURL(old);
  } catch(e) {
    const old=img.getAttribute("src");
    img.hidden=true;img.removeAttribute("src");if(old)URL.revokeObjectURL(old);
    const label = el.querySelector("figcaption");
    if (label.dataset.roleName) label.textContent = label.dataset.roleName;
    el.classList.remove("online");
    empty.textContent = document.hidden ? "后台暂停" : el.dataset.role === "wrist"
      ? "腕部离线 · 请检查 USB 和 Webcam 模式" : "暂无实时画面";
    empty.hidden=false;
  } finally {
    if(url) URL.revokeObjectURL(url);
    clearTimeout(timer);cameraCount();setTimeout(()=>camera(el),el.classList.contains("online")?225:1200);
  }
}
const Speech = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!Speech) {
  $("dictate").disabled = true; $("speech-language").disabled = true;
  note($("speech-status"),"当前浏览器未提供语音识别，可用键盘输入。");
}
$("dictate").onclick = () => {
  const button = $("dictate"), language = $("speech-language"), field = $("instruction");
  const status = message => note($("speech-status"), message);
  if (stopDictation) {
    stopDictation();
    return;
  }
  const r = new Speech();
  const original = field.value;
  let finalText = "", stopTimer;
  stopDictation = stop;
  r.lang = language.value;
  r.continuous = false;
  r.interimResults = true;
  language.disabled = true;
  button.textContent = "结束录音";
  status("正在启用麦克风…");
  controls();

  function stop() {
    button.disabled = true;
    status("正在结束录音…");
    stopTimer = setTimeout(() => {
      finish("语音识别超时，请重试。");
      r.abort();
    }, 5000);
    try { r.stop(); } catch (error) { finish(error.message); }
  }

  function finish(error) {
    if (stopDictation !== stop) return;
    clearTimeout(stopTimer);
    stopDictation = null;
    language.disabled = button.disabled = false;
    button.textContent = "语音输入";
    controls();
    if (error) return status(error);
    if (!finalText) return status("没有识别到完整指令，请重试。");
    if (field.value !== original) return status("已保留手动编辑的内容，本次语音未写入。");
    const separator = /\S$/.test(original) && r.lang === "en-US" ? " " : "";
    const value = original + separator + finalText;
    if (value.length > field.maxLength) return status("指令过长，本次语音未写入。");
    field.value = value;
    field.scrollTop = field.scrollHeight;
    status("语音已写入，请核对指令。");
  }
  r.onstart = () => { if (stopDictation === stop) status("正在收听…"); };
  r.onresult = event => {
    if (stopDictation !== stop) return;
    // Single utterance: successive hypotheses replace each other, even if replayed.
    const result = event.results[event.results.length - 1];
    const text = result?.[0]?.transcript.trim() || "";
    finalText = result?.isFinal ? text : "";
    status(text ? "识别中 · " + text : "正在收听…");
  };
  r.onerror = event => finish("语音识别失败 · " + event.error);
  r.onend = () => finish();
  try { r.start(); } catch (error) { finish(error.message); }
};
loadModels(); refresh().then(refreshDesk); poll(); heartbeat(); cams.forEach(camera);
