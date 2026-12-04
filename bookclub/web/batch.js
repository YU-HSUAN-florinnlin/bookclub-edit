"use strict";
/* 1202-1（#327、#330）總覽「全部專案打包…」與「刪掉這集」。畫面照 報告/41-全部專案打包-畫面預覽（11 張）。
 * 後端 /api/batch/…（bookclub/server.py、handoff.py 的 BatchJob）。依賴 app.js 的 apiGet／apiPost／esc／render／cleanedAlert／shrinkStatus／
 * shrinkPutDesktop，ui.js 的 uiConfirm／uiAlert。畫面一律寫「雲端空間」、不寫「網頁」；成功訊息用工具自己的視窗。
 * 錯誤用短代碼（P05…），完整原文在打包資料夾的「打包紀錄.txt」，這個功能不用「請將錯誤訊息通知開發者。」 */

let bpPlan = null;           // 最近一次 /api/batch/plan 的結果
let bpLast = null;           // 最近一次做完的結果（再試一次、刪掉這集之後重畫完成視窗用）
let bpPollTimer = null;

// （純函式）位元組 → 「約 12 GB」那種：10 GB 以上取整數、以下一位小數、不到 0.1 GB 用 MB
function bpGB(n) {
  const b = Number(n || 0);
  if (b >= 1e10) return `${Math.round(b / 1e9)} GB`;
  if (b >= 1e8) return `${(b / 1e9).toFixed(1)} GB`;
  if (b > 0 && b < 5e5) return "不到 1 MB";
  return `${Math.round(b / 1e6)} MB`;
}

// （純函式）勾的這幾集要多少空間：每集 zip 的預估大小加總＋餘裕
function bpNeed(eps, checked, margin) {
  return eps.filter((e) => checked.has(e["路徑"])).reduce((a, e) => a + Number(e["大小"] || 0), Number(margin || 0));
}

// （純函式）沒打包的原因統計：「2 集分析還沒做完、1 集已交給夥伴」
function bpSkipLine(eps) {
  const un = eps.filter((e) => e["略過碼"] === "未分析完").length;
  const ho = eps.filter((e) => e["略過碼"] === "已交出去").length;
  const bits = [];
  if (un) bits.push(`${un} 集分析還沒做完`);
  if (ho) bits.push(`${ho} 集已交給夥伴`);
  return bits.length ? `${un + ho} 集不會打包：${bits.join("、")}。` : "";
}

// ---- 視窗外殼：照 ui.js 的 .rv-modal 樣式，自己管內容（勾選清單、進度條） ----
// x：右上角 ✕（打包中沒有）；esc：按 Esc 做什麼（null＝不理）
function bpOpen({ title, x = true, esc: onEsc = null }) {
  const dlg = document.createElement("dialog");
  dlg.className = "rv-modal ui-dialog bp-dialog";
  dlg.innerHTML = `<div class="rv-modal-head"><h2></h2>${x ? `<button type="button" class="ghost rv-modal-x" aria-label="關閉">✕</button>` : ""}</div>
    <div class="rv-modal-body"></div><div class="rv-modal-foot bp-foot"></div>`;
  dlg.querySelector("h2").textContent = title;
  const ctl = { dlg, body: dlg.querySelector(".rv-modal-body"), foot: dlg.querySelector(".bp-foot"), closed: false };
  ctl.close = () => {
    if (ctl.closed) return;
    ctl.closed = true;
    try { dlg.close(); } catch (e) { /* 已經關了 */ }
    dlg.remove();
  };
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); if (onEsc) onEsc(); });   // Esc：有指定才動作，不直接關
  const xb = dlg.querySelector(".rv-modal-x");
  if (xb) xb.addEventListener("click", () => { if (onEsc) onEsc(); });
  document.body.appendChild(dlg);
  dlg.showModal();
  return ctl;
}

