"use strict";
/* 1202-1（#327、#330）總覽「全部專案打包…」與「刪掉這集」。畫面照 報告/41-全部專案打包-畫面預覽（11 張）。
 * 後端 /api/batch/…（bookclub/server.py、handoff.py 的 BatchJob）。依賴 app.js 的 apiGet／apiPost／esc／render／cleanedAlert／shrinkStatus／
 * shrinkPutDesktop，ui.js 的 uiConfirm／uiAlert。畫面一律寫「雲端空間」、不寫「網頁」；成功訊息用工具自己的視窗。
 * 錯誤用短代碼（P05…），完整原文在打包資料夾的「打包紀錄.txt」，這個功能不用「請將錯誤訊息通知開發者。」 */

let bpPlan = null;           // 最近一次 /api/batch/plan 的結果
let bpLast = null;           // 最近一次做完的結果（再試一次、刪掉這集之後重畫完成視窗用）
let bpPollTimer = null;
let bpStop = null;           // 開著的「要停止嗎」確認視窗 {ctl, update}
function bpCloseStop() { if (bpStop) { bpStop.ctl.close(); bpStop = null; } }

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

// （純函式）這次不會打包的集數，一集一行（12/5 #3）：「第 14 堂已交給夥伴，這次不打包」；沒有就是空字串（整句不出現）。已移出、已結案的不列
function bpSkipLine(eps) {
  const why = { "未分析完": "分析還沒做完", "已交出去": "已交給夥伴" };
  return eps.filter((e) => why[e["略過碼"]]).map((e) => `• ${e["名稱"]}：${why[e["略過碼"]]}，這次不打包`).join("\n");   // 12/8 宇軒：項目符號＋冒號
}

// （純函式）停止確認視窗的兩段字（12/5 #6）：N 跟著打包進度更新
function bpStopText(job) {
  const j = job || {};
  const n = Number(j["已完成"] || 0);
  return [n ? `已經打包好的 ${n} 集會留著，也已經清掉了。` : "",   // 12/8 宇軒：0 集時不顯示這句
    "正在打包的影片專案不會清掉，之後再按「全部專案打包…」，會從還沒打包的集數接著做。"];   // 12/8 宇軒：精簡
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
  const info2 = document.createElement("div");   // 12/8：裡面放項目清單（ul）＋一段字，不能用 <p>
  const list = document.createElement("div");
  list.className = "bp-list";
  const note = bpPara("", "muted");
  if (full) body.append(head, red, list, note);
  else body.append(head, info1, info2, list, note);
  if (st.warn) body.prepend(Object.assign(bpPara(st.warn), { className: "rv-confirm-err", role: "alert" }));

  const rows = st.eps;
  const skipLines = bpSkipLine(st.all);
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
      info2.replaceChildren(uiParas(`${skipLines}${skipLines ? "\n" : ""}大約要 30–60 分鐘，期間請不要關工具。`));   // 「• 」開頭的變成項目清單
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
    if (full && go.dataset.enough) { ctl.close(); bpRun(st, st.loc); }   // 空間夠了：用同一個位置直接開始
    else bpPickFolder(st, ctl, go);
  });
  refresh();
  go.focus();
}

// ---------------------------------------------------------------------------
// 選位置（第 3 張）：工具先跳自己的對話框，系統選資料夾視窗疊在上面；取消＝回勾選清單
// ---------------------------------------------------------------------------

