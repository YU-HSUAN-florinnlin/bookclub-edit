"use strict";

/* 第 3 步「覆核工作台」（09-26 改版：邊看影片邊逐筆通過）。
 * 版面：頂端一行（進度、花了多少時間、推算整支要多久、開始前 4 件事、設定、快捷鍵）
 *   → 上半部左欄：影片、時間列、整支時間軸（老師灰、學員綠、冥想導讀淡藍；名字、重疊、刪除標記）、圖例
 *     上半部右欄：「目前這一筆」卡片（內容、藍底建議＋原因、通過／改做法／上一筆／下一筆）
 *   → 下半部：篩選列＋一行一筆的清單。
 * 一進來先做「開始前 4 件事」（① 建議刪除段落、② 辨識學員聲音是誰、③ 辨識其他名稱如何替換、④ 誰保留原聲），做完按「開始逐筆看」才進清單。
 * 播放完全由人控制；影片播到下一筆的起點時，右欄自動換過去（焦點在文字框時不換）。
 * 「＋新增修改」面板（09-29）：選類型、起點終點（打時間／用目前播放位置／±0.1 秒）、試聽，按新增後後端對齊時間，
 *   畫面顯示「你標的 → 對齊後」；已經有的項目按「改時間」用同一個面板。
 * 快捷鍵：Enter 通過（不跳）、E 改做法、↑／↓ 上一筆／下一筆、空白鍵播放暫停、J／L 前後 5 秒、I／O 把目前時間填進起點／終點、
 * Esc（文字框裡）從頭播這一筆。資料：GET /api/review；存檔：/api/turns/*、/api/review/*。
 * 依賴 app.js 的 apiGet／apiPost／esc／contentEl／currentRouteId。 */

const RV_FILTERS = [["全部", "全部"], ["還沒確認", "還沒確認"], ["學員段落", "學員段落"], ["名字", "名字"],
  ["學員名字", "學員提到名字"], ["重疊", "重疊"], ["刪除段落", "剪掉"],
  ["局部消音", "消音"], ["改成老師", "改成老師"], ["我改過的", "我改過的"]];   // 10-01：以前沒有這兩類的篩選，各篩選加起來對不上「全部」

const rv = {
  data: null, video: null, cur: null, filter: "全部", open: false, prepOpen: false, prepTab: "刪除",
  lastT: 0, hold: null, lastActivity: Date.now(), timeTimer: null, splitOpen: null, stopAt: null,
  ed: { open: false, kind: "刪除段落", id: null, a: null, b: null, busy: false, result: null },
};

// ---------------------------------------------------------------------------
// 10-15 第5步2.0 第2段：卡片元件抽到 cards.js（第 5 步共用）。這是第 3 步的情境（說明見 cards.js 開頭）
// ---------------------------------------------------------------------------

const RV_CARD_CTX = {
  mode: "第3步",
  data: () => rv.data,
  reload: () => rvReload(),
  post: (url, body, opts) => apiPost(url, body, opts),
  play: (a, stop) => { rv.stopAt = stop; rvSeek(a, true); },
  videoTime: () => (rv.video ? rv.video.currentTime : null),
  seek: (t) => rvSeek(t),
  select: (key, opts) => { rv.filter = "全部"; rvRenderList(); rvSelect(key, opts); },
  openEditor: (it, rng) => {
    rvOpenEditor(it);
    if (rng) { rv.ed.a = rng[0]; rv.ed.b = rng[1]; rvRenderIO(); rvRenderTimeline(); }
  },
  prefill: (kind, a, b, who, note) => rvPrefill(kind, a, b, who, note),
  askOutside: (before) => rvAskNewOutside(before),
  refreshSug: () => rvRefreshSug(),
  moreOpen: () => rv.open,
  toggleMore: () => rvToggleMore(),
  rerender: () => rvRenderMain(),
};
function rvUseCardCtx() { cvUse(RV_CARD_CTX); }

function rvItem(key) { return rv.data["項目"].find((x) => rvKey(x) === key); }
function rvItems() { return rv.data["項目"]; }

// 內部編號（T047、名字 35 這類）不放在畫面上，只放滑鼠移上去的提示（1025-2 #293）
function rvIdText(it) {
  try {
    const id = it && it.id != null ? String(it.id) : "";
    const pre = it ? RV_ID_LABEL[it["類型"]] : undefined;
    return pre === undefined || !RV_ID_RE.test(id) ? "" : pre + id;
  } catch (e) { return ""; }
}

function rvPrepDone() {
  const p = rv.data["開始前確認"] || {};
  return RV_PREP.every(([k]) => p[k]);
}

// 10-08 宇軒（流程簡化）：「開始前 4 件事」只有 ② 學員是誰真的要做（沒配代號的學員 AI 重念會念出本名）；
// ①③④ 沒做照預設（① 建議剪掉的不剪、③ 名冊上的人已自動換代號、不認得的名字留原聲、④ 全部重新生成）
function rvWhoLeft() { return (rv.data && rv.data["②還沒做"]) || []; }
function rvWhoDone() { return !rvWhoLeft().length; }

// ---------------------------------------------------------------------------
// 進入點
// ---------------------------------------------------------------------------

// 10-01 1-2、1-3、2-4：從第 4 步總檢查、第 5 步成品檢查跳過來改某一筆（帶著卡片、要改的起訖）
// go = { key: 卡片的鍵, openMore: 打開「改做法」, edit: {類型, id?, 名稱?, start, end, 說話者?}, note: 上面要顯示的一行, back: 回哪一步 }
let rvGoto = null;

function rvJump(go) {
  rvGoto = go;
  if (location.hash === "#step3") render(); else location.hash = "#step3";
}

function rvApplyGoto(go) {
  rv.prepOpen = false;
  rv.filter = "全部";
  if (go.key && rvItem(go.key)) { rv.cur = go.key; rv.open = !!go.openMore; }
  if (go.edit) {
    const e = go.edit;
    Object.assign(rv.ed, { open: true, result: null, kind: e["類型"], id: e.id || null, a: e.start, b: e.end,
      label: e["名稱"] || null, who: e["說話者"] || rv.ed.who, whole: !!e["老師整段"] });
  }
  rv.goNote = go.note ? { text: go.note, back: go.back || "step4", backKey: go.backKey || null } : null;
}

function rvGoNoteHtml() {
  const n = rv.goNote;
  if (!n) return "";
  const back = n.back === "step5" ? ["#step5", "回第 5 步成品檢查"] : ["#step4", "回第 4 步"];
  return `<p class="rv-gonote">${esc(n.text)}　<a href="${back[0]}" id="rv-goback">${back[1]}</a> <button class="ghost small" id="rv-gonote-x" aria-label="關掉這一行">×</button></p>`;
}

async function renderReview() {
  rvUseCardCtx();   // 10-15 第5步2.0 第2段：卡片元件用第 3 步的情境
  contentEl.innerHTML = "<p>載入中…</p>";
  rv.data = rvWithRestored(await apiGet("/api/review"));
  // 10-07：進第 3 步時 ③ 名冊上的人自動配一次代號（後端記旗標，只做一次；GET 不寫檔，所以放在這裡 POST）
  let initial = null;   // 1204-1（#326）：第一次自動配的回應（有留白要在畫面畫好之後列出來）
  if (!rv.data["代號開始前已配"] && !rv.data["AI執行中"] && !(typeof wsClosed === "function" && wsClosed())) {   // 1015-8：已結案不配
    try {
      const r = await apiPost("/api/codes/initial", {});
      initial = r;
      if (r["③"]) rv.data = rvWithRestored(await apiGet("/api/review"));
    } catch (e) { /* 配不成不擋第 3 步，「幫還沒代號的自動配」照樣能按 */ }
  }
  rv.prepOpen = !rvWhoDone();   // 10-08：② 還沒做才先打開「開始前 4 件事」
  if (navSubWant) { rv.prepOpen = navSubWant === "prep"; navSubWant = null; }   // 10-16：從左邊子步驟點進來
  const go = rvGoto;
  rvGoto = null;
  rv.goNote = null;
  if (go) rvApplyGoto(go);
  const v = rv.data["影片"];
  const wsIsClosed = typeof wsClosed === "function" && wsClosed();
  contentEl.classList.add("wide");
  contentEl.innerHTML = `
    <div class="rv2">
      <header class="rv-bar">
        <h1>3　覆核工作台</h1>
        <div class="rv-progress" id="rv-progress"></div>
        <div class="rv-bar-btns">
          <div class="rv-menu-wrap">
            <button class="secondary" id="rv-more-btn" aria-label="更多" aria-haspopup="menu" aria-expanded="false">⋯</button>
            <div class="tool-menu rv-menu" id="rv-menu" role="menu" hidden>
              <button class="tool-menu-item" role="menuitem" id="rv-set-btn" aria-expanded="false">設定</button>
              <button class="tool-menu-item" role="menuitem" id="rv-key-btn" aria-expanded="false">快捷鍵</button>
              <button class="tool-menu-item" role="menuitem" id="rv-code-btn" aria-expanded="false" data-tip="本名和代號的對照（截圖或分享螢幕時會露出本名）">代號對照</button>
              ${wsIsClosed ? "" : `<hr class="rv-menu-sep">
              <button class="tool-menu-item" role="menuitem" id="rv-m-pack" disabled><span class="tool-menu-label">交接打包…</span><span class="tool-menu-hint" id="rv-m-pack-hint">存成交接包，交給夥伴接手</span></button>
              <button class="tool-menu-item" role="menuitem" id="rv-m-imp" disabled><span class="tool-menu-label">匯入交接包…</span><span class="tool-menu-hint">收到夥伴交回來的包時用</span></button>`}
            </div>
          </div>
          <button class="primary" id="rv-go4" disabled>開始 AI 修改 →</button>
        </div>
      </header>
      <nav class="rv-tabs" aria-label="第 3 步的兩個階段">
        <button class="rv-tab" id="rv-prep-btn">開始前 4 件事</button>
        <button class="rv-tab" id="rv-cards-btn">逐筆確認</button>
      </nav>
      <div class="rv-msgs">
        <div class="rv-busy" id="rv-busy" role="status" hidden></div>
        <div class="rv-handoff" id="rv-handoff" hidden></div>
        <div class="rv-export-msg" id="rv-export-msg"></div>
      </div>
      <dialog class="rv-modal" id="rv-modal-keys" aria-labelledby="rv-modal-keys-h">
        <div class="rv-modal-head"><h2 id="rv-modal-keys-h">快捷鍵</h2><button class="ghost rv-modal-x" data-modal-close aria-label="關閉">✕</button></div>
        <div class="rv-modal-body" id="rv-keys">
        <dl class="rv-keylist">
          <dt>Enter</dt><dd>確認這一筆（影片照常播、不跳走；文字框裡 Shift＋Enter 換行）</dd>
          <dt>E</dt><dd>改做法（展開全部選項）</dd>
          <dt>↑ ↓</dt><dd>上一筆／下一筆（影片跳到那筆前 2 秒）</dd>
          <dt>空白鍵</dt><dd>播放／暫停</dd>
          <dt>J　L</dt><dd>往前／往後 5 秒</dd>
          <dt>I　O</dt><dd>逐筆確認時才有：把目前播放位置填進「新增修改」的起點／終點（面板沒開會自動打開）</dd>
          <dt>Esc</dt><dd>在文字框裡：從頭播這一筆</dd>
        </dl>
        </div>
        <div class="rv-modal-foot"><button class="primary" data-modal-close>關閉</button></div>
      </dialog>
      <dialog class="rv-modal" id="rv-modal-settings" aria-labelledby="rv-modal-settings-h">
        <div class="rv-modal-head"><h2 id="rv-modal-settings-h">設定</h2><button class="ghost rv-modal-x" data-modal-close aria-label="關閉">✕</button></div>
        <div class="rv-modal-body" id="rv-settings"></div>
        <div class="rv-modal-foot"><button class="primary" data-modal-close>關閉</button></div>
      </dialog>
      <aside class="rv-side" id="rv-side-codes" aria-labelledby="rv-side-codes-h" hidden>
        <div class="rv-modal-head"><h2 id="rv-side-codes-h">代號對照</h2><button class="ghost rv-modal-x" id="rv-side-x" aria-label="關閉代號對照">✕</button></div>
        <div class="rv-side-body" id="rv-codes"></div>
      </aside>
      <section class="rv-upper">
        <div class="rv-left">
          ${v["有影片"] ? `<video id="rv-video" controls preload="metadata" src="${esc(v["網址"])}"></video>`
            : `<div class="rv-novideo">找不到原片（${esc(v["檔名"] || "沒有記錄影片路徑")}）。用 <code>bookclub serve &lt;工作區&gt; --video &lt;影片&gt;</code> 重開。</div>`}
          <div class="rv-timebar">
            <span class="rv-clock"><b id="rv-clock">0:00</b> ／ ${esc(rvFmt(v["長度"]))}</span>
            <input id="rv-goto" class="rv-goto" placeholder="跳到 43:15" aria-label="跳到時間（例如 43:15，按 Enter）">
            <select id="rv-rate" aria-label="播放速度"><option value="1">1 倍速</option><option value="1.25">1.25 倍速</option><option value="1.5">1.5 倍速</option><option value="2">2 倍速</option></select>
          </div>
          <div class="rv-tl" id="rv-tl" title="點一下或拖拉，跳到那個時間"></div>
          <div class="rv-legend" id="rv-legend"></div>
          <div class="rv-io" id="rv-io"></div>
        </div>
        <div class="rv-right" id="rv-right"></div>
      </section>
      <section class="rv-lower" id="rv-lower"></section>
    </div>`;

  rv.video = document.getElementById("rv-video");
  if (rv.video) rvBindVideo();
  document.getElementById("rv-goto").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing) return;
    e.preventDefault();
    const t = rvParseTime(e.target.value);
    e.target.classList.toggle("bad", t == null);
    if (t != null) { rvSeek(t); e.target.blur(); }
  });
  document.getElementById("rv-rate").addEventListener("change", (e) => { if (rv.video) rv.video.playbackRate = Number(e.target.value); });
  document.getElementById("rv-prep-btn").addEventListener("click", () => { rv.prepOpen = true; rvRenderMain(); });
  document.getElementById("rv-cards-btn").addEventListener("click", () => { rv.prepOpen = false; rvRenderMain(); });
  // 10-16 宇軒（乙方案）：設定、快捷鍵改成蓋版視窗（後面模糊，「關閉」收起）；代號對照改成左側側欄（後面照常能操作；放左邊才不會擋住右上角的卡片）
  // 1025-2：這三項收進右上「⋯」選單（視窗關掉後焦點回到「⋯」）
  const moreBtn = document.getElementById("rv-more-btn");
  document.getElementById("rv-set-btn").addEventListener("click", () => { rvMenuShow(false); rvOpenModal("rv-modal-settings", moreBtn); });
  document.getElementById("rv-key-btn").addEventListener("click", () => { rvMenuShow(false); rvOpenModal("rv-modal-keys", moreBtn); });
  document.getElementById("rv-code-btn").addEventListener("click", (e) => { rvMenuShow(false); rvToggleSide(e.currentTarget); });
  document.getElementById("rv-side-x").addEventListener("click", () => rvToggleSide(document.getElementById("rv-code-btn"), false));
  moreBtn.addEventListener("click", () => rvMenuShow(document.getElementById("rv-menu").hidden));
  // 1022-1 審查修正：工具自己的視窗（ui.js，class 也有 rv-modal）自己管關閉，不綁這裡的「點背景關掉」
  document.querySelectorAll(".rv-modal:not(.ui-dialog)").forEach((d) => {
    d.querySelectorAll("[data-modal-close]").forEach((b) => b.addEventListener("click", () => d.close()));
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });   // 點視窗外面（背景）也關
    d.addEventListener("close", () => { const b = d._opener; if (b) { b.setAttribute("aria-expanded", "false"); b.focus(); } });
  });
  document.getElementById("rv-go4").addEventListener("click", rvConfirmGo4);
  // 33 號設計：交接打包、匯入交接包（handoff.js）；已結案不顯示
  if (typeof hoBoxInit === "function" && !wsIsClosed) { rvHandoffMenuBind(); hoBoxInit(document.getElementById("rv-handoff"), "第3步"); }
  rvBindTimeline(document.getElementById("rv-tl"));
  window.addEventListener("resize", rvRenderTimeline);

  if (!rv.cur) rv.cur = rvFirstPending();
  rvRenderAll();
  rvStartTimeTracking();
  rvRenderGoNote();
  if (initial) rvInitialBlankShow(initial);
  if (go) {
    if (go.key && rvItem(go.key)) { rvSelect(go.key); if (go.openMore && !rv.open) rvToggleMore(); }
    else if (go.edit) rvSeek(Math.max(0, go.edit.start - 2));
    const box = document.getElementById(go.edit ? "rv-io" : "rv-right");
    if (box) box.scrollIntoView({ block: "nearest" });
  }
}

function rvRenderGoNote() {
  const el = document.getElementById("rv-export-msg");
  if (!el) return;
  el.innerHTML = rvGoNoteHtml();
  const x = document.getElementById("rv-gonote-x");
  if (x) x.addEventListener("click", () => { rv.goNote = null; rvRenderGoNote(); });
  // 10-01 第三批 13：回第 4 步時捲到總檢查裡出發的那一列；回第 5 步時回到出發的那一筆
  const back = document.getElementById("rv-goback");
  const n = rv.goNote;
  if (back && n) back.addEventListener("click", () => {
    if (n.back === "step5") fcBackKey = n.backKey || fc.cur;
    else execBackRow = n.backKey || "";
  });
}

function rvOpenModal(id, btn) {
  const d = document.getElementById(id);
  if (!d || d.open) return;
  if (id === "rv-modal-settings") rvRenderSettings();
  d._opener = btn;
  btn.setAttribute("aria-expanded", "true");
  d.showModal();
  const x = d.querySelector(".rv-modal-foot [data-modal-close]");
  if (x) x.focus();
}