function bpBtn(text, cls, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = cls;
  b.textContent = text;
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

function bpPara(text, cls) {
  const p = document.createElement("p");
  if (cls) p.className = cls;
  p.textContent = text;
  return p;
}

// ---------------------------------------------------------------------------
// 總覽小卡
// ---------------------------------------------------------------------------

function bpOverviewCardHtml() {
  return `<div class="card bp-card" id="bpCard"><h3 style="margin-top:0">全部專案打包</h3>
    <p class="muted" id="bpSummary">算一下這台的空間…</p>
    <button class="secondary" id="bpBtn" disabled>全部專案打包…</button></div>`;
}

async function bpBindOverview() {
  const btn = document.getElementById("bpBtn");
  if (!btn) return;
  btn.addEventListener("click", () => bpStart());
  try {
    const st = await apiGet("/api/batch/state");   // 頁面重新整理時打包還在跑：接回進度視窗
    const job = st["工作"];
    if (job && ["等待", "打包中"].includes(job["狀態"])) { bpProgress(job); }
  } catch (e) { /* 沒有就算了 */ }
  try {
    const s = await apiGet("/api/batch/summary");
    if (!document.body.contains(btn)) return;
    const line = document.getElementById("bpSummary");
    line.textContent = `共 ${s["集數"]} 集，這台大約佔 ${bpGB(s["大小"])}（預估）。打包到你選的地方之後，會清掉這台的影片與暫存，空出空間。`;
    btn.disabled = !s["集數"];
  } catch (e) {
    const line = document.getElementById("bpSummary");
    if (line) line.textContent = "打包到你選的地方之後，會清掉這台的影片與暫存，空出空間。";
    btn.disabled = false;
  }
}

// ---------------------------------------------------------------------------
// 確認視窗（第 2 張）與空間不夠（第 4 張）：同一種視窗、勾選清單附在裡面
// ---------------------------------------------------------------------------

async function bpStart() {
  if (document.querySelector("dialog.bp-dialog")) return;   // 連按兩下不開兩個視窗
  let plan;
  try { plan = await apiGet("/api/batch/plan"); } catch (e) { await uiAlert({ title: "還不能打包", message: e.message }); return; }
  if (plan["忙碌"]) { await uiAlert({ title: "還不能打包", message: plan["忙碌"] }); return; }
  bpPlan = plan;
  const todo = plan["集"].filter((e) => e["打包"]);
  if (!todo.length) { await uiAlert({ title: "沒有可以打包的集數", message: bpSkipLine(plan["集"]) || "每一集都已經打包過或已結案了。" }); return; }
  // st.space：空間不夠時的 {位置顯示, 剩下位元組}；st.loc：選好的位置；st.warn：位置不能用的紅字
  bpConfirm({ eps: todo, all: plan["集"], checked: new Set(todo.map((e) => e["路徑"])), space: null, loc: null, warn: null });
}

function bpConfirm(st) {
  const margin = bpPlan["餘裕位元組"];
  const full = !!st.space;
  const ctl = bpOpen({ title: full ? "空間不夠，還沒開始打包" : "全部專案打包", esc: () => ctl.close() });
  const body = ctl.body;
  const head = document.createElement("p");
  head.style.fontWeight = "700";
  const red = document.createElement("p");
  red.className = "rv-confirm-err";
  const info1 = bpPara("");
  const info2 = bpPara("");
  const list = document.createElement("div");
  list.className = "bp-list";
  const note = bpPara("", "muted");
  if (full) body.append(head, red, list, note);
  else body.append(head, info1, info2, list, note);
  if (st.warn) body.prepend(Object.assign(bpPara(st.warn), { className: "rv-confirm-err", role: "alert" }));

  const rows = st.eps;
  const label = (e) => `${e["名稱"]}`;
  list.innerHTML = `<label class="bp-row bp-all"><input type="checkbox" id="bp-all"> <b id="bp-all-t"></b></label>${rows.map((e, i) =>
    `<label class="bp-row"><input type="checkbox" class="bp-one" data-i="${i}"> <span>${esc(label(e))}</span><span class="muted">${esc(e["種類"] || "")}</span></label>`).join("")}`;
  const boxes = [...list.querySelectorAll(".bp-one")];
  const all = list.querySelector("#bp-all");
  const go = bpBtn("選存放位置…", "primary");
  const no = bpBtn("先不要", "ghost", () => ctl.close());
  ctl.foot.append(no, go);

  const refresh = () => {
    const n = st.checked.size;
    const need = bpNeed(st.eps, st.checked, margin);
    all.checked = n === rows.length;
    all.indeterminate = n > 0 && n < rows.length;
    list.querySelector("#bp-all-t").textContent = `全選（${rows.length} 集）`;
    boxes.forEach((b, i) => { b.checked = st.checked.has(rows[i]["路徑"]); });
    if (!full) {
      const withProd = rows.filter((e) => st.checked.has(e["路徑"]) && e["種類"] === "有成品").length;
      head.textContent = n ? `會打包 ${n} 集，需要約 ${bpGB(need)} 空間。` : "請至少勾一集。";
      info1.textContent = `${withProd} 集有成品影片、${n - withProd} 集只有紀錄。每集打包核對好之後，會清掉這台的影片與暫存（紀錄留著，要再看可以匯入交接包）。`;
      info2.textContent = `${bpSkipLine(st.all)}大約要 30–60 分鐘，期間請不要關工具。`;
      note.textContent = "不想打包的集數，把勾拿掉就好。";
      go.disabled = !n;
    } else {
      const free = st.space["剩下位元組"];
      const enough = need <= free;
      head.textContent = `選的位置（${st.space["位置顯示"]}）只剩 ${bpGB(free)}，這次需要約 ${bpGB(need)}，${enough ? "空間夠了。" : `還差 ${bpGB(need - free)}。`}`;
      red.textContent = enough ? "" : "請重選一個空間夠的位置，或在下面把要打包的集數勾少一點。";
      note.textContent = "勾選改變時，上面「需要約 … GB」會跟著更新。";
      go.textContent = enough && n ? "開始打包" : "重選位置…";
      go.disabled = !n;
      go.dataset.enough = enough && n ? "1" : "";
    }
  };
  all.addEventListener("change", () => { st.checked = all.checked ? new Set(rows.map((e) => e["路徑"])) : new Set(); refresh(); });
  boxes.forEach((b) => b.addEventListener("change", () => {
    const p = rows[Number(b.dataset.i)]["路徑"];
    if (b.checked) st.checked.add(p); else st.checked.delete(p);
    refresh();
  }));
  go.addEventListener("click", () => {
    ctl.close();
    if (full && go.dataset.enough) bpRun(st, st.loc);   // 空間夠了：用同一個位置直接開始
    else bpPickFolder(st);
  });
  refresh();
  go.focus();
}

// ---------------------------------------------------------------------------
// 選位置（第 3 張）：工具先跳自己的對話框，系統選資料夾視窗疊在上面；取消＝回勾選清單
// ---------------------------------------------------------------------------

async function bpPickFolder(st) {
  let gone = false;
  const back = () => { gone = true; ctl.close(); st.space = null; bpConfirm(st); };
  const ctl = bpOpen({ title: "選存放位置", esc: null });   // 系統視窗還開著，Esc 不關（關了也收不回系統視窗）
  ctl.body.append(Object.assign(bpPara("請在跳出的視窗裡，選要存放「全部專案打包」的位置。"), { style: "font-weight:700" }),
    bpPara("選好按「確定」就開始打包；按「取消」回到上一步的勾選清單。", "muted"));
  const typed = document.createElement("div");
  typed.hidden = true;
  ctl.body.appendChild(typed);
  ctl.foot.appendChild(bpBtn("回到勾選清單", "ghost", back));
  ctl.dlg.querySelector(".rv-modal-x").addEventListener("click", back);
  let r;
  try { r = await apiPost("/api/batch/pick-folder", {}, { quiet: true }); }
  catch (e) { if (!gone) { ctl.close(); await uiAlert({ title: "打不開選資料夾的視窗", message: e.message }); st.space = null; bpConfirm(st); } return; }
  if (gone) return;
  if (r["取消"]) { back(); return; }
  if (r["退回網頁"]) {   // 系統視窗叫不起來：打資料夾的完整路徑
    typed.hidden = false;
    typed.innerHTML = `<p class="muted">${esc(r["說明"] || "")}</p><input type="text" id="bp-path" size="44" placeholder="資料夾的完整路徑">`;
    const goBtn = bpBtn("用這個位置", "primary", () => { const v = typed.querySelector("#bp-path").value.trim(); ctl.close(); bpRun(st, v); });
    ctl.foot.appendChild(goBtn);
    return;
  }
  ctl.close();
  bpRun(st, r["路徑"]);
}

// 位置選好：開始。空間不夠 → 同一種視窗帶紅字；位置不能用（自己可以改正）→ 回勾選清單、紅字
async function bpRun(st, loc) {
  let r;
  try { r = await apiPost("/api/batch/start", { "路徑": loc, "集": [...st.checked] }, { quiet: true }); }
  catch (e) { st.space = null; st.warn = e.message; bpConfirm(st); return; }
  st.warn = null;
  if (r["空間不夠"]) { st.space = r["空間不夠"]; st.loc = loc; bpConfirm(st); return; }
  bpProgress(r["工作"]);
}

// ---------------------------------------------------------------------------
// 打包中（第 5 張）與停止確認（第 6 張）：沒有 ✕、Esc 不關，只有「停止」
// ---------------------------------------------------------------------------

function bpFileLine(pj) {
  if (!pj) return "";
  const s = pj["狀態"];
  if (s === "核對中") return "這一集：正在核對…";
  if (s === "清理中") return "這一集：正在清掉影片與暫存…";
  const what = { "成品影片": "成品影片", "生成聲音": "生成的聲音", "紀錄": "紀錄" }[pj["檔種"]] || "紀錄";
  return `這一集：正在存${what}（第 ${pj["第幾個"]} / ${pj["共幾個"]} 個檔）`;
}

function bpProgress(job0, retryPath) {
  clearTimeout(bpPollTimer);
  const old = document.querySelector("dialog.bp-progress");
  if (old) old.remove();
  const ctl = bpOpen({ title: "全部專案打包中", x: false, esc: null });
  ctl.dlg.classList.add("bp-progress");
  const head = bpPara("");
  head.style.fontWeight = "700";
  const fileLine = bpPara("", "muted");
  const bar = document.createElement("progress");
  bar.max = 100;
  bar.value = 0;
  bar.className = "bp-bar";
  const total = bpPara("", "muted");
  const warn = bpPara("");
  warn.className = "rv-warnline";
  warn.hidden = true;
  ctl.body.append(head, fileLine, bar, total, warn);
  const stop = bpBtn("停止", "ghost");
  ctl.foot.appendChild(stop);
  stop.addEventListener("click", async () => {
    stop.disabled = true;
    const done = (await apiGet("/api/batch/state").catch(() => ({})))["工作"] || job0;
    const ok = await uiConfirm({ title: "要停止全部專案打包嗎？", ok: "停止", cancel: "繼續打包",
      boldFirst: true,   // 畫面第 6 張：第一句粗體
      message: `已經打包好的 ${done["已完成"] || 0} 集會留著，也已經清掉了。\n正在打包的「${done["集名"] || ""}」會停下來，這一集不會清掉，跟按之前一樣。之後再按「全部專案打包…」，會從還沒打包的集數接著做。` });
    if (!ok) { stop.disabled = false; return; }
    try { await apiPost("/api/batch/cancel", {}, { quiet: true }); stop.textContent = "正在停止…"; }
    catch (e) { stop.disabled = false; }   // 剛好做完了：下一輪輪詢會換成完成視窗
  });
  const tick = async () => {
    let job;
    try { job = (await apiGet("/api/batch/state"))["工作"]; } catch (e) { bpPollTimer = setTimeout(tick, 1500); return; }
    if (!job) { ctl.close(); return; }
    if (["等待", "打包中"].includes(job["狀態"])) {
      head.textContent = `正在打包第 ${Math.max(job["第幾集"], 1)} / ${job["共幾集"]} 集：${job["集名"] || ""}`;
      const pj = job["這一集"];
      fileLine.textContent = bpFileLine(pj);
      bar.max = Math.max(Number((pj || {})["共位元組"] || 0), 1);
      bar.value = Number((pj || {})["已存位元組"] || 0);   // 每換一集從 0 重新跑
      total.textContent = `已完成 ${job["已完成"]} 集、跳過 ${job["跳過"] || 0} 集。存到 ${job["資料夾"] || job["位置顯示"] || ""}\n請不要關掉工具；做完會自動跳出結果。`;
      total.style.whiteSpace = "pre-line";
      if (job["提醒"]) { warn.hidden = false; warn.textContent = job["提醒"]; }
      bpPollTimer = setTimeout(tick, 600);
      return;
    }
    ctl.close();
    bpFinish(job, retryPath);
  };
  tick();
}

// ---------------------------------------------------------------------------
// 完成視窗（第 7 張）、再試還是失敗（第 8 張）
// ---------------------------------------------------------------------------

async function bpFinish(job, retryPath) {
  if (job["狀態"] === "失敗") {
    await uiAlert({ title: "全部專案打包沒有做完", ok: "知道了",
      message: `已經打包好的集數會留著。\n請把這個畫面截圖傳給開發者。\n錯誤代碼 ${job["代碼"] || "P08"}　詳細紀錄在打包資料夾的「打包紀錄.txt」` });
  }
  let kind = (bpPlan || {})["系統"];
  if (!kind) { try { kind = (await apiGet("/api/batch/state"))["系統"]; } catch (e) { kind = null; } }   // 小 1：重新整理後 bpPlan 是 null
  bpLast = { job, kind: kind || "mac" };
  if (retryPath) {   // 「再試一次」那一集還是沒存好：三行小視窗，關掉之後回完成視窗
    const bad = ((job["結果"] || {})["沒存好"] || []).find((x) => x["路徑"] === retryPath);
    if (bad) {
      await uiAlert({ title: `${bad["名稱"]} 還是存不進去`, ok: "知道了",
        message: `這一集還在，沒有刪掉。\n請把這個畫面截圖傳給開發者。\n錯誤代碼 ${bad["代碼"]}　詳細紀錄在打包資料夾的「打包紀錄.txt」` });
    }
  }
  bpDone();
  if (typeof render === "function") render();
}

// 沒存好那一集的黃框說明（純函式）：照錯誤代碼寫，不一律說「D 槽沒接好」。P05 用後端照實際原因寫好的那一句（存放位置不能寫，或這一集有檔讀不到）
function bpFailLine(x) {
  const code = x["代碼"];
  const tail = "這一集還在，沒有刪掉。";
  if (code === "P04") return `存的地方空間不夠，清出空間或換個位置再試。${tail}`;
  if (code === "P05") return `${x["訊息"] || "寫檔沒有成功。"}${tail}`;
  if (code === "P07") return "打包檔存好了，但這一集還沒清掉，影片都還在。";
  if (code === "P06") return `存好之後核對不對，換個位置再試。${tail}`;
  if (code === "P03") return `打包的時候這一集的檔案又變了，等它做完再試一次。${tail}`;
  if (code === "P09") return `上次清到一半，有些成品或聲音檔放不回原位，先不打包。${tail}`;
  if (code === "P01" || code === "P02") return `${x["說明"] || "這一集的資料不齊"}。${tail}`;
  return `發生沒想到的錯誤。${tail}`;
}

async function bpDone() {
  const job = bpLast && bpLast.job;
  if (!job || !job["結果"]) return;
  const res = job["結果"];
  const info = typeof shrinkStatus === "function" ? await shrinkStatus() : null;
  const stopped = job["狀態"] === "停止";
  const ctl = bpOpen({ title: stopped ? "全部專案打包已停止" : "全部專案打包好了", esc: () => ctl.close() });
  const where = bpLast.kind === "wsl" ? "Ubuntu 裡" : "工具資料夾裡";
  const saved = res["省下位元組"];
  ctl.body.append(Object.assign(bpPara(`存好 ${res["存好"].length} 集${saved > 0 ? `，${where}空出 ${bpGB(saved)}` : ""}。`), { style: "font-weight:700" }));
  if (res["存好"].length) {
    ctl.body.append(bpPara(`打包檔在 ${job["資料夾"] || job["位置顯示"] || ""}，每集一個 zip。要再看哪一集，在總覽按「匯入交接包…」並選原片。`));
  }
  if (job["提醒"]) ctl.body.append(Object.assign(bpPara(job["提醒"]), { className: "rv-warnline" }));
  if (res["沒存好"].length) {
    ctl.body.append(Object.assign(bpPara(`${res["沒存好"].length} 集沒存好`), { style: "font-weight:700;margin-top:10px" }));
    res["沒存好"].forEach((x) => {
      const box = document.createElement("div");
      box.className = "bp-warnbox";
      const txt = document.createElement("div");
      txt.append(Object.assign(document.createElement("div"), { textContent: x["名稱"] }),
        Object.assign(bpPara(bpFailLine(x), "muted"), { style: "margin:2px 0" }),
        Object.assign(bpPara(`錯誤代碼 ${x["代碼"]}`, "muted"), { style: "font-size:12px;margin:0" }));
      const retry = bpBtn("再試一次", "ghost", () => bpRetry(ctl, x));
      box.append(txt, retry);
      ctl.body.append(box);
    });
  }
  if (res["沒打包"].length) {
    ctl.body.append(Object.assign(bpPara(`沒有打包的 ${res["沒打包"].length} 集`), { style: "font-weight:700;margin-top:10px" }));
    res["沒打包"].forEach((x) => {
      const row = document.createElement("div");
      row.className = "bp-skiprow";
      const t = document.createElement("span");
      t.textContent = `${x["名稱"]}　`;
      t.append(Object.assign(document.createElement("span"), { className: "muted", textContent: x["原因"] }));
      row.append(t);
      if (x["可刪"]) row.append(bpBtn("刪掉這集", "ghost", () => { ctl.close(); bpDelete(x, () => bpDone()); }));
      ctl.body.append(row);
    });
  }
  if (saved > 0 && info && info["顯示"]) {   // 縮小虛擬硬碟的提醒：跟清完的視窗（cleanedAlert）同一段話
    ctl.body.append(bpPara(info["提醒"]));
    if (!info["已放到桌面"]) {
      ctl.body.append(bpPara("桌面還沒有這個檔，可以先按「放到桌面」放一份。", "muted"));
      ctl.foot.appendChild(bpBtn("放到桌面", "ghost", async () => { await shrinkPutDesktop(); }));
    }
  }
  if (job["資料夾"] && res["存好"].length + res["沒存好"].length) {
    ctl.foot.appendChild(bpBtn("打開資料夾", "ghost", async () => {
      try { await apiPost("/api/batch/reveal", {}, { quiet: true }); } catch (e) { await uiAlert({ title: "打不開資料夾", message: e.message }); }
    }));
  }
  ctl.foot.appendChild(bpBtn("好", "primary", () => ctl.close()));
  ctl.dlg.querySelector(".rv-modal-foot .primary").focus();
}

// 再試一次：只補這一集（同一個打包資料夾）
async function bpRetry(ctl, x) {
  let r;
  try { r = await apiPost("/api/batch/start", { "集": [x["路徑"]], "重試": true }, { quiet: true }); }
  catch (e) { await uiAlert({ title: "還不能再試", message: e.message }); return; }
  ctl.close();
  bpProgress(r["工作"], x["路徑"]);
}

// ---------------------------------------------------------------------------
// 刪掉這集（第 9、10 張）：完成視窗與總覽那一列都用這個
// ---------------------------------------------------------------------------

async function bpDelete(x, after) {
  const ok = await uiConfirm({ title: `刪掉「${x["名稱"]}」？`, ok: "刪掉這集", cancel: "先留著", focusCancel: true,
    message: `這一集還沒分析完，刪掉可以空出約 ${bpGB(x["大小"])}。\n之後要做，重新選原片再分析一次就好。` });
  if (!ok) { if (after) after(); return; }
  let r;
  try { r = await apiPost("/api/batch/delete-unfinished", { "路徑": x["路徑"] }, { quiet: true }); }
  catch (e) {
    await uiAlert({ title: "還不能刪掉這集", message: e.message });
    if (after) after();
    return;
  }
  if (bpLast && bpLast.job && bpLast.job["結果"]) {
    bpLast.job["結果"]["沒打包"] = bpLast.job["結果"]["沒打包"].filter((y) => y["路徑"] !== x["路徑"]);
  }
  await cleanedAlert("刪掉了", `已刪掉「${x["名稱"]}」，空出 ${bpGB(r["省下位元組"])}。`);
  if (after) after();
  else if (typeof render === "function") render();
}