// 12/5 #5：確認視窗留著，「選存放位置…」按鈕灰掉、改成「正在開啟選資料夾視窗…」（系統視窗要 2–3 秒才跳出來）；選完、取消、出錯都還原，勾選保留
// 勾選框一起鎖住（勾一下會把按鈕重新打開）；「先不要」、✕、Esc 照樣能按：系統視窗叫不出來或卡住時的出路，關掉之後才選好的位置不算
async function bpPickFolder(st, ctl, go) {
  let r;
  const lock = [go, ...ctl.body.querySelectorAll("input")];
  try { r = await uiBusyPick(lock, "正在開啟選資料夾視窗…", () => apiPost("/api/batch/pick-folder", {}, { quiet: true })); }
  catch (e) { if (!ctl.closed) await uiAlert({ title: "打不開選資料夾的視窗", message: e.message }); return; }
  if (ctl.closed || r["取消"]) return;   // 取消（或視窗已被關掉）：回到原狀
  ctl.close();
  if (r["退回網頁"]) { bpTyped(st, r["說明"]); return; }
  bpRun(st, r["路徑"]);
}

// 系統視窗叫不起來：打資料夾的完整路徑
function bpTyped(st, why) {
  const ctl = bpOpen({ title: "選存放位置", esc: () => { ctl.close(); bpConfirm(st); } });
  ctl.body.append(bpPara(why || "系統的選資料夾視窗叫不起來，請打資料夾的完整路徑。", "muted"));
  const input = document.createElement("input");
  input.type = "text";
  input.size = 44;
  input.placeholder = "資料夾的完整路徑";
  ctl.body.append(input);
  ctl.foot.append(bpBtn("回到勾選清單", "ghost", () => { ctl.close(); bpConfirm(st); }),
    bpBtn("用這個位置", "primary", () => { const v = input.value.trim(); ctl.close(); bpRun(st, v); }));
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
  let latest = job0;   // 最近一次輪詢到的進度（停止確認視窗用）
  stop.addEventListener("click", () => {
    if (bpStop) return;
    stop.disabled = true;
    // 12/5 #6：確認視窗開著時，批次還在背景跑：「已經打包好的 N 集」跟著輪詢更新；批次自己做完了就關掉它，直接顯示完成視窗（tick 處理）
    const c = bpOpen({ title: "要停止全部專案打包嗎？", esc: () => keepGoing() });   // ✕、Esc＝繼續打包
    const p1 = bpPara("");
    p1.style.fontWeight = "700";
    const p2 = bpPara("");
    c.body.append(p1, p2);
    const update = (j) => { const t = bpStopText(j); p1.textContent = t[0]; p1.hidden = !t[0]; p2.textContent = t[1]; };
    update(latest);
    bpStop = { ctl: c, update };
    const closeAsk = () => { bpStop = null; c.close(); };
    const keepGoing = () => { closeAsk(); stop.disabled = false; };
    const keep = bpBtn("繼續打包", "ghost", keepGoing);
    const yes = bpBtn("停止", "primary", async () => {
      closeAsk();
      try { await apiPost("/api/batch/cancel", {}, { quiet: true }); stop.textContent = "正在停止…"; }
      catch (e) { stop.disabled = false; }   // 剛好做完了：下一輪輪詢會換成完成視窗
    });
    c.foot.append(keep, yes);
    keep.focus();
  });
  const tick = async () => {
    let job;
    try { job = (await apiGet("/api/batch/state"))["工作"]; } catch (e) { bpPollTimer = setTimeout(tick, 1500); return; }
    if (!job) { bpCloseStop(); ctl.close(); return; }
    if (["等待", "打包中"].includes(job["狀態"])) {
      latest = job;
      if (bpStop) bpStop.update(job);
      head.textContent = `正在打包第 ${Math.max(job["第幾集"], 1)} / ${job["共幾集"]} 集：${job["集名"] || ""}`;
      const pj = job["這一集"];
      fileLine.textContent = bpFileLine(pj);
      bar.max = Math.max(Number((pj || {})["共位元組"] || 0), 1);
      bar.value = Number((pj || {})["已存位元組"] || 0);   // 每換一集從 0 重新跑
      total.textContent = `已完成 ${job["這次已完成"]}／${job["共幾集"]} 集。\n存到 ${job["資料夾"] || job["位置顯示"] || ""}\n請不要關掉工具；做完會自動跳出結果。`;   // 12/8 宇軒：不寫「跳過 N 集」（跟停止視窗的數字對不起來）
      total.style.whiteSpace = "pre-line";
      if (job["提醒"]) { warn.hidden = false; warn.textContent = job["提醒"]; }
      bpPollTimer = setTimeout(tick, 600);
      return;
    }
    bpCloseStop();   // 確認視窗開著時批次自己做完了：收掉它，換成完成視窗
    ctl.close();
    bpFinish(job, retryPath);
  };
  tick();
}