// ---------------------------------------------------------------------------
// 1025-2（#292）右上「⋯」選單：設定、快捷鍵、代號對照、交接打包、匯入交接包。樣式沿用工具設定選單（.tool-menu）。點選單外、按 Esc 關。
// 交接的按鈕與狀態仍由 handoff.js 的 hoBoxInit 畫在 #rv-handoff（打包中的進度、輸入路徑、清掉暫存都在那裡出現）；
// 選單裡這兩項把點擊轉給 #rv-handoff 裡的按鈕，並跟著它的可不可按、原因同步。
// ---------------------------------------------------------------------------

function rvMenuShow(on) {
  const m = document.getElementById("rv-menu"), b = document.getElementById("rv-more-btn");
  if (!m || !b) return;
  m.hidden = !on;
  b.setAttribute("aria-expanded", String(on));
}

function rvHandoffMenuBind() {
  const host = document.getElementById("rv-handoff"), mp = document.getElementById("rv-m-pack"), mi = document.getElementById("rv-m-imp");
  if (!host || !mp || !mi) return;
  const target = (a, b) => host.querySelector(a) || (b && host.querySelector(b));
  mp.addEventListener("click", () => { rvMenuShow(false); const t = target("#ho-pack", "#ho-stop"); if (t && !t.disabled) t.click(); });
  mi.addEventListener("click", () => { rvMenuShow(false); const t = target("#ho-imp"); if (t && !t.disabled) t.click(); });
  const sync = () => {
    const pack = target("#ho-pack"), stop = target("#ho-stop"), imp = target("#ho-imp");
    const why = host.querySelector(".fo-row > .muted");
    mp.disabled = !(pack || stop) || !!(pack && pack.disabled);
    const lab = mp.querySelector(".tool-menu-label"), hint = document.getElementById("rv-m-pack-hint");
    if (lab) lab.textContent = stop ? "停止打包" : "交接打包…";
    if (hint) hint.textContent = stop ? "正在打包，按這裡可以停下來" : pack && pack.disabled && why ? why.textContent : "存成交接包，交給夥伴接手";
    mi.disabled = !imp || !!imp.disabled;
  };
  if (typeof MutationObserver === "function") new MutationObserver(sync).observe(host, { childList: true, subtree: true, attributes: true, attributeFilter: ["disabled"] });
}

if (typeof document !== "undefined") {   // 整個程式只綁一次（renderReview 每次進第 3 步都會跑）
  document.addEventListener("click", (e) => {
    const m = document.getElementById("rv-menu");
    if (!m || m.hidden) return;
    if (e.target.closest && (e.target.closest("#rv-menu") || e.target.closest("#rv-more-btn"))) return;
    rvMenuShow(false);
  });
  document.addEventListener("keydown", (e) => {
    const m = document.getElementById("rv-menu");
    if (e.key !== "Escape" || !m || m.hidden) return;
    rvMenuShow(false);
    const b = document.getElementById("rv-more-btn");
    if (b) b.focus();
  }, true);
}

function rvToggleSide(btn, want) {
  const el = document.getElementById("rv-side-codes");
  const open = want === undefined ? el.hidden : want;
  el.hidden = !open;
  btn.setAttribute("aria-expanded", String(open));
  if (open) rvRenderCodeMap();
}

// 10-07 宇軒：「代號對照」抽屜——檢查後面內容的時候隨時叫得出來：上半 本名 → 代號 → 哪幾位學員 N → 來源；
// 下半 全部代號分女男，標已用（給了誰）／未用。資料是 GET /api/review 的「代號對照」（後端 epcodes.code_table，只讀）
// 10-15 宇軒驗證回饋（「視覺上太花、太繁複」）：本名後面的「也寫成⋯⋯」不顯示；「來源」整欄變灰；
// 已用的代號只寫給了誰（拿掉「已用」兩個字），未用的代號連框框一起變淡——最明顯的是已經配出去的名字
function rvRenderCodeMap() {
  const el = document.getElementById("rv-codes");
  if (!el) return;
  const t = rv.data["代號對照"] || {};
  const rows = t["對照"] || [];
  const stuNo = (n) => n.replace(/^學員(\d+)$/, "學員 $1");
  const body = rows.length ? rows.map((r) => `<tr>
      <td><b>${esc(r["本名"])}</b></td>
      <td>${r["代號"] ? `<b>${esc(r["代號"])}</b>` : '<span class="rv-warnline">還沒代號</span>'}${r["自動配未改過"] ? " " + rvAutoTag(r["自動配依據"] || (rv.data["自動配依據"] || {})[r["本名"]], "程式自動配的，人還沒改過") : ""}</td>
      <td>${esc((r["學員"] || []).map(stuNo).join("、") || "—")}</td>
      <td class="rv-cm-src">${esc(r["來源"] || "—")}${r["性別"] ? `・${esc(r["性別"])}（${esc(r["性別依據"] || "")}）` : ""}</td></tr>`).join("")
    : '<tr><td colspan="4" class="rv-meta">還沒有人有代號：先在「開始前 4 件事」② 選學員是誰。</td></tr>';
  const noReal = t["還沒選本名"] || [];
  const pool = t["名單"] || {};
  const chips = (list) => list.map((e) => `<span class="rv-codechip${e["給了"].length ? " used" : " unused"}">${esc(e["代號"])}
      ${e["給了"].length ? `<span class="rv-cm-who">${esc(e["給了"].join("、"))}</span>` : '<span class="rv-meta">未用</span>'}${(e["撞名"] || []).length ? `<span class="rv-warnline">撞名：${esc(e["撞名"].join("、"))}</span>` : ""}</span>`).join("");
  el.innerHTML = `<p class="rv-warnline">截圖或分享螢幕時，這裡會露出本名。用完按右上角 ✕ 關閉。</p>
    <table class="rv-codemap"><thead><tr><th>本名</th><th>代號</th><th>學員</th><th class="rv-cm-src">來源</th></tr></thead><tbody>${body}</tbody></table>
    ${noReal.length ? `<p class="rv-meta">還沒選本名：${esc(noReal.map(stuNo).join("、"))}</p>` : ""}
    <h3>全部代號</h3>
    ${[["女", "女生名單"], ["男", "男生名單"], ["其他", "自己打的、舊的"]].filter(([k]) => (pool[k] || []).length)
      .map(([k, lab]) => `<div class="rv-codepool"><b>${lab}</b>${chips(pool[k])}</div>`).join("")}`;
}

function rvFirstPending() {
  const it = rvItems().find((x) => !rvDone(x)) || rvItems()[0];
  return it ? rvKey(it) : null;
}

function rvRenderAll() {
  rvRenderTimeline();
  rvRenderLegend();
  rvRenderProgress();
  rvRenderMain();
  rvRenderIO();
  rvApplyReadonly();
}

// ---------------------------------------------------------------------------
// 09-30：第 4 步 AI 執行中，第 3 步變唯讀（改了這次執行也用不到，還會跟正在跑的生成打架）
// 看、播放、篩選、上一筆下一筆照常；其他按鈕與輸入框鎖住，上方橫幅說明。後端也擋（409）。
// ---------------------------------------------------------------------------

const RV_RO_ALLOW = ".help-tip-btn, [data-modal-close], #rv-side-x, #rv-prep-btn, #rv-cards-btn, #rv-more-btn, #rv-set-btn, #rv-key-btn, #rv-code-btn, #rv-m-pack, #rv-m-imp, #rv-prev, #rv-next, #rv-prepnext, .rv-filters button, [data-tab], .rv-segplay, .rv-sample, #rv-playonly, [data-te-play], [data-te-close], #rv-busy button";

function rvReadonly() { return !!(rv.data && rv.data["AI執行中"]); }

// 10-17 畫面測試：已結案（瘦身版）第 3 步所有按鈕灰掉（style.css body.ws-closed-all），只看不改的導覽按鈕例外——
// 「開始前 4 件事」開關與 ①～④ 分頁、篩選、上一筆下一筆、設定／快捷鍵／代號對照、說明與關閉。播放（聲音清掉了）不在內。
const RV_CLOSED_NAV = ".help-tip-btn, [data-modal-close], #rv-side-x, #rv-prep-btn, #rv-cards-btn, #rv-more-btn, #rv-set-btn, #rv-key-btn, #rv-code-btn, #rv-prev, #rv-next, #rv-prepnext, .rv-filters [data-f], [data-tab]";

function rvApplyReadonly() {
  const ro = rvReadonly();
  const bar = document.getElementById("rv-busy");
  if (bar) {
    bar.hidden = !ro;
    bar.innerHTML = ro ? `AI 正在執行第 4 步：第 3 步現在只能看、不能改。要改的話到 <a href="#step4">第 4 步</a> 按「停止」，或等它跑完。
      <button class="ghost small" id="rv-busy-check">再檢查一次</button>` : "";
    const b = document.getElementById("rv-busy-check");
    if (b) b.addEventListener("click", rvReload);
  }
  const root = document.querySelector(".rv2");
  if (!root) return;
  const closed = typeof wsClosed === "function" && wsClosed();
  if (closed) (document.getElementById("content") || document).querySelectorAll(RV_CLOSED_NAV).forEach((el) => el.classList.add("ws-nav"));
  root.classList.toggle("readonly", ro);
  root.querySelectorAll("#rv-right, #rv-lower, #rv-settings, #rv-io, .rv-bar-btns").forEach((box) => {
    box.querySelectorAll("button, input, select, textarea").forEach((el) => {
      if (el.matches(RV_RO_ALLOW)) return;
      if (ro) { if (!el.disabled) { el.disabled = true; el.dataset.ro = "1"; } }
      else if (el.dataset.ro) { el.disabled = false; delete el.dataset.ro; }
    });
  });
}

function rvRenderMain() {
  document.getElementById("rv-prep-btn").classList.toggle("on", rv.prepOpen);
  const cardsTab = document.getElementById("rv-cards-btn");
  if (cardsTab) cardsTab.classList.toggle("on", !rv.prepOpen);
  const root = document.querySelector(".rv2");
  if (root) root.classList.toggle("rv-prepmode", rv.prepOpen);   // 3-1：播放器縮小放右側，時間軸、圖例、＋新增修改收起來
  if (typeof navSubSync === "function") navSubSync();   // 10-16：左邊子步驟跟著亮、打勾
  if (rv.prepOpen) { rvRenderPrepSide(); rvRenderPrep(); rvApplyReadonly(); return; }
  rvRenderCard();
  rvRenderList();
  rvApplyReadonly();
}

// #309：選了「不剪／不消音」的卡留在清單原位（後端照舊分開放 `已還原`，第 4、5 步的處理清單不受影響）
function rvWithRestored(data) {
  const back = (data && data["已還原"]) || [];
  if (!back.length) return data;
  const have = new Set(data["項目"].map(rvKey));
  const add = back.filter((x) => !have.has(rvKey(x)));
  data["項目"] = data["項目"].concat(add).sort((a, b) => a.start - b.start || String(a["類型"]).localeCompare(String(b["類型"])));
  const p = data["進度"];   // 頂端「已確認／總數」跟清單一致
  if (p) { p["總數"] += add.length; p["已確認"] += add.filter(rvDone).length; }
  return data;
}

async function rvReload() {
  rv.data = rvWithRestored(await apiGet("/api/review"));
  const back = rv.data["開始前自動改回"] || [];
  if (back.length) { rv.prepOpen = true; rv.prepTab = back[0]; }   // 09-30：冒出新項目、自動改回還沒做的，直接打開給人看
  const rs = rv.data["人名補找"] || {};
  if (rs["補找中"] || (rs["未通知"] && !rv.rescanMute)) rvRescanPoll();   // 10-16 #234：③ 背景補找人名還在做（或做完還沒通知）
  if (rv.cur && !rvItem(rv.cur)) rv.cur = rvFirstPending();
  if (!document.getElementById("rv-legend")) return;   // 1016-3：人已經離開第 3 步（例如背景補找做完才重抓）：只更新資料，不重畫
  rvRenderAll();
  const s = document.getElementById("rv-modal-settings");
  if (s && s.open) rvRenderSettings();
  const c = document.getElementById("rv-side-codes");
  if (c && !c.hidden) rvRenderCodeMap();
}

// ---------------------------------------------------------------------------
// 播放器：播到下一筆的起點時自動換筆（焦點在文字框時不換）
// ---------------------------------------------------------------------------

function rvTyping() {
  const a = document.activeElement;
  return !!a && ["TEXTAREA", "INPUT", "SELECT"].includes(a.tagName) && !!a.closest(".rv-right, .rv-lower");
}

function rvBindVideo() {
  const v = rv.video;
  v.addEventListener("timeupdate", () => {
    document.getElementById("rv-clock").textContent = rvFmt(v.currentTime, 1);
    if (rv.stopAt != null && v.currentTime >= rv.stopAt) { v.pause(); rv.stopAt = null; }
    rvMovePlayhead();
    rvFollow(v.currentTime);
  });
  v.addEventListener("seeked", () => { rvMovePlayhead(); rvFollow(v.currentTime, true); });
}

function rvFollow(t, seeked = false) {
  const prev = rv.lastT;
  rv.lastT = t;
  if (rv.prepOpen || rvTyping()) return;
  if (document.querySelector("dialog[open]")) return;   // 視窗開著不換卡（按下去之後動到的要是原本那一張）
  if (rv.hold) {   // 按了上一筆／下一筆：影片從那筆前 2 秒開始播，播到那筆之前不要換走
    const it = rvItem(rv.hold);
    if (it && t >= it.start - 3 && t <= it.end + 0.5 && t < it.start) return;
    rv.hold = null;
  }
  const cand = rvItems().filter((x) => !x["不用處理"]);
  let hit = null;
  if (!seeked && t >= prev && t - prev < 2) {
    // 照常播放：剛好跨過某一筆的起點
    hit = cand.filter((x) => x.start > prev && x.start <= t).pop();
  } else {
    // 跳過去的：落在哪一筆裡面就換到那一筆（起點最晚的那筆）
    hit = cand.filter((x) => x.start - 0.2 <= t && t <= x.end + 0.2).pop();
  }
  if (hit && rvKey(hit) !== rv.cur) rvSelect(rvKey(hit), { seek: false, auto: true });
}

function rvSeek(t, play = false) {
  if (!rv.video) return;
  rv.video.currentTime = Math.max(0, Math.min(t, rv.data["影片"]["長度"] || t));
  if (play) rv.video.play().catch(() => {});
  rvMovePlayhead();
}

function rvSelect(key, { seek = true, auto = false } = {}) {
  if (!key || !rvItem(key)) return;
  rv.cur = key;
  rv.open = false;
  const it = rvItem(key);
  if (seek) { rv.hold = key; rvSeek(Math.max(0, it.start - 2)); }
  rvRenderCard();
  rvMarkListRow(true);
  rvApplyReadonly();
}

function rvStep(dir) {   // 上一筆／下一筆跳過「不用處理」的（目前這筆除外）
  const list = rvVisible().filter((x) => !x["不用處理"] || rvKey(x) === rv.cur);
  if (!list.length) return;
  const i = list.findIndex((x) => rvKey(x) === rv.cur);
  const next = list[Math.max(0, Math.min(list.length - 1, i < 0 ? 0 : i + dir))];
  rvSelect(rvKey(next));
}

// ---------------------------------------------------------------------------
// 時間軸：老師灰、學員綠（同一色系）、冥想導讀淡藍；標記：名字、重疊、刪除
// ---------------------------------------------------------------------------

