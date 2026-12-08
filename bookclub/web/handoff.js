"use strict";
/* 33 號設計（#257–#260）接力交接：第 3 步、第 5 步的「交接打包…」「匯入交接包…」，總覽的「匯入交接包…」。
 * 1202-1（#329）：交接打包前先跳確認視窗，核對過直接清掉影片與暫存（已移出＋已交出去）；舊的「清掉（建議）」「清掉這集」拿掉。
 * 後端 /api/handoff/…（bookclub/server.py、handoff.py）。依賴 app.js 的 apiGet／apiPost／esc／render，fileio.js 的 clGB，ui.js 的 uiConfirm／uiAlert（成功訊息一律用彈出視窗，不用浮動通知；宇軒 10-23）。
 * 畫面一律寫「雲端空間」。 */

const HO_HINT = {
  "第3步": "看完卡片、要交給夥伴做第 4、5 步時，按「交接打包…」存成 zip，再自己放上雲端空間（打包好之後會清掉這台的影片與暫存）。夥伴交回來的包，在第 5 步或總覽按「匯入交接包…」。",
  "第5步": "檢查、修改到接近完成，要交回老師時按「交接打包…」（不用先輸出成品；打包好之後會清掉這台的影片與暫存）。收到對方的交接包，按「匯入交接包…」。",
};
let hoPollTimer = null;
let hoWatch = null;          // 這一頁按了哪一段的交接打包（做完要跳「已存好」視窗）

// 錯誤視窗改用 ui.js 共用的 uiErrorAlert
function hoErrAlert(title, message, where) { return uiErrorAlert({ title, message, where }); }

// 宇軒 10-23：使用者自己可以改正的錯誤（選錯原片、選錯檔、打錯位置⋯）留在原處紅字；意外的錯誤（伺服器回 `意外`：
// zip 壞掉、寫檔失敗、空間不夠、程式出錯⋯）才跳錯誤視窗。e 是 apiPost 丟出來的錯誤
function hoUnexpected(e) { return !!(e && e.data && e.data["意外"]); }

function hoSize(n) { return typeof clGB === "function" ? clGB(n) : `${Math.round(Number(n || 0) / 1e6)} MB`; }

// 交接打包那一行的狀態（純函式）
function hoPackLine(job) {
  if (!job) return { running: false, text: "", kind: "" };
  const s = job["狀態"];
  if (s === "等待" || s === "存檔中") return { running: true, text: `正在打包…（第 ${job["第幾個"]}／${job["共幾個"]} 個檔）`, kind: "" };
  if (s === "核對中") return { running: true, text: "正在核對…", kind: "" };
  if (s === "清理中") return { running: true, text: "正在清掉影片與暫存…", kind: "" };
  if (s === "已存好") return { running: false, text: job["說明"] || "已存好。", kind: "done" };
  if (s === "停止") return { running: false, text: job["錯誤"] || "停下來了。", kind: "" };
  return { running: false, text: job["錯誤"] || "沒有存好", kind: "error", label: job["存好了"] ? "存好了，還沒清掉" : "沒有存好" };
}