// ---------------------------------------------------------------------------
// 完成視窗（第 7 張）、再試還是失敗（第 8 張）
// ---------------------------------------------------------------------------

// 失敗小視窗（12/5 #4）：白話一句＋錯誤代碼＋請連同「打包紀錄.txt」一起傳；只有「知道了」一個主要動作，有打包資料夾才多一顆「打開資料夾」
function bpErrBox(title, lines, hasFolder) {
  return new Promise((resolve) => {
    const ctl = bpOpen({ title, x: false, esc: () => { ctl.close(); resolve(); } });
    lines.forEach((t) => ctl.body.append(bpPara(t)));
    if (hasFolder) {
      ctl.foot.appendChild(bpBtn("打開資料夾", "ghost", async () => {
        try { await apiPost("/api/batch/reveal", {}, { quiet: true }); } catch (e) { await uiAlert({ title: "打不開資料夾", message: e.message }); }
      }));
    }
    const ok = bpBtn("知道了", "primary", () => { ctl.close(); resolve(); });
    ctl.foot.appendChild(ok);
    ok.focus();
  });
}
// 打包資料夾還沒建起來就失敗：沒有紀錄檔可傳，只請他截圖
function bpSendLine(hasFolder) {
  return hasFolder ? "請把這個畫面截圖，連同打包資料夾裡的「打包紀錄.txt」一起傳給開發者。" : "請把這個畫面截圖傳給開發者。";
}

async function bpFinish(job, retryPath) {
  if (job["狀態"] === "失敗") {
    await bpErrBox("全部專案打包沒有做完",
      ["已經打包好的集數會留著。", bpSendLine(job["資料夾"]), `錯誤代碼 ${job["代碼"] || "P08"}`], !!job["資料夾"]);
  }
  let kind = (bpPlan || {})["系統"];
  if (!kind) { try { kind = (await apiGet("/api/batch/state"))["系統"]; } catch (e) { kind = null; } }   // 小 1：重新整理後 bpPlan 是 null
  bpLast = { job, kind: kind || "mac" };
  if (retryPath) {   // 「再試一次」那一集還是沒存好：小視窗，關掉之後回完成視窗
    const bad = ((job["結果"] || {})["沒存好"] || []).find((x) => x["路徑"] === retryPath);
    if (bad) {
      await bpErrBox(`${bad["名稱"]} 還是存不進去`,
        ["這一集還在，沒有刪掉。", bpSendLine(job["資料夾"]), `錯誤代碼 ${bad["代碼"]}`], !!job["資料夾"]);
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
  // 12/8 宇軒：停下來時講還有幾集沒打包、再按會接著做（原本只寫存好幾集，跟下面「不打包的 N 集」對不起來）；數字由後端算好，前端不自己減
  const left = stopped ? Number(job["還沒打包"] || 0) : 0;
  ctl.body.append(Object.assign(bpPara(`存好 ${res["存好"].length} 集${saved > 0 ? `，${where}空出 ${bpGB(saved)}` : ""}${left ? `，還有 ${left} 集沒打包` : ""}。`), { style: "font-weight:700" }));
  if (left) ctl.body.append(bpPara("之後再按「全部專案打包…」，會從還沒打包的集數接著做。"));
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
    ctl.body.append(Object.assign(bpPara(`這次不打包的 ${res["沒打包"].length} 集`), { style: "font-weight:700;margin-top:10px" }));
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