function rvBindTimeline(el) {
  const seekAt = (e) => {
    const r = el.getBoundingClientRect();
    const x = Math.min(Math.max(0, e.clientX - r.left), r.width);
    rvSeek((x / r.width) * (rv.data["影片"]["長度"] || 0));
  };
  let down = false;
  el.addEventListener("pointerdown", (e) => {
    down = true;
    seekAt(e);
    try { el.setPointerCapture(e.pointerId); } catch (err) { /* 合成事件沒有真的指標 */ }
  });
  el.addEventListener("pointermove", (e) => { if (down) seekAt(e); });
  const end = (e) => {
    down = false;
    try { el.releasePointerCapture(e.pointerId); } catch (err) { /* 同上 */ }
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
}

function rvRenderTimeline() {
  const el = document.getElementById("rv-tl");
  if (!el || !rv.data) return;
  const dur = rv.data["影片"]["長度"] || 1;
  const pct = (t) => (t / dur) * 100;
  const bands = rv.data["色帶"].map((x) => {
    const cls = x["冥想導讀"] ? "calm" : x["人改成老師"] ? "teacher tfix" : x["說話者"] === "老師" ? "teacher" : "stu";
    const style = cls === "stu" ? `;background:${rvStuColor(x["說話者"])}` : "";
    return `<i class="b ${cls}" style="left:${pct(x.start)}%;width:${Math.max(0.12, pct(x.end - x.start))}%${style}"></i>`;
  }).join("");
  const marks = rvItems().map((it) => {
    const t = it["類型"];
    if (rvIsName(t)) return `<i class="m name" style="left:${pct(it.start)}%"></i>`;
    if (t === "重疊") return `<i class="m ov" style="left:${pct(it.start)}%"></i>`;
    if (t === "刪除段落" && it["狀態"] !== "還原") {
      return `<i class="m cut${it["來源"] === "建議" && !it["決定"] ? " pending" : ""}" style="left:${pct(it.start)}%;width:${Math.max(0.3, pct(it.end - it.start))}%"></i>`;
    }
    return "";
  }).join("");
  const io = rv.ed.open ? [rv.ed.a, rv.ed.b].map((t) => (t != null ? `<i class="io" style="left:${pct(t)}%"></i>` : "")).join("") : "";
  const cur = rv.cur && rvItem(rv.cur);
  const curMark = cur ? `<i class="cur" style="left:${pct(cur.start)}%;width:${Math.max(0.3, pct(cur.end - cur.start))}%"></i>` : "";
  el.innerHTML = `<div class="track">${bands}</div>${marks}${curMark}${io}<i class="head" id="rv-head"></i>`;
  rvMovePlayhead();
}

function rvMovePlayhead() {
  const head = document.getElementById("rv-head");
  if (head && rv.video) head.style.left = `${(rv.video.currentTime / (rv.data["影片"]["長度"] || 1)) * 100}%`;
}

function rvRenderLegend() {
  document.getElementById("rv-legend").innerHTML = `
    <span><i class="sw teacher"></i>老師</span><span><i class="sw stu"></i>學員</span><span><i class="sw calm"></i>冥想導讀</span>
    <span class="gap"><i class="sw name"></i>名字</span><span><i class="sw ov"></i>重疊</span><span><i class="sw cut"></i>剪掉（連畫面）</span><span><i class="sw teacher tfix"></i>改成老師</span>`;
}

// ---------------------------------------------------------------------------
// 頂端：進度
// ---------------------------------------------------------------------------

function rvRenderProgress() {
  const p = rv.data["進度"];
  const pct = p["總數"] ? Math.round((p["已確認"] / p["總數"]) * 100) : 0;
  const est = p["推算全部秒數"] != null ? rvHm(p["推算全部秒數"]) : "先確認幾筆";
  document.getElementById("rv-progress").innerHTML = `
    <div class="bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${pct}%"></i></div>
    <span><b>${p["已確認"]}</b>／${p["總數"]} 筆</span><span class="rv-sub">花了 ${rvHm(p["已花秒數"])}　推算整支 ${est}</span>`;
  rvUpdateGo4();
}

// ---------------------------------------------------------------------------
// 開始 AI 修改 → 確認 → 跳第 4 步（09-29 宇軒；10-08 流程簡化：卡片不用全部通過，只看 ② 學員是誰）
// ---------------------------------------------------------------------------

function rvLeft() { return rvItems().filter((x) => !rvDone(x)).length; }

// 「開始 AI 修改」按鈕的狀態（純函式）：只有 ② 還沒做、或 AI 正在跑（唯讀）時不能按；沒看完的卡片照目前的設定做
function rvGo4State(whoLeft, left, readonly) {
  if (readonly) return { disabled: true, title: "AI 正在執行第 4 步" };
  if (whoLeft.length) return { disabled: true, title: `先做完「開始前 4 件事」② 學員是誰：${whoLeft.join("；")}` };
  return { disabled: false, title: left ? `還有 ${left} 張卡片沒看，會照目前的設定做（不擋）` : "卡片都看過了，可以開始 AI 修改" };
}

function rvUpdateGo4() {
  const btn = document.getElementById("rv-go4");
  if (!btn) return;
  const st = rvGo4State(rvWhoLeft(), rvLeft(), !!rv.data["AI執行中"]);
  if (btn.dataset.ro && !st.disabled) return;   // 唯讀時由 rvApplyReadonly 管
  btn.disabled = st.disabled;
  btn.title = st.title;
}

// 開始對話框裡的說明（純函式）：沒看完的卡片幾張、開始前 4 件事 ①③④ 沒做的照預設
const RV_PREP_DEFAULT = { "刪除": "① 建議剪掉的段落不剪", "名字": "③ 名冊上的人已自動換代號，不認得的名字留原聲", "保留原聲": "④ 學員全部重新生成" };
function rvGo4Notes(left, prep) {
  const out = [];
  if (left) out.push(`還有 ${left} 張卡片沒看：照目前的設定做（卡片上的建議）。`);
  const skip = Object.keys(RV_PREP_DEFAULT).filter((k) => !(prep || {})[k]).map((k) => RV_PREP_DEFAULT[k]);
  if (skip.length) out.push(`開始前 4 件事沒做的照預設：${skip.join("；")}。`);
  return out;
}

// 10-08 宇軒：確認視窗字太多 → 只留一句，其他收進「詳細」
const RV_GO4_MAIN = "略過或照建議確認的項目，第 5 步都可以再檢查。要開始 AI 修改嗎？";

async function rvConfirmGo4() {
  if (!rvWhoDone()) { rv.prepOpen = true; rv.prepTab = "學員"; rvRenderMain(); return; }
  if (rv.video && !rv.video.paused) rv.video.pause();
  const notes = rvGo4Notes(rvLeft(), rv.data["開始前確認"]);
  const dlg = document.createElement("dialog");
  dlg.className = "rv-confirm";
  dlg.setAttribute("aria-labelledby", "rv-confirm-title");
  dlg.innerHTML = `
    <h2 id="rv-confirm-title">開始 AI 修改？</h2>
    <p id="rv-confirm-main">${esc(RV_GO4_MAIN)}</p>
    <details class="rv-confirm-more"><summary>詳細</summary>
      ${notes.map((x) => `<p>${esc(x)}</p>`).join("")}
      <p>開始之後，AI 會依序生成老師的名字句子、學員重念，最後組裝成品影片。<b>整支影片會花比較多時間</b>，
        跑的時候電腦不要睡眠；第 4 步看得到每一類做到幾筆。</p>
      <p class="muted">第 4 步的總檢查預設先略過；跑完之後到第 5 步「成品檢查」看結果，「需留意」那一頁列出成品裡還留著原聲、要聽一下的地方。中途有問題可以停下來，已經做好的不會重做；上一支成品在新的組裝做完之前都照樣留著。</p>
    </details>
    <p class="rv-confirm-err" id="rv-confirm-err" role="alert"></p>
    <div class="rv-confirm-btns">
      <button class="ghost" id="rv-confirm-back">回去檢查</button>
      <button class="primary" id="rv-confirm-go">開始修改</button>
    </div>`;
  document.body.appendChild(dlg);
  const close = () => { dlg.close(); dlg.remove(); };
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });   // Esc＝回去檢查
  dlg.querySelector("#rv-confirm-back").addEventListener("click", close);
  dlg.querySelector("#rv-confirm-go").addEventListener("click", async (e) => {
    const go = e.currentTarget;
    go.disabled = true; go.textContent = "開始中…";
    try {
      await apiPost("/api/execute/start", { start: null, end: null, methods: null }, { quiet: true });
    } catch (err) {
      if (!/已經有.*在跑/.test(err.message)) {       // 已經在跑就直接去第 4 步看進度
        dlg.querySelector("#rv-confirm-err").textContent = `還不能開始：${err.message}`;
        go.disabled = false; go.textContent = "開始修改";
        return;
      }
    }
    close();
    location.hash = "#step4";
  });
  dlg.showModal();
  dlg.querySelector("#rv-confirm-back").focus();   // 預設焦點放在「回去檢查」，按 Enter 不會誤觸開始
}

// ---------------------------------------------------------------------------
// 10-08 宇軒（流程簡化）：「全部照建議通過」（後端 review.pass_all）
// ---------------------------------------------------------------------------

function rvPassAllHtml() {
  const left = rvLeft();
  // 1025-2（#292）：旁邊小字說明；按下去先問一次。1026-1（#297）宇軒：改回按鈕樣子，大小跟文字連結差不多
  return `<span class="rv-passlink"><button class="secondary rv-passbtn" id="rv-passall" ${left ? "" : "disabled"} data-tip="有建議、還沒確認的卡片一次照建議確認；建議剪掉、文字裡還有本名、名字換不了代號、人工新增的等等不會幫你按">全部照建議確認</button>
    ${left ? `<span class="rv-meta">還沒確認的 ${left} 筆照 AI 建議（不能自動確認的會留著）</span>` : ""}</span>`;
}

function rvBindPassAll(box) {
  const b = box && box.querySelector("#rv-passall");
  if (b) b.addEventListener("click", rvPassAll);
}

// 一鍵通過之後的摘要對話框內容（純函式）
function rvPassAllMsg(r) {
  const kinds = (r && r["依類型"]) || [];
  return { title: `確認了 ${(r && r["通過"]) || 0} 張`, left: (r && r["還要看"]) || 0,
    lines: kinds.map((k) => `${k["說明"]}：${k["筆數"]} 張`),
    note: (r && r["還要看"]) ? "剩下的不擋「開始 AI 修改」，沒看的照目前的設定做。到「逐筆確認」，篩選選「還沒確認」看得到是哪幾張。" : "卡片都處理好了。" };
}