async function hoBoxInit(el, stage) {
  if (!el) return;
  let d;
  try { d = await apiGet("/api/handoff/state"); } catch (e) { return; }
  if (!document.body.contains(el)) return;
  const job = d["打包"] && d["打包"]["哪一段"] === stage ? d["打包"] : null;
  const line = hoPackLine(job);
  const why = (d["可以打包"] || {})[stage];
  const gone = d["已交出去"] ? `<p class="muted">這一集已經交出去了（${esc(String(d["已交出去"]).slice(5, 10))}）。要再看，請到總覽按「匯入交接包」並選原片。</p>` : "";
  el.hidden = false;
  // 1025-3 #294：第 5 步的交接黃框收進右上「⋯」選單（finalcheck.js）——標題與說明拿掉，「交接打包…」「匯入交接包…」按鈕藏起來由選單轉按
  // （藏起來的按鈕仍在這裡，狀態、停止、訊息、手打路徑照舊）；說明與「現在不能打包」的原因改在選單項目下
  const cp = stage === "第5步";
  const hid = cp ? " hidden" : "";
  el.classList.toggle("ho-compact", cp);
  el.innerHTML = `${cp ? "" : `<h3>交接</h3>
    <p class="hint">${esc(HO_HINT[stage])}</p>`}${gone}
    <div class="fo-row">
      ${line.running ? `<button class="secondary" id="ho-stop">停止</button>`
        : `<button class="secondary" id="ho-pack" ${why ? "disabled" : ""}${hid}${cp && why ? ` data-why="${esc(why)}"` : ""}>交接打包…</button>`}
      <button class="ghost" id="ho-imp" ${line.running ? "disabled" : ""}${hid}>匯入交接包…</button>
      ${why && !line.running && !cp ? `<span class="muted">${esc(why)}</span>` : ""}
      <span id="ho-msg" role="status">${line.text ? (line.kind ? `<span class="badge ${line.kind}">${line.kind === "done" ? "已存好" : line.label || "沒有存好"}</span> ` : "") + esc(line.text) : ""}</span>
    </div>
    <div id="ho-typed" hidden><p class="hint" id="ho-typed-why"></p>
      <input type="text" id="ho-path" size="50" placeholder="資料夾的完整路徑">
      <button class="secondary" id="ho-typed-go">開始打包</button> <button class="ghost" id="ho-typed-no">不打包了</button></div>`;
  const msg = el.querySelector("#ho-msg");
  const start = async (path) => {
    try { await apiPost("/api/handoff/pack", { "段": stage, "路徑": path }, { quiet: true }); }
    catch (e) {
      msg.innerHTML = `<span class="badge error">沒有開始</span> ${esc(e.message)}`;
      if (hoUnexpected(e)) hoErrAlert("交接打包沒有開始", e.message, `第 ${stage === "第5步" ? 5 : 3} 步・交接打包`);
      return;
    }
    hoWatch = stage;
    hoBoxInit(el, stage);
  };
  const typed = (txt) => {
    el.querySelector("#ho-typed").hidden = false;
    el.querySelector("#ho-typed-why").textContent = txt || "打要存交接包的資料夾路徑：";
    el.querySelector("#ho-typed-go").onclick = () => start(el.querySelector("#ho-path").value);
    el.querySelector("#ho-typed-no").onclick = () => { el.querySelector("#ho-typed").hidden = true; };
  };
  const pack = el.querySelector("#ho-pack");
  if (pack) pack.addEventListener("click", async () => {
    // 1202-1 #329（畫面預覽第 11 張）：先講會清掉，再選位置；打包前講、不是做完才問。12/5 #1：只留粗體一句＋兩條，第 3、5 步同一個視窗
    // 12/8 驗收：「正在開啟選資料夾視窗…」不寫在交接區那一行，改跟全部專案打包一樣——確認視窗留著、寫在按鈕上（batch.js 的 bpOpen）
    if (document.querySelector("dialog.ho-pack-dialog")) return;   // 連按兩下不開兩個視窗
    const ctl = bpOpen({ title: "交接打包", esc: () => ctl.close() });
    ctl.dlg.classList.add("ho-pack-dialog");
    ctl.body.appendChild(uiParas("打包好之後，會清掉這台的影片與暫存。\n• 判斷紀錄會留著\n• 半成品都會放入打包檔中"));
    const p0 = ctl.body.querySelector("p");
    if (p0) p0.style.fontWeight = "700";
    const at = location.hash;
    const choose = async () => {
      if (!d["系統視窗"]) { ctl.close(); typed("系統的選資料夾視窗關掉了，打要存交接包的資料夾路徑："); return; }
      let r;
      try {   // 12/5 #5：系統的選資料夾視窗要 2–3 秒才跳出來，這段時間按鈕灰掉、改字；選完、取消、出錯都還原。「先不要」、✕、Esc 照樣能按
        r = await uiBusyPick([go], "正在開啟選資料夾視窗…", () => apiPost("/api/handoff/pick-folder", {}, { quiet: true }));
      } catch (e) {
        if (ctl.closed) return;
        ctl.close();
        msg.innerHTML = `<span class="badge error">打不開選資料夾視窗</span> ${esc(e.message)}`;
        return;
      }
      // 按取消：留在這個視窗；視窗已被關掉、或等視窗時已經離開這一頁：什麼都不動（打包會清檔，不能在別頁偷偷開始）
      if (ctl.closed || r["取消"]) return;
      ctl.close();
      if (location.hash !== at) return;
      if (r["退回網頁"]) { typed(r["說明"]); return; }
      start(r["路徑"]);
    };
    const go = bpBtn("選存放位置…", "primary", choose);
    ctl.foot.append(bpBtn("先不要", "ghost", () => ctl.close()), go);
    go.focus();
  });
  const stop = el.querySelector("#ho-stop");
  if (stop) stop.addEventListener("click", async () => {
    try { await apiPost("/api/handoff/cancel", {}, { quiet: true }); } catch (e) { /* 已經做完了 */ }
    hoBoxInit(el, stage);
  });
  el.querySelector("#ho-imp").addEventListener("click", () => hoOpenImport());
  clearTimeout(hoPollTimer);
  if (line.running) hoPollTimer = setTimeout(() => { if (document.body.contains(el)) hoBoxInit(el, stage); }, 1000);
  else if (hoWatch === stage && job && job["狀態"] === "已存好") {
    hoWatch = null;
    // 宇軒 10-23：成功訊息一律彈出視窗。1202-1：核對過已經直接清掉了（目前這一集也已拿掉）→ 說存好、空出多少，回總覽
    const saved = job["說明"] || "交接包已存好。";
    await cleanedAlert("交接包已存好", `${saved}\n已清掉這台這一集的影片與暫存，空出 ${hoSize(job["省下位元組"])}。`);   // #290：Windows 上多提醒還給 C 槽
    location.hash = "#overview";
    if (typeof render === "function") render();
  } else if (hoWatch === stage && job) {
    hoWatch = null;
    if (job["狀態"] === "失敗" && job["意外"]) {
      // 1202-1：只有意外的錯誤才跳視窗（用短代碼，不再叫人通知開發者；完整原文在伺服器紀錄）；自己能改正的錯誤紅字留在原處
      const saved = !!job["存好了"];   // 打包檔真的在、只是這台還沒清掉（不看代碼：P07 也可能發生在打包開始之前）
      uiAlert({ title: saved ? "交接包存好了，但這台還沒清掉" : "交接包沒有存好", ok: "知道了",
        message: `${saved ? "這一集的影片都還在。" : "這一集還在，沒有刪掉。"}\n請把這個畫面截圖傳給開發者。\n錯誤代碼 ${job["代碼"] || "P08"}${job["代碼說明"] ? `（${job["代碼說明"]}）` : ""}` });
    }
  }
}