async function rvPassAll() {
  if (rvReadonly()) return;
  if (!(await uiConfirm({ title: `把還沒確認的 ${rvLeft()} 筆照 AI 建議確認？`, ok: "全部照建議確認", cancel: "先不要",
    message: "建議剪掉、文字裡還有本名、名字換不了代號、人工新增的不會幫你按。確認後第 5 步還可以再檢查。" }))) return;
  const b = document.getElementById("rv-passall");
  if (b) { b.disabled = true; b.textContent = "確認中…"; }
  let r;
  try { r = await apiPost("/api/review/passall", {}); }
  catch (err) { uiErrorAlert({ title: "沒有成功", message: err.message }); if (b) { b.disabled = false; b.textContent = "全部照建議確認"; } return; }
  await rvReload();
  const m = rvPassAllMsg(r);
  const dlg = document.createElement("dialog");
  dlg.className = "rv-confirm";
  dlg.setAttribute("aria-labelledby", "rv-passall-title");
  dlg.innerHTML = `<h2 id="rv-passall-title">${esc(m.title)}${m.left ? `，還有 ${m.left} 張要看` : ""}</h2>
    ${m.lines.length ? `<ul>${m.lines.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <p class="muted">${esc(m.note)}</p>
    <div class="rv-confirm-btns"><button class="primary" id="rv-passall-ok">知道了</button></div>`;
  document.body.appendChild(dlg);
  const close = () => { dlg.close(); dlg.remove(); };
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  dlg.querySelector("#rv-passall-ok").addEventListener("click", close);
  dlg.showModal();
}

function rvRecount() {
  const items = rvItems();
  const p = rv.data["進度"];
  p["已確認"] = items.filter(rvDone).length;
  const passed = items.filter((x) => x["已確認"] && !x["不用處理"]).length;
  const need = items.filter((x) => !x["不用處理"]).length;
  p["推算全部秒數"] = passed && p["已花秒數"] ? Math.round((p["已花秒數"] / passed) * need) : null;
  rvRenderProgress();
  if (typeof navSubSync === "function") navSubSync();   // 審查必修 2：通過最後一筆時左邊 3-2 馬上打勾
}

// ---------------------------------------------------------------------------
// 右欄「目前這一筆」
// ---------------------------------------------------------------------------

function rvVisible() {
  const f = rv.filter;
  return rvItems().filter((x) => f === "全部" ? true : f === "還沒確認" ? !rvDone(x) || rvKey(x) === rv.cur
    : f === "我改過的" ? !!x["改過"] || cvIsKept(x) : x["類型"] === f);
}

function rvRenderCard() {
  const box = document.getElementById("rv-right");
  const it = rv.cur && rvItem(rv.cur);
  if (!it) {
    box.innerHTML = `<div class="rv-card empty"><p>沒有要處理的項目。</p></div>`;
    return;
  }
  const all = rvItems();
  const idx = all.findIndex((x) => rvKey(x) === rv.cur);
  const state = it["類型"] === "名字" && it["老師整段"] && rvNotName(it) ? `<span class="rv-state ok">✓ 不用改：這一段保留老師原聲（再按一次取消）</span>`
    : it["類型"] === "名字" && rvNotName(it) ? `<span class="rv-state ok">✓ 不是名字（以後也不抓），照原音保留${helpTip("抓錯了、這裡沒有人名。這個寫法以後每一集都不會再被抓成名字；再按一次「不是名字（以後也不抓）」取消。")}</span>`   // 10-16 #225：說明收進問號
    : rvInCut(it) ? `<span class="rv-state ok">✓ 這段會剪掉${it["剪掉的片段"] ? "" : helpTip("聲音和畫面都拿掉。要保留這一段：到蓋住這裡的那一筆「剪掉」按「這段不要改」。")}</span>${it["剪掉的片段"] && !it["退回"] ? ` <button class="ghost small" id="rv-uncut">取消剪掉（還原這一段）</button>` : ""}`
    : it["涵蓋"] ? `<span class="rv-state ok">✓ 已由〈${esc(it["涵蓋"]["名稱"])}〉涵蓋：這一處會跟著那一筆整段換掉，不用另外選</span> <button class="ghost small" id="rv-gocover">跳到那一筆</button>`
    : it["不用處理"] ? `<span class="rv-state skip">不用處理：${esc(it["不用處理"])}</span>`
    : it["已確認"] && it["還缺"] ? `<span class="rv-warnline">按過確認，但還缺東西（見上面）</span>`
    : "";   // 10-16 #225：「✓ 已通過」拿掉，按鈕已經寫了
  const sug = it["建議"] || {};
  const chosen = rvChosen(it);
  const changed = chosen && sug["做法"] && chosen !== sug["做法"] && it["類型"] !== "學員段落";
  const w0 = it["整句"];
  const when = it["類型"] === "名字" && w0 && !it["老師整段"]   // 10-01：名字卡片寫重念範圍（不再只寫名字那 0.3 秒）
    ? `重念範圍 ${rvFmt(w0.start, 1)}–${rvFmt(w0.end, 1)}` : `${rvFmt(it.start, 1)}–${rvFmt(it.end, 1)}`;   // 10-16 #225 宇軒：「（名字在…）」拿掉，保留「重念範圍」四個字
  const lack = it["還缺"] ? `<p class="rv-warnline rv-lack">還缺：${esc(it["還缺"])}。${it["已確認"] ? "（之前按過確認，但補好之前第 4 步不能開始）" : ""}按「改做法」補好。</p>` : "";
  // 10-01 第三批 5：第 5 步要重做的，卡片上寫原因（重做完就消失）。10-15 總檢查修正（1015-7）：字改「第 5 步要重做」
  // （資料欄位 第5步退回 照舊；後端改讀 needs.redo_cards，跨版本卡、沿用卡按的也看得到）
  const back = it["第5步退回"] ? `<p class="rv-warnline rv-back5">第 5 步要重做：${esc(it["第5步退回"].join("；"))}</p>` : "";
  const nameSkip = it["類型"] === "名字" && (rvNotName(it) || rvInCut(it));   // 10-16 #225：不會重念的名字卡不提醒縮範圍
  const coverNote = back + lack + (nameSkip ? "" : rvEdgeHtml(it)) + (it["涵蓋消失"] ? `<p class="rv-warnline">原本由〈${esc(it["涵蓋消失"]["名稱"] || it["涵蓋消失"].id)}〉涵蓋，現在沒有了（那一筆改了時間、做法或被還原），請重新看。</p>`
    : it["涵蓋待通過"] ? `<p class="rv-note">這一處整個落在〈${esc(it["涵蓋待通過"]["名稱"])}〉裡；那一筆確認之後，這一處就自動算處理好。</p>` : "");
  const kept = it["類型"] === "改成老師";   // 沒有要確認的事：不放「確認」「改做法」，原位放改回學員
  const others = cvToolBtnsHtml(it, false, kept).trim();
  const idText = rvIdText(it);
  box.innerHTML = `
    <article class="rv-card" data-key="${esc(rv.cur)}">
      <div class="rv-cardnav">
        <button class="ghost small" id="rv-prev" aria-label="上一筆">〈 上一筆</button>
        <span class="rv-count">第 ${idx + 1}／${all.length} 筆</span>
        <button class="ghost small" id="rv-next" aria-label="下一筆">下一筆 〉</button>
      </div>
      <header>
        ${rvChip(it)}${cvTagsHtml(it)}${it["人工新增"] ? `<span class="rv-tag">人工新增</span>` : ""}${it["代號改過"] ? `<span class="rv-tag warn">代號改過，請再看一次</span>` : ""}
        <span class="rv-when"${idText ? ` title="${esc(`編號 ${idText}（跟 AI 助手溝通用）`)}"` : ""}>${esc(when)}</span>${rvPlayOnlyHtml(it)}
      </header>
      ${cvUndoHtml(it)}${cvUnsplitHtml(it)}
      ${rvInCut(it) || kept ? "" : `<div class="rv-sug">
        <p class="what">AI 建議：${esc(rvSuggestText(it))}</p>
        <p class="why">${esc(sug["原因"] || "")}</p>
        ${changed ? `<p class="mine">改成：${esc(rvHowLabel(chosen))}</p>` : ""}
      </div>`}
      <div class="rv-body">${coverNote}${rvBodyHtml(it, { hidden: !rv.open })}${rvAlignLine(it)}</div>
      ${kept ? `<div class="rv-statebox"><span class="rv-state ok">✓ 已處理：保留老師原聲</span></div>` : state ? `<div class="rv-statebox">${state}</div>` : ""}
      ${kept ? `<div class="rv-actions rv-decide">${cvBackStudentHtml(it)}</div>` : `<div class="rv-actions rv-decide">
        <button class="primary rv-big" id="rv-pass" data-tip="已確認的再按一次會取消">${rvInCut(it) || it["涵蓋"] ? "✓ 已處理" : it["已確認"] ? "✓ 已確認" : rvPassCuts(it) ? "確認（這一段會整段剪掉，畫面也剪）" : "確認"}<kbd>Enter</kbd></button>
        <button class="ghost rv-big" id="rv-change" aria-expanded="${rv.open}">改做法<kbd>E</kbd></button>
      </div>`}
      ${cvNowHtml(it)}
      ${others ? `<div class="rv-others"><span class="rv-meta">其他：</span>${others}</div>` : ""}
      <div class="rv-more" id="rv-more" ${rv.open ? "" : "hidden"}>${rvMoreHtml(it)}</div>
    </article>`;
  if (!kept) {
    document.getElementById("rv-pass").addEventListener("click", () => rvPass());
    document.getElementById("rv-change").addEventListener("click", rvToggleMore);
  }
  cvBindTools(it);   // 10-15 第5步2.0 第2段：工具按鈕的動作在 cards.js（第 5 步共用）
  cvBindUndo(it);
  document.getElementById("rv-prev").addEventListener("click", () => rvStep(-1));
  document.getElementById("rv-next").addEventListener("click", () => rvStep(1));
  cvBindPlayShrink(it);
  cvBindPad("rv-pad");   // 前後多聽 2 秒：在卡片上「聽這一段」右邊（跟第 5 步一樣，1025-2 宇軒 10-25）
  rvBindBody(it);
  rvBindOutQ(it);
  rvBindMore(it);
  rvRenderTimeline();
}

// ---------------------------------------------------------------------------
// 10-01 第三批 14：學員段落切短之後，句子切在段落外面、沒被處理蓋到的那幾秒：「是誰的聲音？」
// 切的當下跳出來問（rvAskNewOutside），卡片上也一直看得到、可以改；答案存在覆核決定的「段落外答案」
// ---------------------------------------------------------------------------

function rvPrefill(kind, a, b, who, note) {   // 帶去「新增修改」面板，起訖先填好（還沒存，要按新增）
  Object.assign(rv.ed, { open: true, id: null, label: null, kind, a: Math.round(a * 100) / 100, b: Math.round(b * 100) / 100,
    who: who || rv.ed.who, result: note ? { error: note } : null, whole: false });
  rvRenderIO();
  rvRenderTimeline();
  const box = document.getElementById("rv-io");
  if (box) box.scrollIntoView({ block: "nearest" });
}

// 切的當下就問：切完重新讀資料後，新冒出來、還沒回答的那幾秒跳出來問（一次一段）
function rvAskNewOutside(before) {
  const fresh = [];
  for (const it of rvItems()) for (const q of it["段落外"] || []) if (!q["答案"] && !before.has(`${q["鍵"]}|${q.start}|${q.end}`)) fresh.push([it, q]);
  if (!fresh.length) return;
  const [it, q] = fresh[0];
  const dlg = document.createElement("dialog");
  dlg.className = "rv-confirm";
  dlg.setAttribute("aria-labelledby", "rv-out-title");
  dlg.innerHTML = `<h2 id="rv-out-title">切在外面的這幾秒是誰的聲音？</h2>
    <p>〈${esc(rvWho(it["說話者"]))}〉這一段：${q["整句"] ? "原本屬於這一段的一句" : "原本那一句"}有 ${esc(rvFmt(q.start, 1))}–${esc(rvFmt(q.end, 1))}（${(q.end - q.start).toFixed(1)} 秒）落在段落外面，沒有任何處理蓋到。</p>
    <p><button class="ghost small" id="rv-out-play">聽這一段</button>${cvPadHtml("rv-out-pad")}</p>
    <div class="rv-out-btns">${RV_OUT.map(([v, label]) => `<button class="ghost" data-v="${esc(v)}">${esc(label)}</button>`).join("")}
      <button class="ghost" data-v="">先不回答</button></div>
    <p class="rv-meta">先不回答的話，第 4 步總檢查會列出這幾秒；卡片上也可以之後再回答。</p>`;
  document.body.appendChild(dlg);
  const close = () => { dlg.close(); dlg.remove(); };
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  // 10-15 前後 2 秒開關統一（1015-5）：以前寫死前後 0.3 秒；改照開關（視窗蓋住卡片，所以這裡也放一顆，跟卡片上那顆同一個狀態）
  dlg.querySelector("#rv-out-play").addEventListener("click", () => { const [a, b] = cvPadRange(q.start, q.end); rv.stopAt = b; rvSeek(a, true); });
  cvBindPad("rv-out-pad", dlg);
  dlg.querySelectorAll("[data-v]").forEach((b) => b.addEventListener("click", async () => {
    close();
    const key = rvKey(it);
    if (b.dataset.v) await rvAnswerOutside(it, q, b.dataset.v);
    if (rvItem(key)) { rv.cur = key; rvRenderCard(); rvMarkListRow(true); }
    rvAskNewOutside(new Set([...before, `${q["鍵"]}|${q.start}|${q.end}`]));   // 下一段
  }));
  dlg.showModal();
}

function rvToggleMore() {
  rv.open = !rv.open;
  const m = document.getElementById("rv-more");
  if (m) m.hidden = !rv.open;
  const sr = document.getElementById("rv-splitrow");   // 11-27 #308：打字框下面的切開按鈕跟著「改做法」開合
  if (sr) sr.hidden = !rv.open;
  const b = document.getElementById("rv-change");
  if (b) b.setAttribute("aria-expanded", String(rv.open));
  if (rv.open && m) { const f = m.querySelector("input, select, textarea"); if (f) f.focus({ preventScroll: true }); }
}

// ---------------------------------------------------------------------------
// 存檔
// ---------------------------------------------------------------------------

function rvRefreshSug() {   // 改了做法：只更新建議框下面的「改成」那一行，不重畫整張卡（展開的選項保持開著）
  const it = rvItem(rv.cur);
  const box = document.querySelector(".rv-sug");
  if (!it || !box) return;
  const chosen = rvChosen(it), sug = (it["建議"] || {})["做法"];
  let mine = box.querySelector(".mine");
  if (chosen && sug && chosen !== sug) {
    if (!mine) { mine = document.createElement("p"); mine.className = "mine"; box.appendChild(mine); }
    mine.textContent = `改成：${rvHowLabel(chosen)}`;
  } else if (mine) mine.remove();
  rvRenderList();
}

// #309：幾段一起改成老師時，裡面有沒有逐字稿句子的段落（那種改了退不回）
function rvLooseNote(match) {
  const n = cvItems().filter((t) => t["類型"] === "學員段落" && t["沒有句子"] && match(t)).length;
  return n ? `\n\n其中 ${n} 段沒有逐字稿句子。${CV_NO_WAY_BACK}` : "";
}

async function rvPass() {
  const it = rv.cur && rvItem(rv.cur);
  if (!it || rvReadonly()) return;
  const t = it["類型"];
  const undo = !!it["已確認"];
  const act = (b) => cvUndoable(it, undo ? "取消確認" : "確認", b);
  try {
    if (rvInCut(it) || it["涵蓋"] || t === "改成老師") return;   // 不用按：已經處理好
    if (rvPassCuts(it)) {
      // 09-29 宇軒：不重要的短句，通過＝剪掉這段（聲音和畫面都拿掉，不用生成）；10-01：先確認、記下是哪一段剪的（可以取消）
      if (!(await uiConfirm({ title: `確認＝把 ${rvFmt(it.start, 1)}–${rvFmt(it.end, 1)} 整段剪掉`, danger: true, ok: "剪掉這段", cancel: "留下這段",
        message: "聲音和畫面都拿掉，影片會變短。\n要留下這段：按「留下這段」，再到「改做法」選「學員重念」。" }))) return;
      await cvPost("/api/review/cut", cvUndoable(it, "確認", { start: it.start, end: it.end, "備註": "不重要的短句（確認＝剪掉）", "來源段落": it.id }));
      await rvReload();
      return;
    }
    if (t === "學員段落") {
      const ta = document.getElementById("rv-text");
      const text = ta ? ta.value.trim() : ((it["已確認"] ? it["校對稿"] : it["建議稿"]) || "");   // 10-16 #225：落在剪掉片段裡的卡沒有輸入框
      await cvPost("/api/turns/save", act({ id: it.id, "校對稿": text, "已確認": !undo }));
      it["校對稿"] = it["建議稿"] = text;
      it["換過的字"] = [];
    } else if (rvIsName(t)) {
      const body = { id: it.id, "做法": it["做法"], "已確認": !undo };
      const say = document.getElementById("rv-namesay");   // 09-30：要重念的句子跟通過一起存（不然剛改的字還沒存到就先檢查了）
      if (t === "名字" && say && !undo) {
        const v = say.value.trim();
        const same = v === (say.dataset.auto || "").trim() || v === ((it["整句"] || {})["原文"] || "").trim();
        body["改稿"] = same ? "" : v;   // 沒改（還是原文）不算人改過：原文裡可能還有本名
        if (it["整句"]) it["整句"]["改稿"] = body["改稿"];
      }
      await cvPost(t === "名字" ? "/api/review/name" : "/api/review/stuname", act(body));
    } else if (t === "重疊") {
      const how = rvChosen(it);
      const ar = how === "兩邊都重生成" ? "照原位置疊著" : (it["排法"] || (it["建議"] || {})["排法"] || "前後排開");
      await cvPost("/api/review/overlap", act(undo ? { id: it.id, "已確認": false }
        : { id: it.id, "做法": how, "排法": ar, "已確認": true }));
      it["做法"] = how;
    } else if (t === "刪除段落" && it["來源"] === "建議") {
      if (undo) { uiAlert({ title: "用「改做法」改", message: "按錯了用「退回上一步」；要換做法用「改做法」選剪掉或不剪" }); return; }
      await cvPost("/api/review/cutsuggest", act({ id: it.id, "決定": rvChosen(it) }));
      await rvReload();
      return;
    } else {
      return;   // 手動加的刪除段落、局部消音本來就算確認過
    }
  } catch (err) { uiErrorAlert({ title: "沒有成功", message: err.message }); return; }
  it["已確認"] = !undo;
  rv.lastActivity = Date.now();
  if (document.activeElement && document.activeElement.blur) document.activeElement.blur();   // 通過＝打完字了，之後播到下一筆會自動換
  rvRecount();
  rvRenderCard();
  rvRenderList();
}

// ---------------------------------------------------------------------------
// 下半部：篩選列＋清單
// ---------------------------------------------------------------------------

function rvRenderList() {
  const lower = document.getElementById("rv-lower");
  const items = rvItems();
  const count = (f) => f === "全部" ? items.length : f === "還沒確認" ? items.filter((x) => !rvDone(x)).length
    : f === "我改過的" ? items.filter((x) => x["改過"] || cvIsKept(x)).length : items.filter((x) => x["類型"] === f).length;
  const rows = rvVisible().map((it) => {
    const key = rvKey(it);
    const st = key === rv.cur ? `<span class="st now">目前</span>` : rvInCut(it) ? `<span class="st ok" title="落在剪掉的片段裡">✓ 確認</span>`
      : it["涵蓋"] ? `<span class="st ok" title="已由〈${esc(it["涵蓋"]["名稱"])}〉涵蓋">✓ 已涵蓋</span>`
      : it["涵蓋消失"] ? `<span class="st warn" title="原本由〈${esc(it["涵蓋消失"]["名稱"] || "")}〉涵蓋，現在沒有了">請重新看</span>`
      : it["還缺"] ? `<span class="st warn" title="${esc(it["還缺"])}">還缺</span>`
      : it["不用處理"] ? `<span class="st skip">不用處理</span>`
      : it["已確認"] ? `<span class="st ok">✓ 確認</span>` : `<span class="st">—</span>`;
    const chosen = rvChosen(it);
    const sug = rvInCut(it) ? "已剪掉（連畫面）" : it["涵蓋"] ? `跟著〈${it["涵蓋"]["名稱"]}〉換掉` : it["類型"] === "學員段落" ? ((it["建議"] || {})["做法"] === "刪除這段" && !it["短句保留"] ? "剪掉這段（連畫面）" : "學員重念")
      : rvHowLabel(chosen) || rvSuggestText(it);
    return `<li class="${key === rv.cur ? "cur" : ""} ${rvDone(it) ? "done" : ""}" data-key="${esc(key)}" tabindex="-1">
      <span class="tm">${esc(rvFmt(it.start))}</span>
      <span class="ty">${rvChip(it)}</span>
      <span class="tx">${(it["段落外"] || []).some((q) => !q["答案"]) ? `<span class="rv-tag warn">段落外面有幾秒還沒回答</span>` : ""}${it["第5步退回"] ? `<span class="rv-tag warn" title="${esc(it["第5步退回"].join("；"))}">第 5 步要重做</span>` : ""}${it["人工新增"] ? `<span class="rv-tag">人工新增</span>` : ""}${cvIsKept(it) ? `<span class="rv-tag">不改</span>` : it["改過"] ? `<span class="rv-tag">已改過</span>` : ""}${it["代號改過"] ? `<span class="rv-tag warn">代號改過，請再看一次</span>` : ""}${esc(rvPreview(it))}</span>
      <span class="sg">${esc(sug)}</span>
      ${st}</li>`;
  }).join("");
  // 1025-2（#293）：篩選只顯示有筆數的（目前選中的、「全部」不管幾筆都留著）；上方那組重複入口拿掉；
  // 「另外有 N 處重疊自動跳過」搬進「設定」（那裡本來就有完整的清單與救回）
  // 1026-1（#297）宇軒：老師在逐筆確認找不到「全部照建議通過」→ 篩選列右邊補回（3-1 那顆照舊）
  lower.innerHTML = `
    <div class="rv-listbar">
      <nav class="rv-filters" aria-label="篩選">${RV_FILTERS.filter(([f]) => f === "全部" || f === rv.filter || count(f) > 0).map(([f, label]) =>
        `<button class="${rv.filter === f ? "on" : ""}" data-f="${esc(f)}">${esc(label)} <span>${count(f)}</span></button>`).join("")}</nav>
      <span class="spacer"></span>${rvPassAllHtml()}</div>
    <ol class="rv-list" id="rv-list">${rows || `<li class="empty">這個篩選沒有項目。</li>`}</ol>`;
  lower.querySelectorAll(".rv-filters button").forEach((b) => b.addEventListener("click", () => { rv.filter = b.dataset.f; rvRenderList(); }));
  rvBindPassAll(lower);
  lower.querySelectorAll(".rv-list li[data-key]").forEach((li) => li.addEventListener("click", () => rvSelect(li.dataset.key)));
  rvMarkListRow(true);
}

function rvMarkListRow(scroll) {
  const list = document.getElementById("rv-list");
  if (!list) return;
  list.querySelectorAll("li.cur").forEach((li) => {
    li.classList.remove("cur");
    const st = li.querySelector(".st.now");
    if (st) { const it = rvItem(li.dataset.key); st.className = "st"; st.textContent = it && it["不用處理"] ? "不用處理" : it && it["已確認"] ? "✓ 確認" : "—"; if (it && it["已確認"]) st.classList.add("ok"); }
  });
  const li = rv.cur && list.querySelector(`li[data-key="${CSS.escape(rv.cur)}"]`);
  if (!li) return;
  li.classList.add("cur");
  const st = li.querySelector(".st");
  if (st) { st.className = "st now"; st.textContent = "目前"; }
  if (scroll) {   // 只捲清單自己，不捲整頁
    const top = li.offsetTop - list.offsetTop, bottom = top + li.offsetHeight;
    if (top < list.scrollTop || bottom > list.scrollTop + list.clientHeight) list.scrollTop = Math.max(0, top - list.clientHeight / 3);
  }
}

// ---------------------------------------------------------------------------
// 開始前 4 件事
// ---------------------------------------------------------------------------

const RV_PREP = [["刪除", "① 建議刪除段落"], ["學員", "② 辨識學員聲音是誰"], ["名字", "③ 辨識其他名稱如何替換"], ["保留原聲", "④ 誰保留原聲"]];   // 09-29 宇軒：刪除先做，學員是誰才看得出誰只在要刪的段落裡

// 1025-2（#292）：3-1 不再用右欄的總表；四件事改成上方一排小步驟（在 rvRenderPrep 畫），右欄清空（版面上是縮小的播放器）
const RV_PREP_SHORT = { "刪除": "① 建議刪除段落", "學員": "② 學員是誰", "名字": "③ 其他名字", "保留原聲": "④ 誰保留原聲" };

function rvRenderPrepSide() {
  const box = document.getElementById("rv-right");
  if (box) box.innerHTML = "";
  rvApplyReadonly();
}

// 從 3-1 進逐筆確認（最後一件好了、或按「開始逐筆確認」）
function rvStartCards() {
  rv.prepOpen = false;
  if (!rv.cur || rvDone(rvItem(rv.cur) || {})) rv.cur = rvFirstPending();
  rvRenderMain();
  if (rv.cur) rvSelect(rv.cur);
}

// 09-30：每一件底下還沒處理的（後端 review.prep_pending）；有的話不能標完成
function rvPrepLeft(k) { return ((rv.data["開始前待處理"] || {})[k]) || []; }

function rvRevertedHtml() {   // 讀資料時冒出新項目、自動改回還沒做的（只提醒這一次）
  const back = rv.data["開始前自動改回"] || [];
  if (!back.length) return "";
  const labels = back.map((k) => (RV_PREP.find((x) => x[0] === k) || [k, k])[1]);
  return `<p class="rv-warnline">${esc(labels.join("、"))} 底下冒出新的項目（例如 ① 改成不刪、拆開學員），自動改回「還沒做」，再看一次。</p>`;
}

function rvRenderPrep() {
  const lower = document.getElementById("rv-lower");
  const k = rv.prepTab;
  const p = rv.data["開始前確認"];
  const done = p[k];
  let body = "";
  if (k === "學員") body = rvPrepPeopleHtml();
  else if (k === "名字") body = rvPrepNamesHtml();
  else if (k === "保留原聲") body = rvPrepVoiceHtml();
  else body = rvPrepCutHtml();
  const label = RV_PREP.find((x) => x[0] === k)[1];
  const idx = RV_PREP.findIndex((x) => x[0] === k), last = idx === RV_PREP.length - 1;
  const left = rvPrepLeft(k);
  const whoOk = rvWhoDone();
  const chips = RV_PREP.map(([kk]) => `<button class="rv-pchip${rv.prepTab === kk ? " on" : ""}${p[kk] ? " ok" : ""}" data-tab="${esc(kk)}" aria-pressed="${rv.prepTab === kk}">${esc(RV_PREP_SHORT[kk])}${p[kk] ? " ✓" : ""}</button>`).join("");
  // 每件底部一顆主要按鈕：還沒做＝「這一件好了 → 下一件」（最後一件好了就接著「開始逐筆確認」）；做完了＝「下一件 →」（最後一件＝「開始逐筆確認 →」），改回還沒做用小字
  const main = done
    ? (last ? `<button class="primary" id="rv-start" ${whoOk ? "" : "disabled"}>開始逐筆確認 →</button>` : `<button class="primary" id="rv-prepnext">下一件 →</button>`)
    : `<button class="primary" id="rv-prepdone" ${left.length ? "disabled" : ""}>${last ? (whoOk ? "這一件好了，開始逐筆確認 →" : "這一件好了") : "這一件好了 → 下一件"}</button>`;
  lower.innerHTML = `<section class="rv-prep">
      <p class="rv-meta">先把整體定下來，逐筆確認的時候就不用再想。${whoOk ? (rvPrepDone() ? "" : "①③④ 沒做的照預設，不擋。") : "② 學員是誰一定要做；①③④ 沒做的照預設。"}</p>
      ${rvRevertedHtml()}
      <nav class="rv-prepchips" aria-label="開始前 4 件事">${chips}</nav>
      <h2>${label}</h2>${body}
      <div class="rv-actions rv-prepact">${main}
        ${done ? `<button class="linkish rv-small" id="rv-prepundo">這一件改回還沒做</button>` : ""}
        ${!done && left.length ? `<span class="rv-warnline" id="rv-prepwhy">還不能標完成：${esc(left.join("；"))}</span>` : `<span class="rv-warnline" id="rv-prepwhy"></span>`}
        ${done && last && !whoOk ? `<span class="rv-meta">② 學員是誰做完才能開始</span>` : ""}
        <span class="spacer"></span>${rvPassAllHtml()}</div>
    </section>`;
  lower.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => { rv.prepTab = b.dataset.tab; rvRenderPrepSide(); rvRenderPrep(); }));
  rvBindPassAll(lower);
  const setDone = async (want) => {
    let r;
    try { r = await apiPost("/api/review/prep", { "項目": k, "完成": want }, { quiet: true }); }
    catch (err) { const w = document.getElementById("rv-prepwhy"); if (w) w.textContent = err.message; if (!/還不能標完成/.test(err.message)) showSaveError(err.message); return false; }
    rv.data["開始前確認"] = r["開始前確認"];
    return true;
  };
  const doneBtn = document.getElementById("rv-prepdone");
  if (doneBtn) doneBtn.addEventListener("click", async () => {
    if (!(await setDone(true))) return;
    if (last && rvWhoDone()) { if (typeof navSubSync === "function") navSubSync(); rvStartCards(); return; }
    const next = RV_PREP.slice(idx + 1).concat(RV_PREP).find((x) => !rv.data["開始前確認"][x[0]]);
    if (next) rv.prepTab = next[0];
    rvRenderPrepSide(); rvRenderPrep();
    if (typeof navSubSync === "function") navSubSync();   // 審查必修 2：標完最後一件時左邊 3-1 馬上打勾
  });
  const undo = document.getElementById("rv-prepundo");
  if (undo) undo.addEventListener("click", async () => {
    if (!(await setDone(false))) return;
    rvRenderPrepSide(); rvRenderPrep();
    if (typeof navSubSync === "function") navSubSync();
  });
  const nextBtn = document.getElementById("rv-prepnext");
  if (nextBtn) nextBtn.addEventListener("click", () => { rv.prepTab = RV_PREP[idx + 1][0]; rvRenderPrepSide(); rvRenderPrep(); });
  const start = document.getElementById("rv-start");
  if (start) start.addEventListener("click", rvStartCards);
  rvBindPrep(lower);
  rvApplyReadonly();
}

function rvSegsOf(who) { return rvItems().filter((x) => x["類型"] === "學員段落" && x["說話者"] === who); }

function rvPrepPeopleHtml() {
  // 09-29 宇軒：改成左右兩欄。左：照聲音特徵分出來的每一位，試聽＋選本名（最後一個選項是老師）；右：每個本名在這支影片用哪個代號
  const people = Object.entries(rv.data["學員"] || {});
  if (!people.length) return `<p class="rv-meta">${rv.data["有段落"] ? "這支影片沒有學員段落。" : "還沒有段落分析結果：先跑完第 1 步影片分析。"}</p>`;
  const tp = rv.data["學員資料"] || {};
  const codes = rv.data["代號選項"] || [];
  const reals = tp["本名選項"] || [];
  const teacher = tp["老師名稱"] || "老師";
  const rosterCode = tp["名冊代號"] || {};
  const nameCode = tp["本名代號"] || {};
  // 09-29 宇軒：只在結尾道別這類要刪的段落裡講話的，收到最下面，不用判斷
  const cutOnly = people.filter(([, p]) => p["都會刪掉"]);
  const left = people.filter(([, p]) => !p["都會刪掉"]).map(([n, p]) => {
    const others = people.filter(([m]) => m !== n).map(([m]) => `<option value="${esc(m)}">${esc(m)}</option>`).join("");
    // 09-29：這一集被叫到的名字（第 1 步人名清單，依次數）排最前面；名冊上其他人放後面；最後是老師
    const called = tp["這一集的名字"] || [];
    const calledSet = new Set(called.map((c) => c["名字"]));
    const opt = (r, label) => `<option value="${esc(r)}" ${p["本名"] === r ? "selected" : ""}>${esc(label || r)}</option>`;
    const realOpts = ['<option value="">（還沒指定）</option>']
      .concat(called.length ? [`<optgroup label="這一集被叫到的名字">${called.map((c) => opt(c["名字"], `${c["名字"]}（${c["次數"]} 次${c["名冊上有"] ? "" : "・名冊上沒有"}）`)).join("")}</optgroup>`] : [])
      .concat([`<optgroup label="${called.length ? "名冊上其他人" : "名冊"}">${reals.filter((r) => !calledSet.has(r)).map((r) => opt(r)).join("")}</optgroup>`])
      .concat([`<option value="__unknown" ${p["本名未知"] ? "selected" : ""}>不知道是誰（照樣換聲音）</option>`])   // 09-29 宇軒
      .concat([`<option value="${esc(teacher)}">${esc(teacher)}（這位其實是老師）</option>`]).join("");
    const segs = rvSegsOf(n);
    const split = rv.splitOpen === n ? `<div class="rv-splitbox">
        <p class="rv-meta">勾選其實是另一個人的段落，按「改成新的一位學員」；其實是老師在講話的，按「勾的改成老師」（全部勾＝這一位整個都是老師）。</p>
        <ul>${segs.map((sg) => `<li><label class="rv-check"><input type="checkbox" class="rv-splitck" value="${esc(sg.id)}">
          <span class="tm">${esc(rvFmt(sg.start))}</span> ${esc((sg["建議稿"] || "").slice(0, 36))}</label>
          <button class="ghost small rv-segplay" data-t="${sg.start}">試聽</button></li>`).join("")}</ul>
        <button class="primary small" id="rv-splitgo" data-person="${esc(n)}">改成新的一位學員</button>
        <button class="ghost small" id="rv-toteacher" data-person="${esc(n)}">勾的改成老師</button>
        <button class="ghost small" id="rv-splitcancel">取消</button></div>` : "";
    const voiceMismatch = (rv.data["聲線性別不一致"] || {})[n];   // 1204-1（#326）：代號性別跟聲線性別不同，只提示、不改聲線
    return `<li class="rv-person">
      <div class="nm"><i class="dot" style="background:${rvStuColor(n)}"></i><b>${esc(n)}</b><span class="rv-meta">${esc(rvFmt(p["秒數"]))}，${p["段數"]} 段</span></div>${voiceMismatch ? `<p class="rv-meta rv-voicemismatch">提示：${esc(voiceMismatch)}（聲線照聲音配，要換自己改）</p>` : ""}${rvBlankLine(n, p["本名"])}
      <div class="ctl">
        <button class="ghost small rv-sample" data-person="${esc(n)}">試聽</button>
        <label>本名 <select class="rv-real" data-person="${esc(n)}">${realOpts}</select></label>
        ${rvVoiceSelect(n, p)}
      </div>
      <details class="rv-more-ctl"><summary>其他（合併、拆開）</summary><div class="ctl">
        ${others ? `<label>跟誰是同一人 <select class="rv-mergeto" data-person="${esc(n)}"><option value="">—</option>${others}</select></label>` : ""}
        <button class="ghost small rv-splitopen" data-person="${esc(n)}" data-tip="一位其實是兩個人、或有幾段其實是老師">拆開／有幾段其實是老師</button>
      </div></details>${split}</li>`;
  }).join("") + (cutOnly.length ? `<li class="rv-person"><details><summary class="rv-meta">只在要刪的段落裡講話（${cutOnly.length} 位：${esc(cutOnly.map(([n]) => n).join("、"))}），不用判斷</summary>
      <p class="rv-meta">例如結尾跟老師說再見。這幾段會整段刪掉；如果在「① 建議刪除段落」改成不刪，他們會回到上面。</p>
      <div class="ctl">${cutOnly.map(([n]) => `<button class="ghost small rv-sample" data-person="${esc(n)}">試聽 ${esc(n)}</button>`).join("")}</div></details></li>` : "");
  const chosen = [...new Set(people.map(([, p]) => p["本名"]).filter(Boolean))];
  const right = chosen.length ? chosen.map((r) => {
    const cur = (rv.data["這一集代號"] || {})[r] || nameCode[r] || "";
    const who = people.filter(([, p]) => p["本名"] === r).map(([n]) => n).join("、");
    const opts = rvCodeOpts(cur, "（還沒指定）") + '<option value="__new">新的代號…</option>';
    const notInRoster = !reals.includes(r);
    const auto = cur && (rv.data["代號自動配未改過"] || {})[r] === cur;   // 10-07：選了本名當場自動配的（算決定好，人一改就拿掉標示）
    return `<li class="rv-person"><div class="nm"><b>${esc(r)}</b><span class="rv-meta">${esc(who)}${notInRoster ? "・名冊上沒有，選了代號會加進名冊" : ""}</span></div>
      <div class="ctl"><label>代號 <select class="rv-namecode" data-real="${esc(r)}">${opts}</select></label>
        ${auto ? rvAutoTag((rv.data["自動配依據"] || {})[r], "程式自動配的，不用改就不用動") : ""}
</div></li>`;
  }).join("") : `<li class="rv-meta">左邊選了本名之後，這裡會列出來。</li>`;
  // 10-16 #225 宇軒：上面那一大段說明收進兩欄標題旁的問號
  return `${rvDupHtml()}${rvEnglishCodesHtml()}${rvAutoHtml()}
    <div class="rv-people2"><div><h4>照聲音特徵分出來的人${helpTip(`<ul><li>這裡是照聲音特徵分出來的「學員 1、2⋯⋯」：試聽後選他的本名（最上面是這一集被叫到的名字）。</li><li>聲音其實是老師的，選「${esc(teacher)}」。</li><li>聽得出是另一個人、但不知道本名的，選「不知道是誰」（照樣換聲音，不用代號）。</li></ul>`)}</h4><ul class="rv-people">${left}</ul></div>
      <div><h4>本名 → 這支影片的代號${helpTip("每個本名在這支影片換成哪個代號。只影響這一集；老師講到他的名字、學員稿子裡的名字，都會照這裡換。")}</h4><ul class="rv-people">${right}</ul></div></div>`;
}

// 09-30 宇軒：學員聲線依男女自動輪流（男 1、男 2⋯／女 1、女 2⋯，女 5 不用），每位不同；這裡顯示、可以改
function rvVoiceSelect(n, p) {
  if (p["聲音"] === "保留原聲") return `<span class="rv-meta">保留原聲，不用聲線</span>`;
  const v = p["聲線"] || {};
  const opts = rv.data["聲線選項"] || {};
  const all = [...(opts["男"] || []), ...(opts["女"] || [])];
  if (!all.length) return "";
  const cur = v["名稱"] || "";
  const auto = cur ? (v["人選的"] ? `改回自動配${v["自動配原本"] ? `（${v["自動配原本"]}）` : ""}` : `自動配（${cur}）`) : "開始生成時自動配";
  const og = (g) => (opts[g] || []).length ? `<optgroup label="${g}聲">${opts[g].map((x) => `<option value="${esc(x)}" ${v["人選的"] && x === cur ? "selected" : ""}>${esc(x)}</option>`).join("")}</optgroup>` : "";
  return `<label title="${esc(v["依據"] || "")}">聲線 <select class="rv-voicepick" data-person="${esc(n)}">
    <option value="" ${v["人選的"] ? "" : "selected"}>${esc(auto)}</option>${og("男")}${og("女")}</select></label>`;
}

// 10-02 第七批：代號選單分女男、只顯示中文（後端 epcodes.code_groups）；這一集用到的其他代號放最後
// 10-07：已經給別人的標「（已給某某）」，跟名冊或人名清單上的名字一樣的標「（撞名）」
function rvCodeNote(cur) {
  const map = rv.data["代號對照"] || {};
  const given = map["代號給了"] || {};
  const clash = map["撞名"] || {};
  return (c) => c === cur ? "" : (given[c] || []).length ? `（已給${given[c].join("、")}）` : clash[c] ? "（撞名）" : "";
}

function rvCodeGroups() {
  const g = rv.data["代號分組"] || {};
  return g["女"] ? [["女", g["女"]], ["男", g["男"] || []], ["這一集用到的其他代號", g["這一集用到的其他代號"] || []]]
    : [["代號", rv.data["代號選項"] || []]];
}

function rvCodeOpts(cur, first) {
  const note = rvCodeNote(cur);
  const opt = (c) => `<option value="${esc(c)}" ${cur === c ? "selected" : ""}>${esc(c + note(c))}</option>`;
  const groups = rvCodeGroups();
  const all = groups.flatMap(([, cs]) => cs);
  return [`<option value="">${esc(first)}</option>`]
    .concat(groups.filter(([, cs]) => cs.length).map(([lab, cs]) => `<optgroup label="${esc(lab)}">${cs.map(opt).join("")}</optgroup>`))
    .concat(cur && !all.includes(cur) ? [`<option value="${esc(cur)}" selected>${esc(cur)}</option>`] : [])
    .join("");
}

// 10-02 第七批：這一集還在用英文代號 → 「把這一集的英文代號換成中文」（後端 codeswap）
function rvEnglishCodesHtml() {
  const rows = rv.data["英文代號換中文"] || [];
  if (!rows.length) return "";
  const g = rv.data["代號分組"] || {};
  const pick = (r) => `<select class="rv-cvt" data-old="${esc(r["舊"])}"><option value="">（選一個）</option>
    <optgroup label="女">${(g["女"] || []).map((c) => `<option ${c === r["建議"] ? "selected" : ""}>${esc(c)}</option>`).join("")}</optgroup>
    <optgroup label="男">${(g["男"] || []).map((c) => `<option ${c === r["建議"] ? "selected" : ""}>${esc(c)}</option>`).join("")}</optgroup></select>`;
  return `<div class="rv-person" id="rv-cvtbox"><p class="rv-warnline">這一集還在用英文代號（聲音模型念英文名常念得怪）。可以一次換成中文寫法：存代號的地方和要念的文字一起換，換之前自動備份；換過的句子到第 4 步會重新生成。</p>
    <ul>${rows.map((r) => `<li><b>${esc(r["舊"])}</b> → ${pick(r)} <span class="rv-meta">${r["存代號的地方"]} 格、要念的文字 ${r["要念的文字"]} 處${r["建議"] ? "" : "・舊名單沒有對應，要自己選"}</span></li>`).join("")}</ul>
    <button class="primary small" id="rv-cvtgo">把這一集的英文代號換成中文</button></div>`;
}

// 10-16 #235 審查：② 叫「代號」，③ 叫「英文名」（③ 畫面一個概念一種說法）
const rvWord = () => (rv.prepOpen && rv.prepTab === "名字" ? "英文名" : "代號");

// 1204-1（#326）：自動配的標籤後面寫依據（名冊／聲音／AI 推測）；舊資料沒有依據就只寫「自動配」
function rvAutoTag(basis, title) {
  return `<span class="rv-tag" title="${esc(title)}">自動配${basis ? `・${esc(basis)}` : ""}</span>`;
}

// 1204-1（#326）：後端回的留白／保留原因是固定幾種字串，畫面一律轉成白話（自動配結果視窗與重新檢查共用）
const RV_WHY = {
  "沒依據": "性別沒有依據",
  "兩邊判斷不一樣": "聲音跟 AI 推測不一樣",
  "女名用完": "女名用完了",
  "男名用完": "男名用完了",
  "這個代號有人手動用了": "這個英文名有人手動用了",
  "代號還有別人在用": "這個英文名還有別人在用",
};
const rvWhy = (raw) => RV_WHY[raw] || raw || "性別沒有依據";

// 意外的錯誤（伺服器標 `意外`）句尾補「請將錯誤訊息通知開發者。」（專案規格〈錯誤與成功訊息的呈現〉）
function rvErrMsg(e) {
  const m = String((e && e.message) || e || "");
  return e && e.data && e.data["意外"] && !/請將錯誤訊息通知開發者。\s*$/.test(m) ? `${m}請將錯誤訊息通知開發者。` : m;
}

// 1204-1（#326）：「幫還沒代號的自動配」的結果。有沒配到的（性別沒依據、女名或男名用完）用要按「知道了」的視窗一個一個列；
// 全配好用會自己消失的通知。②③ 的按鈕與第 4 步的按鈕共用
function rvAutoResultShow(r, w) {
  w = w || rvWord();
  const msg = `配好了：② ${r["②"]} 位、③ ${r["③"]} 個。`;
  const blank = r["留白"] || [];
  if (!blank.length && !r["代號不夠"]) { uiToast(`${msg}不喜歡的直接改。`); return; }
  const why = r["留白原因"] || {};
  const lines = blank.map((n) => `• ${n}：${why[n] ? rvWhy(why[n]) : "性別沒有依據，或名單用完了"}`);
  const out = [msg];
  if (lines.length) out.push(`還沒配到的 ${blank.length} 位：`, ...lines);
  const used = ["女名", "男名"].filter((g) => Object.values(why).some((v) => String(v).includes(`${g}用完`)));
  if (used.length) out.push(`${used.join("、")}用完了，不會拿另一種性別的名字湊。`);
  else if (r["代號不夠"] && !lines.length) out.push(`名單上的${w}不夠用。`);
  out.push(`這幾位目前沒有${w}，請自己選一個（或自己打）。`);
  return uiAlert({ title: lines.length ? `有 ${blank.length} 位沒配到${w}` : `${w}不夠用`, message: out.join("\n"), ok: "知道了" });
}

// 1204-1（#326）：第一次自動配（POST /api/codes/initial）沒配到的人。後端只在真的配的那一次回 `留白`，所以不會每次開第 3 步都跳
function rvInitialBlankShow(r) {
  const blank = r["留白"] || [];
  if (!blank.length) return;
  const why = r["留白原因"] || {};
  return uiAlert({ title: `有 ${blank.length} 位沒配到英文名`, ok: "知道了",
    message: ["自動配英文名時，這幾位沒有配到：", ...blank.map((n) => `• ${n}：${rvWhy(why[n])}`),
      "請到「開始前 4 件事」③ 自己選一個（或自己打）。"].join("\n") });
}

// ② 選了本名卻配不到代號的原因（只記在畫面上，重新整理就沒了）：那一位還是這個本名、這個本名還沒代號時才顯示
const rvStuKey = (person) => `${rv.data.workdir || ""}\n${person}`;
function rvBlankLine(person, real) {
  const b = (rv.blankWhy || {})[rvStuKey(person)];
  if (!b || b.real !== real || (rv.data["這一集代號"] || {})[real]) return "";
  return `<p class="rv-meta rv-blankwhy">沒有自動配代號：${esc(rvWhy(b.why))}</p>`;
}

function rvAutoHtml(opts) {
  // 09-29：名冊拿掉代號欄後，每一集要自己選代號；還沒選的一鍵配（10-07：依性別、不撞名，之後可以改）
  const lack = rv.data["還沒代號"] || [];
  const w = rvWord();
  return `<div class="rv-actions">${lack.length ? `<span class="rv-warnline">還有 ${lack.length} 個名字這一集沒有${w}</span>` : ""}
    <button class="ghost small" id="rv-autocode">幫還沒${w}的自動配</button>${opts && opts.recheck
      ? ` <button class="ghost small" id="rv-recheck" data-tip="舊的集數：把自動配的英文名依性別重新檢查，性別相反的才換；你自己改過的不動">依性別重新檢查英文名</button>` : ""}</div>`;
}

// 1204-1（#326）：「依性別重新檢查英文名」（只在 ③，所以一律叫英文名）的預覽視窗內容（r＝POST /api/codes/recheck 套用:false 的回應）
function rvRecheckKeepLines(keep) {
  return keep.map((x) => `• ${x["本名"]}（${x["代號"]}）：${rvWhy(x["原因"])}`);
}
// 上下文是逐字稿片段：只放畫面（uiParas 用 textContent），不寫進檔案或紀錄。片段裡的換行壓成空格，免得被拆成別的項目
const rvContextLines = (label, list) => (list || []).slice(0, 3).map((t) => `　　${label}：…${String(t).replace(/\s+/g, " ")}…`);
// 12-08 宇軒：視窗只放「誰換成什麼、要不要自己看、誰不換」；句子與依據收在「看句子」裡
function rvRecheckMessage(r) {
  const list = r["清單"] || [];
  const out = list.map((x) => `• ${x["本名"]}：${x["舊"]} → ${x["新"]}`);
  const look = list.reduce((n, x) => n + Math.max(x["要再看格數"] || 0, x["不換格數"] || 0), 0);
  if (look) out.push(`有 ${look} 段要你自己看，換完會在「逐筆確認」標出來。`);
  const keep = r["保留"] || [];
  if (keep.length) out.push("這幾位不換：", ...rvRecheckKeepLines(keep));
  if (r["補性別失敗"]) out.push("性別補問失敗，沒補到的人會列在不換。");
  out.push("換之前會自動備份。");
  return out.join("\n");
}
function rvRecheckDetail(r) {
  return (r["清單"] || []).map((x) => [`${x["本名"]}（${x["性別"]}名・${x["依據"]}）`,
    ...rvContextLines("會換", x["上下文"]), ...rvContextLines("不自動換", x["不換的上下文"])].join("\n")).join("\n");
}

// 按鈕流程：預覽 → 確認 → 套用。預覽與套用不一致（回 變了）就用最新預覽再問一次，不當錯誤
async function rvRecheckRun() {
  let pre = await apiPost("/api/codes/recheck", { "套用": false }, { quiet: true });
  for (;;) {
    const list = pre["清單"] || [], keep = pre["保留"] || [];
    if (!list.length) {
      if (keep.length) await uiAlert({ title: "沒有需要換的", ok: "知道了", message: ["沒有英文名需要換；這幾位沒有可以換的依據，照原本的英文名保留：", ...rvRecheckKeepLines(keep),
        ...(pre["補性別失敗"] ? ["", "性別補問失敗，沒補到的人會列在這裡。"] : [])].join("\n") });
      else uiToast("沒有需要換的。");
      return false;
    }
    if (!(await uiConfirm({ title: `要換 ${list.length} 位的英文名嗎？`, ok: "照這樣換", cancel: "先不要", message: rvRecheckMessage(pre), more: { summary: "看句子", message: rvRecheckDetail(pre) } }))) return false;
    const r = await apiPost("/api/codes/recheck", { "套用": true, "清單": list.map((x) => ({ "本名": x["本名"], "舊": x["舊"], "新": x["新"] })) }, { quiet: true });
    if (r["變了"]) { pre = r; continue; }   // 這段時間資料變了：用最新的預覽重新確認
    // 後端一個欄位一筆，同一張卡只算一筆；沒有回 `要再看` 就不寫「已標」
    const again = new Set((r["要再看"] || []).map((x, i) => x["卡片"] || x["id"] || `#${i}`)).size;
    const head = `換好了：${r["已換"]} 位。${r["備份"] ? `備份在工作區的 ${r["備份"]}` : ""}`;
    const extra = [];
    if (r["警告"]) extra.push(String(r["警告"]));
    if (again) extra.push(`有 ${again} 筆請你到第 3 步「逐筆確認」看一下，卡片上有「請再看一次」的提醒：有的沒有自動換，有的換好了但找不到原本的句子可以核對。`);
    if (extra.length) await uiAlert({ title: "換好了，有幾件事要看", message: [head, ...extra].join("\n"), ok: "知道了" });
    else uiToast(head);
    return true;
  }
}