// ---------------------------------------------------------------------------
// 匯入交接包：一個視窗兩格（① 選 zip ② 選原片）→ 核對 → 建好或換好 → 到該停的那一步
// ---------------------------------------------------------------------------

let hoImpTimer = null;
let hoImpStarted = null;     // 這一頁按「開始匯入」開的那個匯入工作的編號（它意外失敗時跳錯誤視窗，只跳一次）
const hoImpAlerted = new Set();

// 匯入工作那一段的文字（純函式）
function hoImportView(st) {
  const imp = (st && st["匯入"]) || {};
  const z = imp["交接包"];
  const v = imp["原片"];
  const cp = imp["複製"];
  const job = imp["工作"];
  const js = job && job["狀態"];
  const running = !!(job && ["等待", "核對中", "比對原片", "匯入中"].includes(js));
  const copying = !!(cp && ["等待", "複製中"].includes(cp["狀態"]));
  const ready = !!(z && v && v["路徑"]) && !running && !copying;
  let status = "";
  if (js === "核對中") status = `正在核對交接包…（第 ${job["第幾個"]}／${job["共幾個"]} 個檔）`;
  else if (js === "比對原片") status = "正在比對原片…";
  else if (js === "匯入中" || js === "等待") status = "正在匯入…";
  else if (js === "失敗") status = job["錯誤"] || "沒有匯入";
  return { z, v, cp, job, js, running, copying, ready, status };
}


// 匯入好了之後的按鈕（純函式）：看包的進度（交接紀錄的「哪一段」）與後端說的「去哪一步」，不看「有成品」——
// 第 3 步的包也可能帶著成品，那時下一步仍是第 3、4 步。找不到進度就回總覽、不猜。
function hoImportGoButtons(r) {
  const seg = r && r["哪一段"];
  const go = r && r["去哪一步"];
  if (seg === "第5步" && go === "step5") return [{ go: "step5", label: "到第 5 步檢查成品", primary: true }];
  if (seg === "第3步" || (seg === "第5步" && go)) {
    return [{ go: "step3", label: "到第 3 步檢查修改需求", primary: false }, { go: "step4", label: "到第 4 步做 AI 修改", primary: true }];
  }
  return [{ go: "overview", label: "回總覽", primary: true }];
}

async function hoOpenImport() {
  let dlg = document.getElementById("ho-import");
  if (!dlg) {
    dlg = document.createElement("dialog");
    dlg.id = "ho-import";
    dlg.className = "rv-confirm ho-import";
    dlg.setAttribute("aria-labelledby", "ho-import-title");
    document.body.appendChild(dlg);
    dlg.addEventListener("close", () => { clearTimeout(hoImpTimer); });
  }
  if (!dlg.open) dlg.showModal();
  await hoRenderImport(dlg);
}

async function hoRenderImport(dlg) {
  let st;
  try { st = await apiGet("/api/handoff/state"); } catch (e) {
    dlg.innerHTML = `<h2 id="ho-import-title">匯入交接包</h2><p class="badge error">${esc(e.message)}</p>
      <div class="rv-confirm-btns"><button class="primary" id="ho-x">關閉</button></div>`;
    dlg.querySelector("#ho-x").onclick = () => dlg.close();
    return;
  }
  if (!dlg.open) return;
  const v = hoImportView(st);
  const jid = v.job && v.job["編號"];
  if (v.js === "失敗" && v.job["意外"] && jid && jid === hoImpStarted && !hoImpAlerted.has(jid)) {
    hoImpAlerted.add(jid);   // 失敗那一下可能還沒畫到「做到一半」就已經失敗了（例如 zip 壞掉）：照編號只跳一次
    hoErrAlert("沒有匯入", v.job["錯誤"] || "沒有匯入", "匯入交接包");
  }
  const s = (v.z || {})["摘要"] || {};
  const name = s["原片檔名"] || "原片";
  // 1124-3：每一格都標「圖示＋文字」的狀態（不只靠顏色），按鈕上方寫還差哪一步
  const stat = (k, text) => `<span class="ho-st ho-st-${k}"><span class="ho-ic" aria-hidden="true">${{ ok: "✓", todo: "○", bad: "✕" }[k]}</span>${text}</span>`;
  const cpFailed = !!(v.cp && v.cp["狀態"] === "失敗");
  const hasVid = !!(v.v && v.v["路徑"]);
  const zipHtml = v.z
    ? `${stat("ok", "已選")}<div><b>${esc(v.z["檔名"])}</b></div><div class="muted">${esc(s["哪一段"] === "第5步" ? "第 5 步交接（含成品）" : "第 3 步交接")}・${esc(s["電腦"] || "")}・${esc(String(s["匯出時間"] || "").replace("T", " ").slice(5, 16))}</div>`
    : stat("todo", "還沒選");
  let vidHtml = `<span class="muted">先選交接包</span>`;
  if (v.z) {
    if (v.copying) vidHtml = stat("todo", "複製中") + `<div class="pk-copy"><progress max="100" value="${v.cp["百分比"]}"></progress> 複製進 Ubuntu 中… <b>${v.cp["百分比"]}%</b></div>`;
    else if (cpFailed) vidHtml = stat("bad", "複製失敗") + `<div class="muted">${esc(v.cp["錯誤"] || "")}（重新選一次）</div>`;
    else if (v.v) vidHtml = stat("ok", "已選") + `<div><b>${esc(v.v["檔名"] || "")}</b></div>`;
    else vidHtml = stat("todo", "還沒選") + `<div class="muted">請選從雲端空間下載的「<b>${esc(name)}</b>」</div>`;
  }
  // 還差哪一步：沒有交接包 → ①；原片在複製 → 等；沒有原片 → ②
  const need = !v.z ? "還差 ①：選交接包（zip）"
    : v.copying ? "原片複製中，完成後就能開始匯入"
    : !hasVid ? (cpFailed ? "還差 ②：重新選原片" : "還差 ②：選原片") : "";
  const blockWhy = !v.z ? "還要先選交接包，才能開始匯入"
    : v.copying ? "原片還在複製，完成後才能開始匯入" : "還要先選原片，才能開始匯入";
  let bottom = "";
  if (v.js === "要確認") {
    // 宇軒 10-22：粗體一句重點＋一行說明；改過的地方最多列 3 類白話，不列檔名
    const ask = v.job["要確認"] || {};
    const opts = ask["選項"] || [];
    const kinds = ask["改過類別"] || [];
    const kindLine = kinds.length ? `<p>改過的地方：${esc(kinds.slice(0, 3).join("、"))}${kinds.length > 3 ? `等 ${kinds.length} 類` : ""}</p>` : "";
    const yesLabel = ask["是鈕"] || (ask["可以另建"] ? "繼續" : ask["建議不匯入"] ? "還是要匯入" : "繼續匯入");
    const noLabel = ask["否鈕"] || "不匯入";
    const btns = ask["只能不匯入"] ? `<button class="primary" id="ho-no">不匯入</button>`
      : ask["建議不匯入"] ? `<button class="ghost" id="ho-yes">${yesLabel}</button><button class="primary" id="ho-no">不匯入（建議）</button>`
      : `<button class="ghost" id="ho-no">${esc(noLabel)}</button><button class="primary" id="ho-yes">${esc(yesLabel)}</button>`;
    bottom = `<div class="ho-ask"><p><b>${esc(ask["重點"] || "")}</b></p><p>${esc(ask["說明"] || "")}</p>${kindLine}
      ${ask["只能不匯入"] ? "" : `<p class="muted">要換掉的工作區：${esc(ask["工作區名稱"] || "")}</p>`}
      ${opts.length ? `<ul class="ho-list">${opts.map((x, i) => `<li><label><input type="radio" name="ho-pick" value="${esc(x)}" ${i ? "" : "checked"}> ${esc(x)}</label></li>`).join("")}</ul>` : ""}
      ${ask["可以指定"] ? `<p><input type="text" id="ho-where" size="44" placeholder="原本那一份工作資料夾的完整位置（可以不填）"></p>` : ""}</div>
      <p id="ho-imp-msg" role="status"></p>
      <div class="rv-confirm-btns">${btns}</div>`;
  } else if (v.js === "完成") {
    // 宇軒 10-22：匯入成功只留「匯入好了」＋按鈕（有提醒才多一行）
    const r = v.job["結果"] || {};
    const go = hoImportGoButtons(r).map((b) => `<button class="${b.primary ? "primary" : "ghost"} ho-go" data-go="${b.go}">${b.label}</button>`).join("");
    dlg.innerHTML = `<h2 id="ho-import-title">匯入交接包</h2>
      <p><span class="badge done">匯入好了</span></p>
      ${(r["提醒"] || []).map((x) => `<p class="rv-warnline">${esc(x)}</p>`).join("")}
      <div class="rv-confirm-btns">${go}</div>`;
    dlg.querySelectorAll(".ho-go").forEach((b) => b.addEventListener("click", async () => {
      try { await apiPost("/api/handoff/import/reset", {}, { quiet: true }); } catch (e) { /* 已經清了 */ }
      dlg.close();
      const want = `#${b.dataset.go}`;
      if (location.hash === want && typeof render === "function") render(); else location.hash = want;
    }));
    clearTimeout(hoImpTimer);
    return;
  } else {
    const msg = v.status ? (v.js === "失敗" ? `<span class="badge error">沒有匯入</span> ` : "") + esc(v.status) : esc(v.ready ? "" : need);
    // 還沒選好時不用 disabled（按不到、讀屏也讀不到原因）：改 aria-disabled，按下去說明還差什麼
    const startAttr = v.running ? "disabled" : v.ready ? "" : `aria-disabled="true"`;
    bottom = `<p id="ho-imp-msg" role="status" class="${v.status ? "" : "ho-need"}">${msg}</p>
      <div class="rv-confirm-btns"><button class="ghost" id="ho-cancel" ${v.running ? "disabled" : ""}>取消</button>
        <button class="primary" id="ho-start" ${startAttr}>開始匯入</button></div>`;
  }
  // 下一步的按鈕用主色（深色），已完成的那格用白底
  const zipBtnCls = v.z ? "secondary" : "primary";
  const vidBtnCls = hasVid || v.copying ? "secondary" : "primary";
  const vidBtnText = hasVid ? "換一支" : cpFailed ? "重新選原片" : "選原片";
  dlg.innerHTML = `<h2 id="ho-import-title">匯入交接包</h2>
    <p class="hint">不用自己解壓縮，在這裡選 zip 就好。</p>
    <table class="kv pk-table"><tbody>
      <tr id="ho-row-zip"><td class="pk-what">① 交接包</td><td class="pk-btns"><button class="${zipBtnCls}" id="ho-zip" ${v.running ? "disabled" : ""}>${v.z ? "換一個" : "選交接包（zip）"}</button></td><td class="pk-file">${zipHtml}</td></tr>
      <tr id="ho-row-vid"><td class="pk-what">② 原片</td><td class="pk-btns">${v.z ? `<button class="${vidBtnCls}" id="ho-vid" ${v.running || v.copying ? "disabled" : ""}>${vidBtnText}</button>` : ""}</td><td class="pk-file">${vidHtml}</td></tr>
    </tbody></table>
    <div id="ho-typed2" hidden><p class="hint" id="ho-typed2-why"></p>
      <input type="text" id="ho-path2" size="44" placeholder="完整的路徑"> <button class="secondary" id="ho-typed2-go">用這個</button></div>
    ${bottom}`;
  const say = (html) => {   // 錯誤訊息不沿用「還差哪一步」的樣式，也清掉按灰按鈕時框的那一格
    const m = dlg.querySelector("#ho-imp-msg");
    if (m) { m.className = ""; m.innerHTML = html; }
    dlg.querySelectorAll("tr.ho-hl").forEach((t) => t.classList.remove("ho-hl"));
  };
  const typed = (why, url) => {
    dlg.querySelector("#ho-typed2").hidden = false;
    dlg.querySelector("#ho-typed2-why").textContent = why;
    dlg.querySelector("#ho-typed2-go").onclick = async () => {
      try { await apiPost(url, { "路徑": dlg.querySelector("#ho-path2").value }, { quiet: true }); }
      catch (e) { say(`<span class="badge error">不行</span> ${esc(e.message)}`); return; }
      hoRenderImport(dlg);
    };
  };
  const zb = dlg.querySelector("#ho-zip");
  if (zb) zb.addEventListener("click", async () => {
    zb.disabled = true;
    let r;
    try { r = await apiPost("/api/handoff/import/zip", {}, { quiet: true }); }
    catch (e) {
      zb.disabled = false;
      say(`<span class="badge error">不能用</span> ${esc(e.message)}`);
      if (hoUnexpected(e)) hoErrAlert("交接包讀不了", e.message, "匯入交接包");
      return;
    }
    if (r["退回網頁"]) { typed(r["說明"], "/api/handoff/import/zip"); zb.disabled = false; return; }
    hoRenderImport(dlg);
  });
  const vb = dlg.querySelector("#ho-vid");
  if (vb) vb.addEventListener("click", async () => {
    vb.disabled = true;
    vb.textContent = "選檔視窗開著…";
    let r;
    try { r = await apiPost("/api/pick", { "用途": "交接原片" }, { quiet: true }); }
    catch (e) { say(`<span class="badge error">不能用</span> ${esc(e.message)}`); hoRenderImport(dlg); return; }
    if (r["退回網頁"] && !r["取消"]) { typed(`${r["說明"] || ""} 打原片的完整路徑：`, "/api/handoff/import/video"); vb.disabled = false; return; }
    hoRenderImport(dlg);
  });
  const sb = dlg.querySelector("#ho-start");
  if (sb) sb.addEventListener("click", async () => {
    if (sb.getAttribute("aria-disabled") === "true") {   // 還沒選好：說明原因，並框出沒做的那一格
      const m = dlg.querySelector("#ho-imp-msg");
      if (m) { m.className = "ho-block"; m.textContent = blockWhy; }
      dlg.querySelectorAll("tr.ho-hl").forEach((t) => t.classList.remove("ho-hl"));
      const row = dlg.querySelector(!v.z ? "#ho-row-zip" : "#ho-row-vid");
      if (row) row.classList.add("ho-hl");
      return;
    }
    sb.disabled = true;
    let r;
    try { r = await apiPost("/api/handoff/import/start", {}, { quiet: true }); }
    catch (e) {
      say(`<span class="badge error">沒有開始</span> ${esc(e.message)}`); sb.disabled = false;
      if (hoUnexpected(e)) hoErrAlert("沒有匯入", e.message, "匯入交接包");
      return;
    }
    hoImpStarted = (r && r["工作"] && r["工作"]["編號"]) || null;
    hoRenderImport(dlg);
  });
  const cb = dlg.querySelector("#ho-cancel");
  if (cb) cb.addEventListener("click", async () => {
    try { await apiPost("/api/handoff/import/reset", {}, { quiet: true }); } catch (e) { /* 沒東西可取消 */ }
    dlg.close();
  });
  const yes = dlg.querySelector("#ho-yes");
  if (yes) yes.addEventListener("click", async () => {
    yes.disabled = true;
    // 總審 T1、T2：選位置跟確認分開——選了（或打了）哪一份，先送去重新比對一次（不帶確認），有事會再問；
    // 已經是針對那一份在問的，才帶確認＋那一份
    const ask = (v.job && v.job["要確認"]) || {};
    const pick = dlg.querySelector('input[name="ho-pick"]:checked');
    const where = dlg.querySelector("#ho-where");
    let body = { "確認": true };
    if (pick) body = { "工作區": pick.value };
    else if (where && where.value.trim()) body = { "工作區": where.value.trim() };
    else if (ask["已指定"]) body = { "確認": true, "工作區": ask["工作區"] };
    let r;
    try { r = await apiPost("/api/handoff/import/start", body, { quiet: true }); }
    catch (e) {
      if (hoUnexpected(e)) hoErrAlert("沒有匯入", e.message, "匯入交接包");
      yes.disabled = false;
      yes.closest(".rv-confirm-btns").insertAdjacentHTML("beforebegin", `<p class="rv-warnline">${esc(e.message)}</p>`);
      return;
    }
    hoImpStarted = (r && r["工作"] && r["工作"]["編號"]) || null;
    hoRenderImport(dlg);
  });
  const no = dlg.querySelector("#ho-no");
  if (no) no.addEventListener("click", async () => {
    try { await apiPost("/api/handoff/import/reset", {}, { quiet: true }); } catch (e) { /* 沒東西可取消 */ }
    dlg.close();
  });
  clearTimeout(hoImpTimer);
  if (v.running || v.copying) hoImpTimer = setTimeout(() => { if (dlg.open) hoRenderImport(dlg); }, 1000);
}