// 10-07：手動選到跟名字撞的代號（名冊上有人、或這一集被叫到的人叫這個名字）→ 先問一次
// 1022-1（#263）：改成工具自己的視窗。沒撞名直接回 true（不是 Promise：選了就立刻存，跟以前一樣不多等一拍）；
// 撞名才回 Promise<boolean>。呼叫的地方：回 true 不用等，其他 await 視窗的答案
function rvCodeClashOk(code) {
  const who = ((rv.data["代號對照"] || {})["撞名"] || {})[code];
  if (!who || !who.length) return true;
  return uiConfirm({ title: `「${code}」跟名字撞名`, ok: `還是用「${code}」`, cancel: "換一個",
    message: `${who.join("、")} 也叫這個。成品裡會分不出是${rvWord()}還是真的在叫這個人。` });
}

function rvDupHtml() {
  // 09-29：這一集的代號表（右欄＞③ 換成代號＞名冊預設）裡，兩個人用同一個代號
  const dup = Object.entries(rv.data["代號重複"] || {});
  if (!dup.length) return "";
  const list = dup.map(([c, rs]) => `${esc(c)}（${esc(rs.join("、"))}）`).join("；");
  if (rvWord() === "英文名") return `<p class="rv-warnline">有兩個人用了同一個英文名，成品裡分不出是誰：${list}。同一個人就選「同一人：…」；不同人就換一個英文名（學員在 ② 換）。</p>`;
  return `<p class="rv-warnline">同一集有人用了同一個代號，成品裡會分不出是誰：${list}。如果其實是同一個人（轉錯字、暱稱），不用改，或在「③」選「同一人：…」合併；不同人的話，學員在「② 辨識學員聲音是誰」右欄改，其他人在「③ 辨識其他名稱如何替換」改。</p>`;
}

// 10-16 #225 宇軒：③ 上面的「名冊裡有同名的人」黃字拿掉（老師看卡片上的「也可能是」就懂）；名冊重複的列號只在第 0 步匯入時提醒

// 10-16 #235：③ 每個名字只留一個下拉選單（以前「換成代號」「是上面的學員」兩段式，老師看不懂「上面」「代號」）。
// 上半段＝② 的學員（同一人），中間＝換成英文名（跟 ② 右欄同一份名單，可以自己打），最後「不是名字」「不用處理」。
// 選單的值：same:本名／code:英文名／how:做法；存到後端的「做法」照舊（是上面的學員／換成代號／不是名字／不用處理）。
function rvNamePickValue(u) {
  if (u["做法"] === "是上面的學員" && u["同一人"]) return `same:${u["同一人"]}`;
  if (u["做法"] === "換成代號" && u["代號"]) return `code:${u["代號"]}`;
  if (u["做法"] === "不是名字" || u["做法"] === "不用處理") return `how:${u["做法"]}`;
  return "";
}

// 10-19 宇軒：「也寫成」「卡片上寫成」合成一句「逐字稿中出現的相似名稱：」（其他寫法在前、卡片上抓到的字在後，不重複；讀音比對配到的保留「（讀音相近）」）
function rvSimilarNames(u) {
  const seen = new Set(), out = [];
  for (const w of [...(u["其他寫法"] || []), ...(u["卡片上寫成"] || [])]) {
    const key = String(w).replace(/（讀音相近）$/, "");
    if (!seen.has(key)) { seen.add(key); out.push(w); }
  }
  return out.length ? "・逐字稿中出現的相似名稱：" + esc(out.join("、")) : "";
}

function rvNamePickOpts(u) {
  const cur = rvNamePickValue(u);
  const curCode = u["做法"] === "換成代號" ? (u["代號"] || "") : "";
  const reals = [...new Set(Object.values(rv.data["學員"] || {}).map((p) => p["本名"]).filter(Boolean))];
  const codeOf = (r) => (rv.data["這一集代號"] || {})[r] || "";
  const sel = (v) => (v === cur ? "selected" : "");
  const note = rvCodeNote(curCode);
  const out = cur ? [] : ['<option value="" selected>選一個</option>'];
  const sameR = u["做法"] === "是上面的學員" ? u["同一人"] : null;
  if (sameR && (!reals.includes(sameR) || !codeOf(sameR))) {   // 存過「同一人：R」，R 現在沒英文名或不在 ② 裡：照實顯示，不要看起來像別的
    out.push(`<option value="${esc(`same:${sameR}`)}" selected>同一人：${esc(sameR)}（還沒英文名）</option>`);
  }
  if (!reals.length) out.push('<optgroup label="② 的學員"><option disabled>② 還沒選學員</option></optgroup>');   // 1016-3：讓老師知道為什麼沒有「同一人」
  if (reals.length) {
    out.push(`<optgroup label="② 的學員">${reals.map((r) => codeOf(r)
      ? `<option value="${esc(`same:${r}`)}" ${sel(`same:${r}`)}>同一人：${esc(r)}（${esc(codeOf(r))}）</option>`
      : r === sameR ? "" : `<option value="${esc(`same:${r}`)}" disabled>同一人：${esc(r)}（② 還沒選英文名）</option>`).join("")}</optgroup>`);
  }
  const labs = { "女": "換成英文名（女）", "男": "換成英文名（男）", "這一集用到的其他代號": "換成英文名（這一集用過的）", "代號": "換成英文名" };
  const groups = rvCodeGroups().filter(([, cs]) => cs.length);
  const all = groups.flatMap(([, cs]) => cs);
  groups.forEach(([lab, cs]) => out.push(`<optgroup label="${esc(labs[lab] || lab)}">${cs.map((c) =>
    `<option value="${esc(`code:${c}`)}" ${sel(`code:${c}`)}>${esc(c + note(c))}</option>`).join("")}</optgroup>`));
  if (curCode && !all.includes(curCode)) out.push(`<option value="${esc(`code:${curCode}`)}" selected>${esc(curCode)}</option>`);
  out.push('<option value="code:__new">自己打一個英文名…</option>');
  // 10-18 #250：名冊上的人選這兩個也照原聲留著（推翻 1016-3 名冊上的人要拿掉名字的舊規則）；這一集有英文名的照樣換（題 1 選 B）
  const drop = u["名冊上的英文名"] ? `（照樣換成 ${esc(u["名冊上的英文名"])}）` : u["名冊上的人"] ? "（照原聲留著）" : "";
  out.push(`<option value="how:不是名字" ${sel("how:不是名字")}>不是名字${drop}</option>`);
  out.push(`<option value="how:不用處理" ${sel("how:不用處理")}>不用處理${drop}</option>`);
  return out.join("");
}

function rvNameRowHtml(u) {
  const cntOf = (x) => x["刪除段落外次數"] !== x["次數"] ? `${x["刪除段落外次數"]} 次（另 ${x["次數"] - x["刪除段落外次數"]} 次在刪除段落裡）` : `${x["次數"]} 次`;
  const who = (x) => `${esc(x["是誰"])}${x["名冊本名"] && x["名冊本名"] !== x["名字"] ? `・名冊上是 ${esc(x["名冊本名"])}` : x["名冊本名"] ? "・名冊上有" : "・名冊上沒有"}`;
  const saving = !!(rv.nameSaving || {})[u["名字"]];
  const confirmBtn = !u["已決定"] && u["做法"] && (u["做法"] !== "換成代號" || u["代號"])
    ? `<button class="ghost small rv-unok" data-name="${esc(u["名字"])}" data-how="${esc(u["做法"])}" data-code="${esc(u["代號"] || "")}" ${saving ? "disabled" : ""}>照建議確認</button>` : "";
  const state = saving ? '<span class="rv-meta rv-saving">存檔中…</span>'
    : u["已決定"] ? (u["自動配"] ? rvAutoTag(u["自動配依據"], "程式自動配的，不用改就不用動") : "")
    : u["做法"] ? `<span class="rv-meta">（建議，還沒確認）</span>${confirmBtn}` : '<span class="rv-warnline">還沒決定</span>';
  return `<li class="rv-person" data-unname="${esc(u["名字"])}"><div class="nm"><b>${esc(u["名字"])}</b><span class="rv-meta">${who(u)}・${cntOf(u)}（老師 ${u["老師說"]}、學員 ${u["學員說"]}）${rvSimilarNames(u)}</span></div>
      <div class="ctl"><button class="ghost small rv-segplay" data-t="${u["第一次"]}">試聽第一次出現</button>
        <select class="rv-unpick" data-name="${esc(u["名字"])}" data-cur="${esc(rvNamePickValue(u))}" aria-label="${esc(u["名字"])}要怎麼換" ${saving ? "disabled" : ""}>${rvNamePickOpts(u)}</select>
        ${!u["名冊上的人"] && u["是誰"] !== "名冊上的人" && (u["AI 推測性別"] === "男" || u["AI 推測性別"] === "女") ? `<span class="rv-meta rv-aigender">AI 推測：${u["AI 推測性別"]}</span>` : ""}
        ${state}</div>
      ${u["名冊上的人照原聲"] ? '<p class="rv-meta rv-ownwarn">照原聲留著，第 5 步「需留意」會列出來</p>' : ""}${u["照樣換成英文名"] ? `<p class="rv-meta rv-ownwarn">這位這一集有英文名，照樣換成 ${esc(u["照樣換成英文名"])}</p>` : ""}${u["名冊現在有"] ? '<p class="rv-meta">選的時候名冊還沒有，現在有了；這一集照原聲留著</p>' : ""}${u["說明"] ? `<p class="rv-meta">${esc(u["說明"])}</p>` : ""}</li>`;
}

function rvNameCountHtml() {
  const un = (rv.data["提到的名字"] || []).filter((u) => !u["② 已決定"] && !u["都在刪除段落"]);
  return `${un.length} 個要看，${un.filter((u) => !u["已決定"]).length} 個還沒確認。`;
}

function rvRescanLineHtml() {
  const st = rv.data["人名補找"] || {};
  if (st["補找中"]) return '<p class="rv-meta" id="rvRescanLine">正在找老師還有哪裡提到這些名字…（可以繼續選）</p>';
  if (st["錯誤"]) return '<p class="rv-warnline" id="rvRescanLine">找老師提到的名字時出錯了。過一分鐘再重新整理網頁；一直不行，用「＋新增修改」補漏抓的名字。</p>';
  return '<p class="rv-meta" id="rvRescanLine" hidden></p>';
}

function rvPrepNamesHtml() {
  // 09-29 宇軒：③「辨識其他名稱如何替換」——這一集被提到的每個人名都列（名冊上有沒有都一樣）。
  // ② 已經選成本名的只顯示結果；每次出現都在確認刪除段落裡的收起來
  const all = rv.data["提到的名字"] || [];
  const fromTwo = all.filter((u) => u["② 已決定"] && !u["都在刪除段落"]);
  const un = all.filter((u) => !u["② 已決定"] && !u["都在刪除段落"]);
  const cutOnly = all.filter((u) => u["都在刪除段落"]);
  const unRows = un.map(rvNameRowHtml).join("");
  // 1016-3：摘要用名冊本名（同一人的幾種寫法只列一次）
  const twoMap = new Map();
  fromTwo.forEach((u) => { const k = u["名冊本名"] || u["名字"]; if (!twoMap.has(k) || (!twoMap.get(k) && u["代號"])) twoMap.set(k, u["代號"] || ""); });
  const twoBlock = twoMap.size ? `<li class="rv-person"><details><summary class="rv-meta">② 已經定好的學員（${twoMap.size} 個）：${[...twoMap].map(([k, c]) => `${esc(k)} → ${esc(c || "還沒選英文名")}`).join("、")}</summary>
      <p class="rv-meta">被提到時換成這個英文名；要改到 ② 改。</p></details></li>` : "";
  const cutBlock = cutOnly.length ? `<li class="rv-person"><details><summary class="rv-meta">只出現在確認刪除的段落裡（${cutOnly.length} 個：${esc(cutOnly.map((u) => u["名字"]).join("、"))}），不用處理</summary>
      <p class="rv-meta">這些段落會整段刪掉。在 ① 改成不刪，就會出現在這一頁要選。</p></details></li>` : "";
  // 10-02 第七批（A3）：Claude 那一步沒跑成功，名冊上沒有的名字這裡看不到
  const peopleWarn = rv.data["人名清單沒跑成功"] ? `<p class="rv-warnline" id="rvPeopleMissing">人名清單沒跑成功（第 1 步用 Claude 找這一集提到的人名）：名冊上沒有的名字這裡看不到，成品可能照原聲念出來。到第 1 步按「重新分析（做完的會跳過）」，或命令列 bookclub run people &lt;工作區&gt;；跑成功之前 ③ 不能標完成。</p>` : "";
  if (!all.length) return peopleWarn || `<p class="rv-meta">這一集沒有找到被提到的人名（第 1 步人名清單還沒跑，或真的沒有）。</p>`;
  return `${peopleWarn}${rvDupHtml()}${rvAutoHtml({ recheck: true })}<div class="rv-meta">每個名字選一項：<ul class="rv-bullets">
    <li>是 ② 的學員（轉錯字、暱稱）→「同一人：…」</li>
    <li>其他人（家人朋友、沒登記的人）→ 挑一個英文名</li>
    <li>書中人物、公眾人物 →「不用處理」（照原聲留著）</li>
    <li>抓錯的 →「不是名字」</li></ul></div>
    ${rvRescanLineHtml()}
    <p class="rv-meta" id="rvNameCount">${rvNameCountHtml()}</p>
    <ul class="rv-people">${unRows}${twoBlock}${cutBlock}</ul>`;
}