// ---------------------------------------------------------------------------
// 總覽：「匯入交接包…」（新增一集旁邊）、已交出去的那一集「清掉這集」
// ---------------------------------------------------------------------------

function hoOverviewCardHtml() {
  return `<div class="card ho-card"><h3 style="margin-top:0">匯入交接包</h3>
    <p class="muted">收到別人傳來的 zip 時用這個。</p>
    <button class="secondary" id="hoImportBtn">匯入交接包…</button></div>`;
}

// 專案清單那一列：徽章（已交出去優先、否則已移出）＋分析沒做完的「刪掉這集」（純函式；p 是 /api/projects 的一列）
function hoRowHtml(p) {
  const h = p["交接"];
  if (!h) return "";
  const badge = h["已交出去"] ? ` <span class="badge">已交出去</span>` : h["已移出"] ? ` <span class="badge">${esc(h["標籤"] || "已移出")}</span>` : "";
  const del = h["可刪"] ? ` <button class="ghost bp-del" data-path="${esc(p["路徑"])}" data-name="${esc(p["顯示名稱"] || p["名稱"] || "")}" data-size="${esc(String(h["刪掉大小"] || 0))}">刪掉這集</button>` : "";
  return badge + del;
}

// 已移出的那一列下面多一行：打包檔在哪、要再看怎麼辦（純函式）
function hoRowNoteHtml(p) {
  const h = p["交接"];
  if (!h || !h["已移出"]) return "";
  return `<div class="muted">打包檔在 ${esc(h["已移出"]["位置顯示"] || "你選的位置")}　要再看，請按「匯入交接包」並選原片</div>`;
}

// 已移出（不管有沒有交給夥伴）：只剩紀錄，切進去是空的，沒有「切換」；要再看就匯入打包檔（純函式）
function hoRowOnlyRecords(p) {
  const h = p["交接"];
  return !!(h && h["已移出"]);
}

function hoBindOverview(root, list) {
  const b = root.querySelector("#hoImportBtn");
  if (b) b.addEventListener("click", () => hoOpenImport());
  if (typeof bpBindOverview === "function") bpBindOverview();   // 1202-1：全部專案打包小卡（batch.js）
  root.querySelectorAll(".bp-del").forEach((btn) => btn.addEventListener("click", () => {
    if (typeof bpDelete !== "function") return;
    bpDelete({ "路徑": btn.dataset.path, "名稱": btn.dataset.name, "大小": Number(btn.dataset.size) }, null);   // 刪完 render 總覽
  }));
}