// 10-16 #234：選完只更新那一列（不整頁重畫，其他列正在選的東西不會被蓋掉）；存檔中那一列鎖住、顯示「存檔中…」。
// 補找老師提到的名字在背景做，做完跳一次通知；全部存完、補找也做完才整頁重抓一次（卡片清單、代號重複提醒跟著更新）。
function rvNameRowRefresh(name) {
  const root = document.getElementById("rv-lower") || document;
  const li = root.querySelector(`li.rv-person[data-unname="${CSS.escape(name)}"]`);
  const u = (rv.data["提到的名字"] || []).find((x) => x["名字"] === name);
  if (li && u) {
    li.outerHTML = rvNameRowHtml(u);
    const nli = root.querySelector(`li.rv-person[data-unname="${CSS.escape(name)}"]`);
    if (nli) {
      rvBindNameRow(nli);
      nli.querySelectorAll(".rv-segplay").forEach((b) => b.addEventListener("click", () => rvSeek(Number(b.dataset.t), true)));
    }
  }
  const cnt = document.getElementById("rvNameCount");
  if (cnt) cnt.innerHTML = rvNameCountHtml();
  rvPrepDoneRefresh();
}

// ③ 還沒決定的筆數在前端重算（後端 review.prep_pending 同一句），「這一件做完了」按鈕跟著變，不用整頁重抓
function rvPrepDoneRefresh() {
  const left = rv.data["開始前待處理"] = rv.data["開始前待處理"] || {};
  const n = (rv.data["提到的名字"] || []).filter((u) => !u["已決定"] && !u["都在刪除段落"]).length;
  const others = (left["名字"] || []).filter((x) => !/個被提到的名字還沒決定$/.test(x));
  left["名字"] = n ? others.concat([`${n} 個被提到的名字還沒決定`]) : others;
  if (!rv.prepOpen || rv.prepTab !== "名字" || (rv.data["開始前確認"] || {})["名字"]) return;
  const btn = document.getElementById("rv-prepdone");
  const why = document.getElementById("rv-prepwhy");
  if (btn) btn.disabled = !!left["名字"].length;
  if (why) why.textContent = left["名字"].length ? `還不能標完成：${left["名字"].join("；")}` : "";
}

function rvRescanLineRefresh() {
  const el = document.getElementById("rvRescanLine");
  if (el) el.outerHTML = rvRescanLineHtml();
}

function rvNameQuietReload() {
  // 還有列在存、或背景還在補找：先不整頁重抓（等最後一個做完再抓一次）
  clearTimeout(rv.nameReloadTimer);
  rv.nameReloadTimer = setTimeout(async () => {
    if (Object.keys(rv.nameSaving || {}).length || (rv.data["人名補找"] || {})["補找中"]) return;
    if (rvTyping()) { rvNameQuietReload(); return; }   // 正在選別的、打字：等離開再抓
    await rvReload();
  }, 800);
}

async function rvRescanPoll() {
  if (rv.rescanPolling) return;
  rv.rescanPolling = true;
  let fails = 0;
  try {
    for (;;) {
      let st;
      try { st = (await apiGet("/api/people/rescan")) || {}; fails = 0; } catch (e) {
        if (++fails < 3) { await new Promise((r) => setTimeout(r, 3000)); continue; }
        rv.data["人名補找"] = { ...(rv.data["人名補找"] || {}), "補找中": false };   // 讀不到就不再顯示「正在找…」
        rvRescanLineRefresh();
        break;
      }
      rv.data["人名補找"] = st;
      rvRescanLineRefresh();
      if (!st["補找中"]) {
        if (st["未通知"]) {
          // 記成「看過了」成功才跳通知；記不了（例如第 4 步執行中、斷線）就不跳，這次也不再輪詢（不會一直重跳）
          let ok = false;
          try { await apiPost("/api/people/rescan/seen", {}, { quiet: true }); ok = true; } catch (e) { rv.rescanMute = true; }
          rv.data["人名補找"] = { ...st, "未通知": ok ? 0 : st["未通知"] };
          if (ok) uiToast(`補找到 ${st["未通知"]} 處老師提到這些名字，已經加進清單。`);
        }
        break;
      }
      await new Promise((r) => setTimeout(r, 1500));
    }
  } finally {
    rv.rescanPolling = false;
  }
  rvNameQuietReload();
}

async function rvDecideName(name, body) {
  rv.nameSaving = rv.nameSaving || {};
  if (rv.nameSaving[name]) return;
  rv.nameSaving[name] = true;
  rvNameRowRefresh(name);
  let res = null;
  try {
    res = await apiPost("/api/people/decide", { "名字": name, ...body });
    const u = (rv.data["提到的名字"] || []).find((x) => x["名字"] === name);
    if (u) {
      const same = body["做法"] === "是上面的學員" ? body["同一人"] : null;
      Object.assign(u, { "做法": body["做法"], "同一人": same, "已決定": true, "自動配": false,
        "代號": body["做法"] === "換成代號" ? body["代號"] : same ? ((rv.data["這一集代號"] || {})[same] || null) : null });
    }
  } catch (e) {
    if (!e.shown) uiErrorAlert({ title: "沒有存到", message: e.message || String(e) });
  } finally {
    delete rv.nameSaving[name];
    rvNameRowRefresh(name);
  }
  if (res && res["補找中"]) {
    rv.data["人名補找"] = { ...(rv.data["人名補找"] || {}), "補找中": true, "錯誤": null };
    rvRescanLineRefresh();
    rvRescanPoll();
  } else {
    rvNameQuietReload();
  }
}

function rvBindNameRow(scope) {
  scope.querySelectorAll(".rv-unpick").forEach((el) => el.addEventListener("change", async () => {
    const name = el.dataset.name;
    const v = el.value || "";
    const back = () => { el.value = el.dataset.cur || ""; };
    const k = v.indexOf(":");
    if (k < 0) { back(); return; }
    const kind = v.slice(0, k);
    const val = v.slice(k + 1);
    if (kind === "same") { await rvDecideName(name, { "做法": "是上面的學員", "同一人": val }); return; }
    if (kind === "code") {
      let code = val;
      if (code === "__new") code = ((await uiPrompt({ title: "輸入英文名", message: "外國人名的中文寫法，例如 葛蕾絲", placeholder: "例如 葛蕾絲", ok: "用這個英文名" })) || "").trim();
      if (!code) { back(); return; }
      const clash = rvCodeClashOk(code);
      if (clash !== true && !(await clash)) { back(); return; }
      await rvDecideName(name, { "做法": "換成代號", "代號": code });
      return;
    }
    await rvDecideName(name, { "做法": val });
  }));
  scope.querySelectorAll(".rv-unok").forEach((b) => b.addEventListener("click", async () => {
    await rvDecideName(b.dataset.name, { "做法": b.dataset.how, "代號": b.dataset.code || null });
  }));
}

function rvPrepVoiceHtml() {
  // 09-29 宇軒：逐一列 ② 辨識好的學員（本名 → 代號）＋處理方式；只在刪除段落裡講話的不列
  const people = Object.entries(rv.data["學員"] || {}).filter(([, p]) => !p["都會刪掉"]);
  if (!people.length) return `<p class="rv-meta">這支影片沒有要處理的學員。</p>`;
  const rows = people.map(([n, p]) => {
    const name = p["本名"] ? `${esc(p["本名"])} → <b>${esc(p["代號"] || "還沒選代號")}</b>` : p["本名未知"] ? "不知道是誰" : '<span class="rv-warnline">② 還沒選本名</span>';
    const what = p["聲音"] === "保留原聲" ? "保留原聲：原本的聲音不動，講到的名字照 ③ 換" : `重新生成：用匿名聲音重念${p["代號"] ? `，稱呼換成 ${esc(p["代號"])}` : ""}`;
    return `<li class="rv-person"><div class="nm"><i class="dot" style="background:${rvStuColor(n)}"></i><b>${esc(n)}</b>　${name}<span class="rv-meta">${esc(rvFmt(p["秒數"]))}，${p["段數"]} 段</span></div>
      <div class="ctl"><button class="ghost small rv-sample" data-person="${esc(n)}">試聽</button>
      ${rvRadios(`voice-${n}`, rv.data["選項"]["聲音"], p["聲音"], "rv-voice").replaceAll('class="rv-voice"', `class="rv-voice" data-person="${esc(n)}"`)}
      <span class="rv-meta">${what}</span></div></li>`;
  }).join("");
  return `<p class="rv-warnline">只有同意的學員才保留原聲。保留原聲的學員，段落不用校對逐字稿（不重念），清單會自動標「不用處理」。</p>
    <ul class="rv-people">${rows}</ul>`;
}

function rvPrepCutHtml() {
  const list = rv.data["刪除建議"] || [];
  if (!list.length) return `<p class="rv-meta">沒有建議（影片分析還沒找建議刪除的段落，或這支影片沒有）。要刪的段落之後可以用 I／O 標起訖再新增。</p>`;
  return `<p class="rv-meta">影片分析找到可能要整段刪掉的地方（開頭空白、結尾道別、念聊天區留言、小組討論前後、技術問題）。聽一下，確認刪除或不刪。</p>
    <ul class="rv-cuts">${list.map((s) => `<li>
      <span class="tm">${esc(rvFmt(s.start))}–${esc(rvFmt(s.end))}</span>
      <span class="ty"><b>${esc(s["類型"] || "")}</b> ${esc(s["原因"] || "")}</span>
      <span class="ctl"><button class="ghost small rv-segplay" data-t="${s.start}">試聽</button>
        ${rvRadios(`cut-${s.id}`, ["刪除", "不刪"], s["決定"], "rv-cutpick").replaceAll('class="rv-cutpick"', `class="rv-cutpick" data-id="${esc(s.id)}"`)}</span></li>`).join("")}</ul>`;
}

function rvBindPrep(root) {
  const play = (t) => { rvSeek(Number(t), true); };
  root.querySelectorAll(".rv-segplay").forEach((b) => b.addEventListener("click", () => play(b.dataset.t)));
  root.querySelectorAll(".rv-sample").forEach((b) => b.addEventListener("click", () => {
    let segs = rvSegsOf(b.dataset.person);
    if (!segs.length) segs = (rv.data["色帶"] || []).filter((x) => x["說話者"] === b.dataset.person);   // 落在刪除段落裡、不在清單上的
    const seg = segs.find((x) => x.end - x.start >= 3) || segs[0];
    if (seg) play(seg.start);
  }));
  const reload = async () => { await rvReload(); };
  root.querySelectorAll(".rv-real").forEach((el) => el.addEventListener("change", async () => {
    const tname = (rv.data["學員資料"] || {})["老師名稱"] || "老師";
    if (el.value === tname && !(await uiConfirm({ title: `${el.dataset.person} 其實是${tname}？`, danger: true, ok: `全部改成${tname}`, cancel: "先不要",
      message: `這一位的段落會全部改成${tname}（不重念），並補找裡面老師提到的名字。\n只有幾段是${tname}的話，改用下面「其他」→「拆開／有幾段其實是老師」。${rvLooseNote((t) => t["說話者"] === el.dataset.person)}` }))) { el.value = ""; return; }
    const res = await apiPost("/api/turns/realname", { "學員": el.dataset.person, "本名": el.value || null });
    rv.blankWhy = rv.blankWhy || {};
    if (res["留白原因"]) rv.blankWhy[rvStuKey(el.dataset.person)] = { real: res["本名"], why: res["留白原因"] };
    else delete rv.blankWhy[rvStuKey(el.dataset.person)];
    if (res["補找到的老師名字"]) uiToast(`補找到 ${res["補找到的老師名字"]} 個老師提到的名字，已經加進清單。`);
    await reload();
  }));
  // 「新的代號…」：自己打一個代號。1022-1（#263）：要問人（打字、撞名）才回 Promise，其他照以前立刻回值
  const askCodeCheck = (el, v) => {
    if (!v) return null;
    const clash = rvCodeClashOk(v);
    if (clash === true) return v;
    return clash.then((ok) => { if (!ok) { el.value = ""; return undefined; } return v; });
  };
  const askCode = (el) => {
    const v = el.value;
    if (v !== "__new") return askCodeCheck(el, v);
    return (async () => {
      const typed = ((await uiPrompt({ title: "輸入新的代號", message: "外國人名的中文寫法，例如 葛蕾絲", placeholder: "例如 葛蕾絲", ok: "用這個代號" })) || "").trim();
      if (!typed) { el.value = ""; return undefined; }
      return askCodeCheck(el, typed);
    })();
  };
  root.querySelectorAll(".rv-namecode").forEach((el) => el.addEventListener("change", async () => {
    let code = askCode(el);
    if (code && typeof code.then === "function") code = await code;
    if (code === undefined) return;
    const res = await apiPost("/api/turns/namecode", { "本名": el.dataset.real, "代號": code });
    if (res["補找到的老師名字"]) uiToast(`加進名冊了，補找到 ${res["補找到的老師名字"]} 處老師提到這個名字，已經加進清單。`);
    if (res["補找中"]) rv.data["人名補找"] = { ...(rv.data["人名補找"] || {}), "補找中": true };   // 10-16 審查：背景補找，reload 後輪詢、做完通知
    await reload();
  }));
  rvBindNameRow(root);   // 10-16 #234 #235：③ 每個名字一個下拉選單，只更新那一列
  const cvt = root.querySelector("#rv-cvtgo");
  if (cvt) cvt.addEventListener("click", async () => {   // 10-02 第七批：把這一集的英文代號換成中文
    const map = {};
    root.querySelectorAll(".rv-cvt").forEach((el) => { map[el.dataset.old] = el.value; });
    const lack = Object.entries(map).filter(([, v]) => !v).map(([k]) => k);
    if (lack.length) { uiAlert({ title: "還有沒選的", message: `還沒選：${lack.join("、")}` }); return; }
    const used = Object.values(map);
    if (new Set(used).size !== used.length) { uiAlert({ title: "代號重複了", message: "同一集不能兩個人換成同一個代號" }); return; }
    if (!(await uiConfirm({ title: "要換成這些代號嗎？", ok: "換成這些代號", cancel: "先不要",
      message: `${Object.entries(map).map(([o, n]) => `${o} → ${n}`).join("、")}\n換之前會自動備份；換過的句子到第 4 步會重新生成。` }))) return;
    try {
      const r = await apiPost("/api/codes/convert", { "對照": map });
      // 1022-2（#264）：全部換好用會自己消失的通知；還有沒換到的（要人自己處理）才跳要按「知道了」的視窗
      const msg = `換好了：${Object.entries(r["每個代號換了幾處"]).map(([o, n]) => `${o} ${n} 處`).join("、")}。備份在工作區的 ${r["備份"]}`;
      if (r["還剩"] && r["還剩"].length) uiAlert({ title: "換好了，還有幾個沒換到", message: `${msg}\n還有沒換到的：${r["還剩"].join("、")}` });
      else uiToast(msg);
    } catch (e) { if (!e.shown) uiErrorAlert({ title: "沒有換成", message: e.message || String(e) }); }
    await reload();
  });
  const auto = root.querySelector("#rv-autocode");
  if (auto) auto.addEventListener("click", async () => {
    try {
      const r = await apiPost("/api/codes/auto", {});
      await rvAutoResultShow(r);   // 1022-2（#264）、1204-1（#326）：沒配到的要人自己處理，用要按「知道了」的視窗列出來
    } catch (e) { uiErrorAlert({ title: "沒有配成", message: rvErrMsg(e) }); }
    await reload();
  });
  const recheck = root.querySelector("#rv-recheck");
  if (recheck) recheck.addEventListener("click", async () => {   // 1204-1（#326）：先預覽、確認才套用
    const label = recheck.textContent;
    recheck.disabled = true; recheck.textContent = "檢查中…";   // 舊集數第一次要補問性別，可能等數十秒
    try {
      if (await rvRecheckRun()) await reload();
    } catch (e) { uiErrorAlert({ title: "沒有換成", message: rvErrMsg(e) }); }
    finally { recheck.disabled = false; recheck.textContent = label; }
  });
  root.querySelectorAll(".rv-code").forEach((el) => el.addEventListener("change", async () => {
    await apiPost("/api/turns/person", { "學員": el.dataset.person, "代號": el.value || null }); await reload();
  }));
  root.querySelectorAll(".rv-sug").forEach((b) => b.addEventListener("click", async () => {
    await apiPost("/api/turns/person", { "學員": b.dataset.person, "代號": b.dataset.code }); await reload();
  }));
  root.querySelectorAll(".rv-mergeto").forEach((el) => el.addEventListener("change", async () => {
    if (!el.value) return;
    if (!(await uiConfirm({ title: `把 ${el.dataset.person} 的段落全部併進 ${el.value}？`, danger: true, ok: `併進 ${el.value}`, cancel: "先不要",
      message: `${el.dataset.person} 的每一段都會改成 ${el.value}。` }))) { el.value = ""; return; }
    await apiPost("/api/turns/merge_person", { "從": el.dataset.person, "併進": el.value }); await reload();
  }));
  root.querySelectorAll(".rv-splitopen").forEach((b) => b.addEventListener("click", () => { rv.splitOpen = b.dataset.person; rvRenderPrep(); }));
  const cancel = root.querySelector("#rv-splitcancel");
  if (cancel) cancel.addEventListener("click", () => { rv.splitOpen = null; rvRenderPrep(); });
  const go = root.querySelector("#rv-splitgo");
  if (go) go.addEventListener("click", async () => {
    const ids = [...root.querySelectorAll(".rv-splitck:checked")].map((x) => x.value);
    if (!ids.length) { uiAlert({ title: "先勾段落", message: "先勾要改成新學員的段落" }); return; }
    await apiPost("/api/turns/reassign", { ids, "說話者": "新學員" });
    rv.splitOpen = null;
    await reload();
  });
  const toT = root.querySelector("#rv-toteacher");
  if (toT) toT.addEventListener("click", async () => {
    // 09-29 宇軒：聲音辨識把老師判成學員（例如「學員2」有一大段其實是老師在講話）
    const ids = [...root.querySelectorAll(".rv-splitck:checked")].map((x) => x.value);
    if (!ids.length) { uiAlert({ title: "先勾段落", message: "先勾其實是老師在講話的段落" }); return; }
    if (!(await uiConfirm({ title: `把勾的 ${ids.length} 段改成老師？`, danger: true, ok: `${ids.length} 段改成老師`, cancel: "先不要",
      message: `改了之後這幾段不會重念，也會補找裡面老師提到的名字。${rvLooseNote((t) => ids.includes(t.id))}` }))) return;
    const res = await apiPost("/api/turns/reassign", { ids, "說話者": "老師" });
    if (res["補找到的老師名字"]) uiToast(`補找到 ${res["補找到的老師名字"]} 個老師提到的名字，已經加進清單。`);
    rv.splitOpen = null;
    await reload();
  });
  root.querySelectorAll(".rv-voicepick").forEach((el) => el.addEventListener("change", async () => {
    await apiPost("/api/students/voice", { "學員": el.dataset.person, "聲線": el.value || null }); await reload();
  }));
  root.querySelectorAll(".rv-voice").forEach((el) => el.addEventListener("change", async () => {
    await apiPost("/api/review/voice", { "學員": el.dataset.person, "聲音": el.value }); await reload();
  }));
  root.querySelectorAll(".rv-cutpick").forEach((el) => el.addEventListener("change", async () => {
    await apiPost("/api/review/cutsuggest", { id: el.dataset.id, "決定": el.value }); await reload();
  }));
}

// ---------------------------------------------------------------------------
// 「＋新增修改」面板（09-29 宇軒：取代不直覺的 I／O 標起訖）
// ---------------------------------------------------------------------------

function rvOpenEditor(it) {
  const ed = rv.ed;
  ed.open = true;
  ed.result = null;
  if (it) { ed.kind = RV_ITEM_KIND[it["類型"]]; ed.id = it.id; ed.a = it.start; ed.b = it.end; ed.label = `${(RV_TYPE[it["類型"]] || {}).label || it["類型"]} ${rvFmt(it.start)}`; ed.whole = !!it["老師整段"]; }
  else { ed.id = null; ed.label = null; ed.kind = null; ed.whole = false; }   // 10-01：新增時預設不選類型（要先選才能新增）
  rvRenderIO();
  rvRenderTimeline();
  const box = document.getElementById("rv-io");
  if (box) box.scrollIntoView({ block: "nearest" });
}

function rvCloseEditor() {
  Object.assign(rv.ed, { open: false, id: null, a: null, b: null, result: null, label: null });
  rvRenderIO();
  rvRenderTimeline();
}

// ---------------------------------------------------------------------------
// 起訖編輯器（10-01 2-4：第 3 步「新增修改／改時間」與第 5 步「退回重做時改範圍」共用這一套）
// ctx = { host: 放面板的元素 id, st: 狀態 {kind, id, a, b, busy, result, label…}, o: 選項 }，o 裡：
//   head(st) 第一行、extra(st) 額外欄位、bindHead(el, st, ctx)、hint(st) 對齊規則說明、
//   now() 「用目前播放位置」的原片秒數（沒給就不顯示這顆）、nowLabel、play(a, b) 試聽、
//   body(st) 要送的內容（回傳 null＝不能送，自己在 st.result 寫原因）、api（預設 /api/review/manual）、
//   toResult(r, st) 後端回傳 → 結果列、saved(r, res) 存好之後、close() 收起來（沒給就沒有這顆）、
//   saveLabel(st)、onChange() 起訖改了（例如重畫時間軸）
// ---------------------------------------------------------------------------

// 第 3 步的「新增修改／改時間」面板（用上面那一套）
const rvEdCtx = {
  host: "rv-io", st: rv.ed, o: {
    aria: "新增修改",
    head: (ed) => ed.id ? `<b>改時間：${esc(ed.label || "")}</b>`
      : `<label>新增操作： <select data-te-kind><option value="" ${ed.kind ? "" : "selected"}>（先選要新增什麼）</option>${RV_KINDS.map(([k, l]) => `<option value="${esc(k)}" ${k === ed.kind ? "selected" : ""}>${esc(l)}</option>`).join("")}</select></label>`,
    bindHead: (el, ed) => {
      const kind = el.querySelector("[data-te-kind]");
      if (kind) kind.addEventListener("change", () => { ed.kind = kind.value || null; ed.result = null; rvRenderIO(); });
      const who = el.querySelector("#rv-ed-who"); if (who) who.addEventListener("change", () => { ed.who = who.value; });
      const code = el.querySelector("#rv-ed-code"); if (code) code.addEventListener("change", async () => {
        const clash = rvCodeClashOk(code.value);
        if (clash !== true && !(await clash)) code.value = "";
        ed.code = code.value;
      });
      const word = el.querySelector("#rv-ed-word"); if (word) word.addEventListener("change", () => { ed.word = word.value; });
      el.querySelectorAll(".rv-ed-way").forEach((r) => r.addEventListener("change", () => { ed.way = r.value; }));
    },
    extra: (ed) => {
      if (!ed.id && ed.kind === "學員發言") {
        // 09-30 宇軒：聲音來源也可以選老師（學員講完老師接一句「謝謝〔名字〕」這種）→ 用老師的 AI 聲音重念
        return `<label>是誰說的 <select id="rv-ed-who">${[...rvStudents(), "新學員", "老師"].map((n) => `<option value="${esc(n)}" ${n === ed.who ? "selected" : ""}>${esc(n === "新學員" ? "新的一位學員" : n === "老師" ? "老師（這一段用老師的 AI 聲音重念）" : rvWho(n))}</option>`).join("")}</select></label>`;
      }
      if (ed.kind === "名字" && !ed.id) {
        const codes = rv.data["代號選項"] || [];
        return `<label>換成代號 <select id="rv-ed-code">${rvCodeOpts(ed.code || "", "（選一個）")}</select></label>
          <label>逐字稿裡寫成 <input id="rv-ed-word" size="6" placeholder="不填就用對齊到的字" value="${esc(ed.word || "")}"></label>`;
      }
      if (ed.kind === "局部消音" && !ed.id) return rvRadios("rv-ed-way", rv.data["選項"]["消音"], ed.way || rv.data["選項"]["消音"][0], "rv-ed-way");
      return "";
    },
    hint: (ed) => rvRuleHint(ed.kind, ed.whole, !!ed.id),
    now: () => (rv.video ? rv.video.currentTime : null),
    play: (a, b) => { if (!rv.video) return; rv.stopAt = b; rvSeek(a, true); },
    body: (ed) => {
      if (!ed.kind) { ed.result = { error: "先在「新增操作：」選要新增什麼" }; return null; }
      const body = { "類型": ed.kind, start: ed.a, end: ed.b };
      if (ed.id) body.id = ed.id;
      else if (ed.kind === "學員發言") body["說話者"] = ed.who || rvStudents()[0] || "新學員";
      else if (ed.kind === "名字") { body["代號"] = ed.code || ""; if (ed.word) body["名字"] = ed.word; }
      else if (ed.kind === "局部消音") body["方式"] = ed.way || rv.data["選項"]["消音"][0];
      return body;
    },
    saved: async (r, res) => {
      // 新增完清空起點終點，可以接著標下一筆；結果留在面板上
      const before = rvOutKeys();   // 10-01 第三批 14：改時間把段落切短 → 切在外面的幾秒當下就問
      Object.assign(rv.ed, { id: null, label: null, a: null, b: null, result: res, word: "", code: "" });   // 代號每筆重選，免得沿用上一筆
      await rvReload();
      rvAskNewOutside(before);
      const key = `${r["類型"]}:${r.id}`;
      if (rvItem(key)) { rv.filter = "全部"; rvRenderList(); rvSelect(key, { seek: false }); }
    },
    close: () => rvCloseEditor(),
    saveLabel: (ed) => (ed.id ? "儲存修改" : "新增"),
    onChange: () => rvRenderTimeline(),
  },
};

function rvRenderIO() {
  const el = document.getElementById("rv-io");
  if (!el) return;
  if (!rv.ed.open) {
    el.innerHTML = `<button class="ghost" id="rv-ed-open">＋新增修改</button>
      <span class="rv-meta">剪掉（連畫面）、消音（只拿掉聲音）、漏抓的發言（學員或老師）／名字／重疊</span>`;
    document.getElementById("rv-ed-open").addEventListener("click", () => rvOpenEditor(null));
    return;
  }
  teRender(rvEdCtx);
  rvApplyReadonly();
}

function rvEdSet(which, t) { teSet(rvEdCtx, which, t); }

// ---------------------------------------------------------------------------
// 設定（平常收起來）：已自動跳過的重疊、學員聲音一鍵切換
// ---------------------------------------------------------------------------

function rvRenderSettings() {
  const el = document.getElementById("rv-settings");
  const list = rv.data["已自動跳過的重疊"] || [];
  const gone = rv.data["已刪除"] || [];
  el.innerHTML = `
    <section><h3>刪掉的紀錄（${gone.length} 筆）</h3>
      <p class="rv-meta">人工新增、後來按「刪掉」的。只是紀錄，不會處理。</p>
      ${gone.length ? `<ul class="rv-skips">${gone.map((x) => `<li>${esc(x["名稱"] || x["類型"])}（${esc(rvFmt(x.start, 1))}–${esc(rvFmt(x.end, 1))}）
        <span class="rv-meta">${esc(fmtStamp(x["刪除時間"]))} 刪的${x["誰"] ? `，${esc(x["誰"])}` : ""}</span></li>`).join("")}</ul>` : `<p class="rv-meta">沒有。</p>`}</section>
    <section><h3>學員聲音一鍵全部切換</h3>
      <button class="ghost small rv-voice-all" data-v="重新生成">全部重新生成</button>
      <button class="ghost small rv-voice-all" data-v="保留原聲">全部保留原聲</button>
      <span class="rv-meta">保留原聲只給已經同意的學員</span></section>
    <section><h3>已自動跳過的重疊（${list.length} 處）</h3>
      <p class="rv-meta">兩位學員之間的重疊、老師講話時學員的短附和、不到 0.05 秒的邊界誤差、落在會整段重念的學員段落裡而且兩邊都沒有老師（跟著那一段整段重念），自動不處理。覺得要處理的（例如聽到其實是老師插話）按「救回」。</p>
      <ul class="rv-skips">${list.map((o) => `<li><span class="tm">${esc(rvFmt(o.start, 1))}</span> ${o.length.toFixed(2)} 秒　${esc(o["原因"] || "")}
        <button class="ghost small rv-segplay" data-t="${o.start - 2}">試聽</button> <button class="ghost small rv-rescue" data-id="${esc(o.id)}">救回</button></li>`).join("")}</ul></section>`;
  el.querySelectorAll(".rv-segplay").forEach((b) => b.addEventListener("click", () => rvSeek(Number(b.dataset.t), true)));
  el.querySelectorAll(".rv-rescue").forEach((b) => b.addEventListener("click", async () => {
    await apiPost("/api/review/overlap", { id: b.dataset.id, "救回": true }); await rvReload();
  }));
  el.querySelectorAll(".rv-voice-all").forEach((b) => b.addEventListener("click", async () => {
    // 09-30：一鍵生效太危險（保留原聲＝學員原本的聲音留在成品），先確認；取消不變
    const n = Object.values(rv.data["學員"] || {}).filter((p) => !p["都會刪掉"] && p["聲音"] !== b.dataset.v).length;
    if (!n) { uiToast(`不用改：每位學員都已經是「${b.dataset.v}」了。`); return; }   // 1022-2：什麼都沒做的資訊提示，用浮動通知
    const keep = b.dataset.v === "保留原聲";
    const msg = keep
      ? `會讓 ${n} 位學員保留原聲、不換聲音。\n只有同意保留原聲的學員才可以這樣做。`
      : `會讓 ${n} 位學員改成重新生成（用匿名聲音重念）。`;
    if (!(await uiConfirm({ title: keep ? "全部保留原聲？" : "全部改成重新生成？", message: msg, danger: keep,
      ok: keep ? `${n} 位全部保留原聲` : `${n} 位全部重新生成`, cancel: "先不要" }))) return;
    await apiPost("/api/review/voice", { "學員": "全部", "聲音": b.dataset.v }); await rvReload();
  }));
  rvApplyReadonly();
}

// ---------------------------------------------------------------------------
// 計時
// ---------------------------------------------------------------------------

function rvStartTimeTracking() {
  if (rv.timeTimer) clearInterval(rv.timeTimer);
  rv.lastActivity = Date.now();
  rv.timeTimer = setInterval(() => {
    if (currentRouteId() !== "step3") { clearInterval(rv.timeTimer); rv.timeTimer = null; return; }
    const playing = rv.video && !rv.video.paused;
    if (document.hidden || (!playing && Date.now() - rv.lastActivity > 60000)) return;
    apiPost("/api/review/time", { "秒數": 30 }, { quiet: true }).then((r) => { rv.data["進度"]["已花秒數"] = r["覆核秒數"]; rvRecount(); }).catch(() => {});
    if (rvReadonly()) apiGet("/api/execute").then((d) => { if (!d.running) rvReload(); }).catch(() => {});   // 執行完就解鎖
  }, 30000);
}

// ---------------------------------------------------------------------------
// 快捷鍵
// ---------------------------------------------------------------------------

document.addEventListener("keydown", (e) => {
  if (currentRouteId() !== "step3" || !rv.data) return;
  // 10-17：已結案只能看紀錄——跟第 5 步一樣，只留 ↑↓ 換卡片（以前 Enter「通過＝剪掉這段」先跳確認、按了確定卻沒反應）
  if (typeof wsClosed === "function" && wsClosed() && e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  // 09-30 宇軒：中文輸入法選字按的 Enter 不算快捷鍵（以前會被當成「通過」，卡片重畫後游標跑掉，再按 ↓ 就跳到下一筆）
  if (e.isComposing || e.keyCode === 229) return;
  if (document.querySelector("dialog[open]")) return;   // 確認視窗開著時，快捷鍵不作用
  rv.lastActivity = Date.now();
  const tag = e.target.tagName;
  const inField = ["TEXTAREA", "INPUT", "SELECT"].includes(tag);
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Escape" && inField) {
    const it = rvItem(rv.cur);
    if (it && e.target.closest(".rv-right")) { e.preventDefault(); rv.hold = rv.cur; rvSeek(Math.max(0, it.start - 2), true); }
    return;
  }
  if (e.key === "Enter" && !e.shiftKey && !rv.prepOpen) {
    // 逐字稿文字框裡 Enter 也是通過（Shift＋Enter 換行）；其他輸入框（跳到時間、起訖）各自處理
    if (tag === "TEXTAREA" ? e.target.id === "rv-text" : !inField && tag !== "BUTTON") { e.preventDefault(); rvPass(); }
    return;
  }
  if (inField) return;
  const k = e.key.toLowerCase();
  if (e.key === " ") { e.preventDefault(); if (rv.video) rv.video.paused ? rv.video.play().catch(() => {}) : rv.video.pause(); }
  else if (k === "j" && rv.video) { rvSeek(rv.video.currentTime - 5); }
  else if (k === "l" && rv.video) { rvSeek(rv.video.currentTime + 5); }
  else if ((k === "i" || k === "o") && rv.video && !rvReadonly() && !rv.prepOpen) {   // I／O：把目前時間填進「新增修改」的起點／終點
    if (!rv.ed.open) rvOpenEditor(null);
    rvEdSet(k === "i" ? "a" : "b", rv.video.currentTime);
  }
  else if (k === "e" && !rv.prepOpen) { e.preventDefault(); rvToggleMore(); }
  else if (e.key === "ArrowDown" && !rv.prepOpen) { e.preventDefault(); rvStep(1); }
  else if (e.key === "ArrowUp" && !rv.prepOpen) { e.preventDefault(); rvStep(-1); }
});

// 10-03 第八批 #66：要念的文字裡有英文時提醒（happy 念成 heavy）。只提醒、不擋；改不改由人決定。
const RV_EN_IDS = ["rv-text", "rv-namesay", "rv-tsay", "rv-tt", "rv-st"];
function rvHasEnglish(text) { return /[A-Za-z]{2,}/.test(text || ""); }
function rvEnglishHint(el) {
  if (!el || !RV_EN_IDS.includes(el.id)) return;
  const id = el.id + "-en";
  let tip = document.getElementById(id);
  if (!rvHasEnglish(el.value)) { if (tip) tip.remove(); return; }
  if (!tip) {
    tip = document.createElement("div");
    tip.id = id;
    tip.className = "rv-meta";
    tip.textContent = "這段有英文。AI 念英文容易念錯；不是專有名詞的話，建議改成中文再生成。";
    el.insertAdjacentElement("afterend", tip);
  }
}
if (typeof document !== "undefined") {
  document.addEventListener("input", (e) => rvEnglishHint(e.target));
  let rvEnTimer = null;
  new MutationObserver(() => {
    clearTimeout(rvEnTimer);
    rvEnTimer = setTimeout(() => RV_EN_IDS.forEach((i) => rvEnglishHint(document.getElementById(i))), 80);
  }).observe(document.documentElement, { childList: true, subtree: true });
}
