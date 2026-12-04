"use strict";
/* Интерфейс приложения «Платежи». Без внешних библиотек — работает и без интернета. */

// ---------- утилиты ----------
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// «целое число без тиын» — настройка round_tenge (по умолчанию включена)
const money = (v) => { const d = ME?.round ? 0 : 2; return (+(Number(v) || 0).toFixed(d) || 0).toLocaleString("ru-RU", { minimumFractionDigits: d, maximumFractionDigits: d }) + " ₸"; };
const moneyShort = (v) => { v = Number(v) || 0; return v >= 1e6 ? (v / 1e6).toLocaleString("ru-RU", { maximumFractionDigits: 1 }) + " млн ₸" : Math.round(v).toLocaleString("ru-RU") + " ₸"; };
const num = (v) => (Number(v) || 0).toLocaleString("ru-RU");
const dmy = (d) => (d ? `${d.slice(8, 10)}.${d.slice(5, 7)}.${d.slice(0, 4)}` : "—");
const iso = (d) => d.toISOString().slice(0, 10);
const today = () => iso(new Date(Date.now() - new Date().getTimezoneOffset() * 60000));
const monthStart = () => today().slice(0, 8) + "01";
const plural = (n, a, b, c) => { n = Math.abs(n) % 100; const m = n % 10; return n > 10 && n < 20 ? c : m > 1 && m < 5 ? b : m === 1 ? a : c; };
const debounce = (fn, ms = 300) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const bankTag = (b) => `<span class="bank ${["Kaspi", "Halyk", "BCC"].includes(b) ? esc(b) : "other"}">${esc(b || "—")}</span>`;
const STATUS = { matched: ["ok", "Привязан"], unmatched: ["warn", "Абонент не найден"], ignored: ["grey", "Исключён"] };
const statusTag = (s) => `<span class="tag ${STATUS[s]?.[0] || "grey"}">${STATUS[s]?.[1] || esc(s)}</span>`;

// Полоска «Загрузка…» вверху — если запрос идёт дольше 0,4 с (чтобы было видно, что программа работает).
let busyCount = 0, busyTimer = null;
function busy(on) {
  busyCount = Math.max(0, busyCount + (on ? 1 : -1));
  const bar = $("#busy");
  if (busyCount && !busyTimer) busyTimer = setTimeout(() => bar?.classList.add("on"), 400);
  if (!busyCount) { clearTimeout(busyTimer); busyTimer = null; bar?.classList.remove("on"); }
}

async function api(url, opts = {}) {
  busy(true);
  try { return await apiRaw(url, opts); } finally { busy(false); }
}

async function apiRaw(url, opts = {}) {
  const o = { method: opts.method || "GET", headers: {} };
  if (opts.body instanceof FormData) o.body = opts.body;
  else if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers["Content-Type"] = "application/json"; }
  const r = await fetch(url, o);
  if (r.status === 401) { showLogin(); throw new Error("Нужно войти"); }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) throw new Error(data?.detail ? (typeof data.detail === "string" ? data.detail : "Проверьте введённые данные") : `Ошибка ${r.status}`);
  return data;
}
const qs = (o) => new URLSearchParams(Object.entries(o).filter(([, v]) => v !== "" && v != null)).toString();

async function download(url) {
  const r = await fetch(url);
  if (!r.ok) { const d = await r.json().catch(() => ({})); throw new Error(d.detail || "Не удалось сформировать файл"); }
  const cd = r.headers.get("content-disposition") || "";
  const m = cd.match(/filename\*=UTF-8''([^;]+)/i);
  const name = m ? decodeURIComponent(m[1]) : "файл.xlsx";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(await r.blob());
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  toast(`Файл «${name}» сохранён в папку «Загрузки»`);
}

function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  t.textContent = msg;
  t.title = "Нажмите, чтобы закрыть";
  t.onclick = () => t.remove();
  $("#toasts").append(t);
  // длинное сообщение об ошибке висит дольше — чтобы успеть прочитать
  setTimeout(() => t.remove(), err ? Math.max(8000, String(msg).length * 70) : 4000);
}
const fail = (e) => toast(e.message || String(e), true);

function modal(html, wide = false) {
  const box = $("#modalBox");
  box.className = "modal-box" + (wide ? " wide" : "");
  delete box.dataset.forced;
  box.innerHTML = html;
  $("#modal").classList.remove("hidden");
  $$("[data-close]", box).forEach((b) => (b.onclick = closeModal));
  return box;
}
function closeModal() { $("#modal").classList.add("hidden"); $("#modalBox").innerHTML = ""; }
const canClose = () => !$("#modalBox").dataset.forced;
$("#modal").addEventListener("mousedown", (e) => { if (e.target.id === "modal" && canClose()) closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && canClose()) closeModal(); });

function pickFile(accept, cb) {
  const i = document.createElement("input");
  i.type = "file"; i.accept = accept;
  i.onchange = () => i.files[0] && cb(i.files[0]);
  i.click();
}
function dropZone(el, accept, cb) {
  el.onclick = () => pickFile(accept, cb);
  el.ondragover = (e) => { e.preventDefault(); el.classList.add("over"); };
  el.ondragleave = () => el.classList.remove("over");
  el.ondrop = (e) => { e.preventDefault(); el.classList.remove("over"); e.dataTransfer.files[0] && cb(e.dataTransfer.files[0]); };
}

// ---------- иконки ----------
const I = {
  home: '<path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  pay: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20M6 15h4"/>',
  q: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5v.01"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.6-3.4 3.3-5.5 6.5-5.5s5.9 2.1 6.5 5.5M16 4.5a3.5 3.5 0 0 1 0 7M18 14.8c2 .7 3.2 2.5 3.5 5.2"/>',
  debt: '<path d="M12 3v18M17 7.5C17 5.6 14.8 4.5 12 4.5S7 5.7 7 7.6c0 4.7 10 2.5 10 7.3 0 2-2.2 3.3-5 3.3s-5-1.2-5-3.2"/>',
  rep: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  log: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
  set: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  up: '<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
  scale: '<path d="M12 3v18M7 21h10M5 7h14M5 7l-3 7a3 3 0 0 0 6 0zM19 7l-3 7a3 3 0 0 0 6 0z"/>',
  down: '<path d="M12 4v12M7 11l5 5 5-5M4 20h16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  house: '<path d="M4 21V8l8-5 8 5v13M9 21v-6h6v6M8 11h.01M16 11h.01"/>',
  calc: '<rect x="5" y="3" width="14" height="18" rx="2"/><path d="M8 7h8M8 12h.01M12 12h.01M16 12h.01M8 16h.01M12 16h.01M16 16h.01"/>',
  cash: '<path d="M3 7h18v10H3zM7 12h.01M17 12h.01"/><circle cx="12" cy="12" r="2.5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.5L4 8M4 4v4h4M4 13a8 8 0 0 0 14.6 4.5L20 16M20 20v-4h-4"/>',
};
const icon = (n) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${I[n]}</svg>`;

// ---------- навигация ----------
let ME = null;
const PAGES = [
  ["dashboard", "Главная", "home"],
  ["activity", "Что сделано", "clock"],
  ["payments", "Платежи", "pay"],
  ["unmatched", "Нераспознанные", "q"],
  ["clients", "Абоненты", "users"],
  ["debtors", "Должники", "debt"],
  ["houses", "Дома и квитанции", "house"],
  ["billing", "Начисления", "calc", true],
  ["refs", "Справочники", "log", true],
  ["reports", "Отчёты и 1С", "rep"],
  ["reconcile", "Сверка с банком", "scale"],
  ["-"],
  ["imports", "Журнал загрузок", "log"],
  ["settings", "Настройки", "set", true],
  ["help", "Справка", "q"],
];

function renderNav(unmatched = 0) {
  const cur = (location.hash.slice(2) || "dashboard").split("?")[0];
  $("#nav").innerHTML = PAGES.filter((p) => (!p[3] || ME?.role === "admin") && (UI.reconcile || p[0] !== "reconcile") && (ME?.billing || !["houses", "billing", "refs"].includes(p[0]))).map((p) => p[0] === "-" ? '<div class="sep"></div>' :
    `<a href="#/${p[0]}" class="${cur === p[0] ? "active" : ""}" title="${p[1]}">${icon(p[2])}${p[1]}${p[0] === "unmatched" && unmatched ? `<span class="badge">${unmatched}</span>` : ""}</a>`).join("");
}

async function refreshSide() {
  try {
    const d = await api("/api/dashboard");
    renderNav(d.unmatched.n);
    const m = d.mail;
    const map = { ok: ["#3ecf8e", "Почта проверяется автоматически"], checking: ["#3ecf8e", "Проверяю почту…"],
      error: ["#ff6b5b", "Ошибка почты — см. Настройки"], off: ["#9aa5a2", "Автозагрузка с почты выключена"] };
    const [color, text] = !m.enabled ? map.off : map[m.state] || map.off;
    $("#mailState").innerHTML = `<span class="dot" style="background:${color}"></span>${text}${m.last_check ? `<div class="small" style="color:#9fb8b0">Последняя проверка: ${esc(m.last_check.slice(11, 16))}</div>` : ""}`;
    return d;
  } catch { return null; }
}

function route() {
  const [name, query] = (location.hash.slice(2) || "dashboard").split("?");
  renderNav();
  const page = Pages[name] || Pages.dashboard;
  $("#page").innerHTML = "";
  page(new URLSearchParams(query || "")).catch(fail);
  refreshSide();
}
window.addEventListener("hashchange", route);

// ---------- вход ----------
function showLogin() {
  $("#app").classList.add("hidden");
  $("#login").classList.remove("hidden");
}
$("#loginForm").onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  try {
    await api("/api/login", { method: "POST", body: { login: f.get("login"), password: f.get("password") } });
    $("#loginErr").textContent = "";
    start();
  } catch (err) { $("#loginErr").textContent = err.message; }
};
document.addEventListener("click", async (e) => {
  const act = e.target.closest("[data-act]")?.dataset.act;
  if (act === "logout") { await api("/api/logout", { method: "POST" }); location.hash = ""; showLogin(); }
  if (act === "password") passwordDialog();
});

function passwordDialog(forced = false) {
  const box = modal(`<div class="modal-head"><h2>${forced ? "Задайте свой пароль" : "Смена пароля"}</h2>${forced ? "" : '<button class="x" data-close>×</button>'}</div>
    ${forced ? '<div class="notice warn">Вы вошли со стандартным паролем. Придумайте новый — не короче 6 символов.</div><br>' : ""}
    <div class="form"><label class="full">Текущий пароль<input type="password" id="pOld"></label>
    <label>Новый пароль<input type="password" id="pNew"></label><label>Повторите<input type="password" id="pNew2"></label></div>
    <div class="err" id="pErr"></div>
    <div class="modal-foot">${forced ? "" : '<button class="btn" data-close>Отмена</button>'}<button class="btn primary" id="pSave">Сохранить</button></div>`);
  if (forced) box.dataset.forced = "1";
  $("#pSave", box).onclick = async () => {
    if ($("#pNew").value !== $("#pNew2").value) return ($("#pErr").textContent = "Пароли не совпадают");
    try {
      await api("/api/me/password", { method: "POST", body: { old: $("#pOld").value, new: $("#pNew").value } });
      closeModal(); toast("Пароль изменён");
    } catch (e) { $("#pErr").textContent = e.message; }
  };
}

async function start() {
  try { ME = await api("/api/me"); } catch { return; }
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#meName").textContent = ME.name;
  $("#company").textContent = "Чистый Петропавловск";
  $("#ver").textContent = "версия " + ME.version;
  route();
  if (ME.must_change) passwordDialog(true);
}
setInterval(() => { if (ME && !$("#app").classList.contains("hidden")) refreshSide(); }, 30000);

// ---------- общие элементы ----------
function head(title, sub = "", actions = "") {
  return `<div class="head"><div><h1>${title}</h1>${sub ? `<div class="sub">${sub}</div>` : ""}</div><div class="actions">${actions}</div></div>`;
}
function pager(count, offset, limit, onPage) {
  const el = document.createElement("div");
  el.className = "pager";
  const from = count ? offset + 1 : 0, to = Math.min(offset + limit, count);
  el.innerHTML = `<span>Показано ${num(from)}–${num(to)} из ${num(count)}</span><span>
    <button class="btn small" ${offset <= 0 ? "disabled" : ""} data-p="-1">← Назад</button>
    <button class="btn small" ${to >= count ? "disabled" : ""} data-p="1">Вперёд →</button></span>`;
  $$("[data-p]", el).forEach((b) => (b.onclick = () => onPage(offset + Number(b.dataset.p) * limit)));
  return el;
}
const periodInputs = (from, to) => `<label>С<input type="date" id="fFrom" value="${from}"></label><label>По<input type="date" id="fTo" value="${to}"></label>`;
function periodChips(onPick) {
  const t = today(), d = new Date();
  const yest = iso(new Date(d.getFullYear(), d.getMonth(), d.getDate() - 1 + 0.5));
  const prevM1 = iso(new Date(d.getFullYear(), d.getMonth() - 1, 1, 12)), prevM2 = iso(new Date(d.getFullYear(), d.getMonth(), 0, 12));
  const opts = [["Сегодня", t, t], ["Вчера", yest, yest], ["Этот месяц", monthStart(), t], ["Прошлый месяц", prevM1, prevM2], ["Год", t.slice(0, 4) + "-01-01", t]];
  const el = document.createElement("div");
  el.className = "chips";
  el.innerHTML = opts.map((o, i) => `<button class="chip" data-i="${i}">${o[0]}</button>`).join("");
  $$(".chip", el).forEach((b) => (b.onclick = () => { const o = opts[b.dataset.i]; onPick(o[1], o[2]); }));
  return el;
}

// ---------- страницы ----------
const Pages = {};

// ===== Главная =====
Pages.dashboard = async () => {
  const d = await api("/api/dashboard");
  const p = $("#page");
  const max = Math.max(1, ...d.days.map((x) => x.s));
  const daysMap = Object.fromEntries(d.days.map((x) => [x.d, x]));
  const days = [...Array(30)].map((_, i) => iso(new Date(Date.now() - (29 - i) * 86400000)));
  const bankMax = Math.max(1, ...d.by_bank.map((b) => b.s));
  p.innerHTML = head("Главная", `Сегодня ${new Date().toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric", weekday: "long" })}`,
    `<button class="btn" id="checkMail">${icon("refresh")}Проверить почту сейчас</button><button class="btn primary" id="upload">${icon("up")}Загрузить выписку вручную</button>`) +
    '<div id="setup"></div>' +
    (ME.update ? `<div class="notice" style="margin-bottom:16px">🆕 Доступна новая версия программы <b>${esc(ME.update.version)}</b>${ME.update.notes ? ": " + esc(ME.update.notes) : ""}.
      <button class="btn small primary" id="updNow" style="margin-left:8px">Обновить</button></div>` : "") +
    (d.clients === 0 ? `<div class="notice warn" style="margin-bottom:16px">База абонентов пока пустая. Загрузите её из Municipal Service: <a href="#/clients">Абоненты → Загрузить базу из Excel</a>. Без неё платежи не привяжутся к лицевым счетам.</div>` : "") +
    `<div class="grid g4">
      <div class="card stat click" data-go="payments?period=today"><div class="label">Поступило сегодня</div><div class="value">${moneyShort(d.today.s)}</div><div class="note">${num(d.today.n)} ${plural(d.today.n, "платёж", "платежа", "платежей")}</div></div>
      <div class="card stat click" data-go="payments?period=month"><div class="label">За этот месяц</div><div class="value">${moneyShort(d.month.s)}</div><div class="note">${num(d.month.n)} ${plural(d.month.n, "платёж", "платежа", "платежей")}</div></div>
      <div class="card stat click ${d.unmatched.n ? "warn" : ""}" data-go="unmatched"><div class="label">Нераспознанные платежи</div><div class="value">${num(d.unmatched.n)}</div><div class="note">${d.unmatched.n ? "на " + money(d.unmatched.s) + " — нужно разобрать" : "всё привязано к абонентам ✓"}</div></div>
      <div class="card stat click ${d.debtors.n ? "bad" : ""}" data-go="debtors"><div class="label">Должники</div><div class="value">${num(d.debtors.n)}</div><div class="note">общий долг ${moneyShort(d.debtors.s)}</div></div>
    </div>
    <div class="grid g2 mt">
      <div class="card"><h2>Поступления за 30 дней</h2>
        <div class="bars">${days.map((x) => { const v = daysMap[x]; return `<div style="height:${v ? Math.max(2, (v.s / max) * 100) : 0}%" title="${dmy(x)}: ${v ? money(v.s) + ", " + v.n + " шт." : "нет платежей"}"></div>`; }).join("")}</div>
        <div class="bars-x"><span>${dmy(days[0])}</span><span>${dmy(days[29])}</span></div></div>
      <div class="card"><h2>По банкам за месяц</h2><div class="banklist">${d.by_bank.length ? d.by_bank.map((b) => `
        <div class="row">${bankTag(b.bank)}<div class="bar"><i style="width:${(b.s / bankMax) * 100}%"></i></div><b style="min-width:130px;text-align:right">${money(b.s)}</b><span class="small" style="min-width:60px;text-align:right">${num(b.n)} шт.</span></div>`).join("") : '<div class="empty">В этом месяце платежей ещё нет</div>'}</div></div>
    </div>
    <div class="card mt"><div class="head" style="margin-bottom:8px"><h2 style="margin:0">Последние загрузки</h2><div class="actions"><a href="#/imports" class="btn small">Весь журнал</a></div></div>
      ${importsTable(d.imports)}</div>
    ${d.not_exported.n ? `<div class="notice mt">Не выгружено в 1С: <b>${num(d.not_exported.n)}</b> ${plural(d.not_exported.n, "платёж", "платежа", "платежей")} на <b>${money(d.not_exported.s)}</b>. <a href="#/reports">Выгрузить →</a></div>` : ""}`;
  $$("[data-go]", p).forEach((c) => (c.onclick = () => (location.hash = "#/" + c.dataset.go)));
  $("#updNow")?.addEventListener("click", () => installUpdate(ME.update));
  if (ME.role === "admin") renderSetup();
  $("#upload").onclick = () => uploadStatement(route);
  $("#checkMail").onclick = async () => {
    await api("/api/mail/check-now", { method: "POST" });
    toast("Проверяю почту… Новые выписки появятся через несколько секунд");
    setTimeout(route, 6000);
  };
};

/** «Первые шаги» — что ещё не настроено (только для администратора, пока не скрыто). */
async function renderSetup() {
  const s = await api("/api/setup-status").catch(() => null);
  const el = $("#setup");
  if (!s || !el) return;
  const left = s.steps.filter((x) => !x.done).length;
  if (s.hidden || !left) return void (el.innerHTML = "");
  el.innerHTML = `<div class="card setup" style="margin-bottom:16px">
    <div class="head" style="margin-bottom:6px"><h2 style="margin:0">Первые шаги — осталось ${left} из ${s.steps.length}</h2>
      <div class="actions"><button class="link-dark small" id="setupHide">Скрыть</button></div></div>
    <div class="setup-list">${s.steps.map((x) => `<div class="setup-item ${x.done ? "done" : ""}"><span class="setup-check">${x.done ? "✓" : ""}</span>
      ${x.done ? `<span>${esc(x.title)}</span>` : `<a href="${x.link === "password" ? "#" : x.link}" data-step="${x.link}">${esc(x.title)}</a>`}</div>`).join("")}</div></div>`;
  $$("[data-step='password']", el).forEach((a) => (a.onclick = (e) => { e.preventDefault(); passwordDialog(); }));
  $("#setupHide").onclick = async () => { await api("/api/settings", { method: "POST", body: { setup_hidden: "1" } }).catch(fail); el.innerHTML = ""; };
}

function importsTable(rows) {
  if (!rows.length) return `<div class="empty"><b>Загрузок пока не было</b>Как только на почту придёт выписка от банка, она появится здесь автоматически.</div>`;
  return `<div class="table-wrap"><table><thead><tr><th>Когда</th><th>Откуда</th><th>Файл</th><th>Банк</th><th class="num">Новых</th><th class="num">Сумма</th><th>Результат</th><th>Файл</th></tr></thead><tbody>
    ${rows.map((r) => `<tr class="click" data-imp="${r.id}"><td class="nowrap">${dmy(r.received_at)} ${esc(r.received_at.slice(11, 16))}</td>
      <td>${r.source === "mail" ? "📧 Почта" : "👤 " + esc(r.user_name || "Вручную")}</td><td>${esc(r.filename)}</td><td>${r.bank ? bankTag(r.bank) : ""}</td>
      <td class="num">${r.status === "ok" ? num(r.rows_added) : ""}</td><td class="num">${r.status === "ok" ? money(r.sum_added) : ""}</td>
      <td>${r.status === "error" ? `<span class="tag bad" title="${esc(r.error)}">Ошибка</span> <span class="small">${esc(r.error)}</span>`
        : r.status === "skip" ? `<span class="tag grey">Пропущен</span> <span class="small">${esc(r.error)}</span>`
        : r.rows_added === 0 && r.rows_dup ? '<span class="tag grey">Уже был загружен</span>'
        : r.rows_unmatched ? `<span class="tag warn">${r.rows_unmatched} без абонента</span>` : '<span class="tag ok">Готово</span>'}</td>
      <td class="nowrap">${r.file_path ? `${r.status === "skip" && !String(r.error || "").startsWith("Загружен повторно")
          ? `<button class="btn small primary" data-reimp="${r.id}" title="Загрузить оплаты из этого файла">Загрузить</button> ` : ""}<button class="btn small" data-view="${r.id}" title="Посмотреть, что внутри файла">Открыть</button>
        <button class="btn small" data-dl="${r.id}" title="Сохранить файл в «Загрузки»">${icon("down")}</button>` : ""}
        ${r.status === "skip" && r.mail_from && String(r.error || "").includes("нет в списке банков")
          ? `<button class="btn small" data-block="${esc(r.mail_from)}" title="Письма с этого адреса больше не будут появляться в программе">Игнорировать адрес</button>` : ""}</td></tr>`).join("")}
  </tbody></table></div>`;
}
document.addEventListener("click", (e) => {
  const v = e.target.closest("[data-view]"), d = e.target.closest("[data-dl]"), ri = e.target.closest("[data-reimp]");
  const bl = e.target.closest("[data-block]");
  if (bl) return void blockSender(bl.dataset.block, route);
  if (ri) {
    api(`/api/imports/${ri.dataset.reimp}/reimport`, { method: "POST" }).then((r) => {
      toast(r.skipped ? `Файл не с оплатами жителей: ${r.reason}` : `Загружено оплат: ${r.added} на ${money(r.sum)}${r.unmatched ? `, без абонента: ${r.unmatched}` : ""}`);
      route();
    }).catch(fail);
    return;
  }
  if (v) return void fileViewer(v.dataset.view);
  if (d) return void download(`/api/imports/${d.dataset.dl}/file`).catch(fail);
  const tr = e.target.closest("[data-imp]");
  if (tr) location.hash = `#/payments?import_id=${tr.dataset.imp}`;
});

/** Игнорировать адрес почты: письма с него не загружаются и не появляются в журнале. */
async function blockSender(addr, after) {
  if (!confirm(`Игнорировать письма с адреса ${addr}?\n\nОни больше не будут появляться в программе, прежние записи о них уберутся из журнала. Вернуть: «Настройки» → «Игнорировать письма с адресов».`)) return;
  const r = await api("/api/mail/block", { method: "POST", body: { addr } }).catch(fail);
  if (!r) return;
  toast(`Адрес ${addr} игнорируется${r.removed ? `, убрано из журнала: ${r.removed}` : ""}`);
  after && after();
}

/** Просмотр файла из письма: Excel/CSV — таблицей прямо в программе, PDF — в просмотрщике. */
async function fileViewer(id) {
  const d = await api(`/api/imports/${id}/view`).catch(fail);
  if (!d) return;
  if (d.kind === "pdf") return void window.open(`/api/imports/${id}/file?inline=1`, "_blank");
  const box = modal(`<div class="modal-head"><h2>${esc(d.filename)}</h2><button class="x" data-close>×</button></div>
    <p class="hint">Так файл выглядит внутри (пустые колонки скрыты)${d.total > d.rows.length ? `. Показаны первые ${num(d.rows.length)} строк из ${num(d.total)}` : ""}.</p>
    <div class="table-wrap" style="max-height:64vh"><table class="viewer"><tbody>
      ${d.rows.map((r, i) => `<tr><td class="small" style="color:#999">${i + 1}</td>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}
    </tbody></table></div>
    <div class="modal-foot"><button class="btn" id="fvDl">${icon("down")}Скачать файл</button><button class="btn primary" data-close>Закрыть</button></div>`, true);
  $("#fvDl", box).onclick = () => download(`/api/imports/${id}/file`).catch(fail);
}

const EXCEL_RE = /\.(xlsx|xls|xlsm|csv|pdf|zip|7z)$/i;

function uploadStatement(after) {
  const box = modal(`<div class="modal-head"><h2>Загрузить выписки банков</h2><button class="x" data-close>×</button></div>
    <p class="hint">Обычно выписки загружаются сами с почты. Здесь можно загрузить файлы вручную — например, если их прислали в мессенджер.
      Можно выбрать сразу несколько файлов. Повторная загрузка того же файла не создаст дублей.</p>
    <div class="drop" id="dz"><b>Перетащите сюда файлы Excel, PDF или архивы</b>или нажмите, чтобы выбрать (.xlsx, .xls, .pdf, .zip, .7z)</div>`);
  const dz = $("#dz", box);
  const go = (files) => uploadFiles(files, after);
  dz.onclick = () => { const i = document.createElement("input"); i.type = "file"; i.multiple = true; i.accept = ".xlsx,.xls,.xlsm,.csv,.pdf,.zip,.7z"; i.onchange = () => go([...i.files]); i.click(); };
  dz.ondragover = (e) => { e.preventDefault(); dz.classList.add("over"); };
  dz.ondragleave = () => dz.classList.remove("over");
  dz.ondrop = (e) => { e.preventDefault(); e.stopPropagation(); go([...e.dataTransfer.files]); };
}

/** Загружает выписки одну за другой и показывает понятный итог по каждому файлу. */
async function uploadFiles(files, after) {
  files = files.filter((f) => EXCEL_RE.test(f.name));
  if (!files.length) return toast("Нужен файл Excel, PDF или архив (.xlsx, .xls, .pdf, .zip, .7z)", true);
  const box = modal(`<div class="modal-head"><h2>Загрузка выписок</h2></div><div id="upList"></div>
    <div id="upTotal" class="mt"></div><div class="modal-foot"><button class="btn primary" id="upDone" disabled>Загружаю…</button></div>`, true);
  const list = $("#upList", box);
  list.innerHTML = `<div class="table-wrap"><table><thead><tr><th>Файл</th><th>Банк</th><th class="num">Новых платежей</th><th class="num">Сумма</th><th>Результат</th></tr></thead><tbody>
    ${files.map((f, i) => `<tr id="up${i}"><td>${esc(f.name)}</td><td></td><td class="num"></td><td class="num"></td><td><span class="tag grey">ожидает…</span></td></tr>`).join("")}</tbody></table></div>`;
  let added = 0, sum = 0, unmatched = 0, errors = 0;
  for (const [i, f] of files.entries()) {
    const tr = $("#up" + i, box);
    tr.cells[4].innerHTML = '<span class="tag grey">загружаю…</span>';
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await api("/api/payments/upload", { method: "POST", body: fd });
      if (r.kind === "clients") {
        tr.cells[4].innerHTML = `<span class="tag warn">это база абонентов</span> <button class="btn small primary" data-cl="${i}">Загрузить как базу</button>`;
        $(`[data-cl="${i}"]`, box).onclick = () => importClientsDialog(route, f);
        continue;
      }
      if (r.skipped) {
        tr.cells[4].innerHTML = `<span class="tag grey">пропущен</span> <span class="small">${esc(r.reason)}</span>`;
        continue;
      }
      added += r.added; sum += r.sum; unmatched += r.unmatched;
      tr.cells[1].innerHTML = bankTag(r.bank);
      if (r.bank === "Неизвестный источник" && r.import_id) sourcePicker(tr.cells[1], r.import_id);
      tr.cells[2].textContent = num(r.added);
      tr.cells[3].textContent = money(r.sum);
      tr.cells[4].innerHTML = r.added === 0 && r.dup ? '<span class="tag grey">уже был загружен</span>'
        : r.unmatched ? `<span class="tag warn">${r.unmatched} без абонента</span>` : '<span class="tag ok">готово ✓</span>';
    } catch (e) {
      errors++;
      tr.cells[4].innerHTML = `<span class="tag bad">ошибка</span> <span class="small">${esc(e.message)}</span>`;
    }
  }
  $("#upTotal", box).innerHTML = `<div class="notice${errors ? " warn" : ""}">Добавлено платежей: <b>${num(added)}</b> на <b>${money(sum)}</b>.
    ${unmatched ? `<br>⚠ ${num(unmatched)} ${plural(unmatched, "платёж", "платежа", "платежей")} без абонента — <a href="#/unmatched" id="toUn">разобрать сейчас</a>.` : added ? "<br>Все платежи привязаны к абонентам ✓" : ""}
    ${errors ? `<br>Не удалось прочитать файлов: ${errors}. Если это выписка банка в новом формате — сообщите администратору.` : ""}</div>`;
  const done = $("#upDone", box);
  done.disabled = false; done.textContent = "Готово";
  done.onclick = () => { closeModal(); after ? after() : route(); };
  $("#toUn", box)?.addEventListener("click", closeModal);
  refreshSide();
}

/** Последние письма ящика: от кого, вложения, загрузит ли их программа; адрес можно сразу добавить в список банков. */
async function recentMailDialog() {
  const box = modal(`<div class="modal-head"><h2>Последние письма на почте</h2><button class="x" data-close>×</button></div>
    <p class="hint">Программа только читает заголовки — письма остаются непрочитанными, ничего не загружается.
      Найдите письма с реестрами и нажмите «Это банк», чтобы программа брала файлы с этого адреса.</p><div id="rmBody"><div class="notice">Читаю почту…</div></div>
    <div class="modal-foot"><button class="btn primary" data-close>Закрыть</button></div>`, true);
  const load = async () => {
    let rows;
    try { rows = await api("/api/mail/recent"); }
    catch (e) { $("#rmBody", box).innerHTML = `<div class="notice warn">${esc(e.message)}</div>`; return; }
    if (!rows.length) return void ($("#rmBody", box).innerHTML = '<div class="empty">В папке нет писем</div>');
    $("#rmBody", box).innerHTML = `<div class="table-wrap" style="max-height:58vh"><table><thead><tr><th>Когда</th><th>От кого</th><th>Тема</th><th>Вложения</th><th>Что сделает программа</th><th></th></tr></thead><tbody>
      ${rows.map((r, i) => `<tr><td class="nowrap small">${esc(new Date(r.date).toString() !== "Invalid Date" ? new Date(r.date).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : r.date)}</td>
        <td>${esc(r.from_name || "")}<div class="small">${esc(r.from)}</div></td><td>${esc(r.subject || "—")}</td>
        <td class="small">${r.files.map(esc).join("<br>") || "—"}</td>
        <td>${r.action.startsWith("загружается") ? `<span class="tag ok">${esc(r.action)}</span>` : `<span class="tag ${r.files.length ? "warn" : "grey"}">${esc(r.action)}</span>`}${r.done ? '<div class="small">уже обработано</div>' : ""}</td>
        <td class="nowrap">${r.bank ? bankTag(r.bank) : r.action.startsWith("адрес в списке") ? '<span class="tag grey">игнорируется</span>'
          : `${r.files.length ? `<button class="btn small" data-bank="${i}">Это банк…</button> ` : ""}<button class="btn small" data-ign="${i}" title="Больше не показывать письма с этого адреса">Игнорировать</button>`}</td></tr>`).join("")}</tbody></table></div>`;
    $$("[data-ign]", box).forEach((b) => (b.onclick = () => blockSender(rows[b.dataset.ign].from, load)));
    $$("[data-bank]", box).forEach((b) => (b.onclick = async () => {
      const r = rows[b.dataset.bank];
      const name = prompt(`Какой банк присылает письма с адреса ${r.from}?\n(например: Kaspi, Halyk, BCC, Казпочта, Aplat, Касса24)`, "");
      if (!name) return;
      const s = await api("/api/settings").catch(fail);
      if (!s) return;
      const list = (s.bank_senders || "").trim();
      await api("/api/settings", { method: "POST", body: { bank_senders: (list ? list + "\n" : "") + `${r.from.toLowerCase()} = ${name.trim()}` } }).catch(fail);
      if ($("#sBanks")) $("#sBanks").value = (list ? list + "\n" : "") + `${r.from.toLowerCase()} = ${name.trim()}`;
      toast(`Адрес ${r.from} добавлен как «${name.trim()}»`);
      load();
    }));
  };
  load();
}

/** Файл без названия банка (например, реестр Казпочты): пользователь выбирает источник сам. */
async function sourcePicker(cell, importId) {
  const list = await api("/api/sources").catch(() => []);
  cell.innerHTML = `<select title="Программа не узнала, откуда файл — выберите"><option value="">— откуда файл? —</option>${list.map((b) => `<option>${esc(b)}</option>`).join("")}</select>`;
  $("select", cell).onchange = async (e) => {
    if (!e.target.value) return;
    await api(`/api/imports/${importId}/bank`, { method: "POST", body: { bank: e.target.value } }).catch(fail);
    cell.innerHTML = bankTag(e.target.value);
    toast("Источник указан");
  };
}

// Файл можно бросить в любое место окна программы — не нужно искать кнопку.
(() => {
  const ov = document.createElement("div");
  ov.className = "drop-overlay hidden";
  ov.innerHTML = "<div><b>Отпустите файл</b>Выписки банков будут загружены автоматически</div>";
  document.body.append(ov);
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  const active = () => ME && !$("#app").classList.contains("hidden") && $("#modal").classList.contains("hidden");
  document.addEventListener("dragenter", (e) => { if (hasFiles(e) && active()) { depth++; ov.classList.remove("hidden"); } });
  document.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; ov.classList.add("hidden"); } });
  document.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    depth = 0; ov.classList.add("hidden");
    if (active() && e.dataTransfer.files.length) uploadFiles([...e.dataTransfer.files]);
  });
})();

// ===== Платежи =====
Pages.payments = async (params) => {
  const st = { date_from: monthStart(), date_to: today(), bank: "", status: "", q: "", import_id: params.get("import_id") || "", offset: 0, limit: 100 };
  if (params.get("period") === "today") st.date_from = today();
  if (params.get("date_from")) Object.assign(st, { date_from: params.get("date_from"), date_to: params.get("date_to") || today(), bank: params.get("bank") || "" });
  if (st.import_id) { st.date_from = ""; st.date_to = ""; }
  const banks = await api("/api/banks");
  const p = $("#page");
  p.innerHTML = head("Платежи", "Все поступления от банков", `<button class="btn" id="exp">${icon("down")}Скачать в Excel</button><button class="btn primary" id="upload">${icon("up")}Загрузить выписку</button>`) +
    (st.import_id ? `<div class="notice" style="margin-bottom:12px">Показаны платежи из одной загрузки. <a href="#/payments">Показать все</a></div>` : "") +
    `<div class="filters"><label class="search">Поиск<input id="fQ" placeholder="ЛС, фамилия, телефон или «абая 13»  (клавиша /)"></label>
      ${periodInputs(st.date_from, st.date_to)}
      <label>Банк<select id="fBank"><option value="">Все банки</option>${banks.map((b) => `<option ${b === st.bank ? "selected" : ""}>${esc(b)}</option>`).join("")}</select></label>
      <label>Статус<select id="fStatus"><option value="">Все (кроме исключённых)</option><option value="matched">Привязан к абоненту</option><option value="unmatched">Абонент не найден</option><option value="not_exported">Не выгружен в 1С</option><option value="exported">Выгружен в 1С</option><option value="ignored">Исключённые</option></select></label>
    </div><div id="chips"></div><div id="tbl" class="mt"></div>`;
  $("#chips").append(periodChips((f, t) => { $("#fFrom").value = f; $("#fTo").value = t; load(0); }));
  const load = async (offset = 0) => {
    Object.assign(st, { q: $("#fQ").value, date_from: $("#fFrom").value, date_to: $("#fTo").value, bank: $("#fBank").value, status: $("#fStatus").value, offset });
    const d = await api("/api/payments?" + qs(st));
    $("#tbl").innerHTML = d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Дата</th><th>Лицевой счёт</th><th>Плательщик</th><th>Адрес</th><th class="num">Сумма</th><th>Банк</th><th>Статус</th></tr></thead><tbody>
      ${d.rows.map((r) => `<tr class="click" data-id="${r.id}"><td class="nowrap">${dmy(r.pay_date)} <span class="small">${esc(r.pay_time)}</span></td>
        <td class="nowrap"><b>${esc(r.account || "—")}</b></td><td>${esc(r.fio)}${r.c_fio && r.c_fio.toLowerCase() !== r.fio.toLowerCase() ? `<div class="small">по базе: ${esc(r.c_fio)}</div>` : ""}</td>
        <td>${esc(r.c_address || "")}</td><td class="num"><b>${money(r.amount)}</b></td><td>${bankTag(r.bank)}</td>
        <td>${statusTag(r.status)}${r.exported_at ? ' <span class="tag grey" title="Выгружено в 1С ' + esc(r.exported_at) + '">1С ✓</span>' : ""}</td></tr>`).join("")}
      </tbody><tfoot><tr><td colspan="4">Итого по фильтру: ${num(d.count)} ${plural(d.count, "платёж", "платежа", "платежей")}</td><td class="num">${money(d.sum)}</td><td colspan="2"></td></tr></tfoot></table></div>`
      : `<div class="card empty"><b>Платежей не найдено</b>Измените период или условия поиска.</div>`;
    if (d.count > st.limit) $("#tbl").append(pager(d.count, offset, st.limit, load));
    $$("tr[data-id]", $("#tbl")).forEach((tr) => (tr.onclick = () => paymentDialog(d.rows.find((r) => r.id == tr.dataset.id), () => load(st.offset))));
  };
  $("#fQ").oninput = debounce(() => load(0));
  ["fFrom", "fTo", "fBank", "fStatus"].forEach((id) => ($("#" + id).onchange = () => load(0)));
  $("#exp").onclick = () => download("/api/payments/export?" + qs({ ...st, offset: "", limit: "" })).catch(fail);
  $("#upload").onclick = () => uploadStatement(() => load(0));
  await load(0);
};

function paymentDialog(r, after) {
  const box = modal(`<div class="modal-head"><h2>Платёж ${money(r.amount)}</h2>${statusTag(r.status)}<button class="x" data-close>×</button></div>
    <div class="kv"><span>Дата оплаты</span><span>${dmy(r.pay_date)} ${esc(r.pay_time)}</span>
    <span>Банк / источник</span><span>${bankTag(r.bank)} <button class="link-dark small" id="chBank">заменить проводку</button></span>
    <span>Лицевой счёт (из банка)</span><span><b>${esc(r.account || "не указан")}</b></span><span>Плательщик (из банка)</span><span>${esc(r.fio || "—")}</span>
    <span>Назначение</span><span>${esc(r.purpose || "—")}</span>
    ${r.client_id ? `<span>Абонент</span><span><a href="#" id="openClient">${esc(r.c_account)} — ${esc(r.c_fio)}</a><div class="small">${esc(r.c_address || "")}</div></span>` : ""}
    <span>Выгружен в 1С</span><span>${r.exported_at ? esc(r.exported_at) : "нет"}</span></div>
    <div class="modal-foot">
      ${r.status !== "ignored" ? `<button class="btn danger" id="ign" title="Например, возврат или платёж не за наши услуги">Исключить из учёта</button>` : `<button class="btn" id="unign">Вернуть в учёт</button>`}
      <button class="btn" id="assign">${r.client_id ? "Привязать к другому абоненту" : "Привязать к абоненту"}</button>
      ${r.status === "matched" ? `<button class="btn" id="rcpt">${icon("down")}Квитанция (PDF)</button>` : ""}
      <button class="btn primary" data-close>Закрыть</button></div>`);
  $("#openClient", box)?.addEventListener("click", (e) => { e.preventDefault(); clientDialog(r.client_id); });
  $("#assign", box).onclick = () => assignDialog(r, after);
  $("#chBank", box).onclick = async () => {
    const list = (await api("/api/conductings").catch(fail) || []).filter((c) => c.kind === "payment");
    const b = modal(`<div class="modal-head"><h2>Замена проводки</h2><button class="x" data-close>×</button></div>
      <p class="hint">Если платёж пришёл через другой банк или кассу, чем указано. Сумма и абонент не меняются.</p>
      <div class="form"><label class="full">Источник оплаты<select id="nb">${list.map((c) => `<option value="${esc(c.bank)}" ${c.bank === r.bank ? "selected" : ""}>${esc(c.bank)}${c.debet ? " — " + esc(c.debet) : ""}</option>`).join("")}</select></label></div>
      <div class="err" id="nbErr"></div><div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="nbGo">Заменить</button></div>`);
    $("#nbGo", b).onclick = async () => {
      try { await api(`/api/payments/${r.id}/bank`, { method: "POST", body: { bank: $("#nb", b).value } }); closeModal(); toast("Проводка заменена"); after(); }
      catch (e) { $("#nbErr", b).textContent = e.message; }
    };
  };
  $("#rcpt", box)?.addEventListener("click", () => download(`/api/payments/${r.id}/receipt`).catch(fail));
  $("#ign", box)?.addEventListener("click", async () => {
    if (!confirm("Исключить этот платёж из учёта? Он не будет учитываться в долгах, отчётах и выгрузке в 1С.")) return;
    await api(`/api/payments/${r.id}/status`, { method: "POST", body: { status: "ignored" } }).catch(fail);
    closeModal(); toast("Платёж исключён"); after();
  });
  $("#unign", box)?.addEventListener("click", async () => {
    await api(`/api/payments/${r.id}/status`, { method: "POST", body: { status: "unmatched" } }).catch(fail);
    closeModal(); toast("Платёж возвращён — привяжите его к абоненту"); after();
  });
}

// Какие новые экраны показывать (по просьбе заказчика включаются по отдельности).
const UI = {
  suggest: true,     // подсказки в «Нераспознанных» и в окне поиска абонента
  backup: true,      // блок «Резервные копии» в настройках (вторая копия, скачивание копий)
  reconcile: false,  // раздел «Сверка с банком»
};

const LEVEL = { high: ["ok", "почти наверняка"], medium: ["warn", "вероятно"], low: ["grey", "возможно"] };
const sugCard = (s) => `<div class="sug ${s.level}"><div class="sug-main"><span class="tag ${LEVEL[s.level][0]}">${LEVEL[s.level][1]}</span>
    <b>ЛС ${esc(s.account)}</b> · ${esc(s.fio)}<div class="small">${esc(s.address || "")}</div>
    <ul>${s.reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>
  <button class="btn small primary" data-sc="${s.client_id}">Это он — привязать</button></div>`;

function assignDialog(r, after) {
  const guess = r.fio ? r.fio.split(" ")[0] : r.account;
  const box = modal(`<div class="modal-head"><h2>Найти абонента для платежа</h2><button class="x" data-close>×</button></div>
    <div class="notice">${dmy(r.pay_date)} · ${bankTag(r.bank)} · <b>${money(r.amount)}</b> · ЛС из банка: <b>${esc(r.account || "—")}</b> · ${esc(r.fio)}${r.purpose ? `<div class="small">${esc(r.purpose)}</div>` : ""}</div>
    ${UI.suggest ? '<div id="aSug" class="mt"></div>' : ""}
    <label class="mt">${UI.suggest ? "Или найдите сами — по ЛС, фамилии, телефону или адресу («абая 13»)" : "Поиск по лицевому счёту, фамилии или адресу"}<input id="aQ" value="${esc(guess)}"></label>
    <div id="aRes" class="mt"></div>`, true);
  const pick = async (cid) => {
    await api(`/api/payments/${r.id}/assign`, { method: "POST", body: { client_id: Number(cid) } }).catch(fail);
    closeModal(); toast("Платёж привязан к абоненту"); after();
  };
  if (UI.suggest) api(`/api/payments/${r.id}/suggest`).then((sg) => {
    $("#aSug", box).innerHTML = sg.length ? `<h2>Подсказки программы</h2>${sg.map(sugCard).join("")}` : "";
    $$("[data-sc]", box).forEach((b) => (b.onclick = () => pick(b.dataset.sc)));
  }).catch(() => {});
  const search = async () => {
    const d = await api("/api/clients?" + qs({ q: $("#aQ").value, limit: 30 }));
    $("#aRes").innerHTML = d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Лицевой счёт</th><th>ФИО</th><th>Адрес</th><th class="num">Долг</th><th></th></tr></thead><tbody>
      ${d.rows.map((c) => `<tr><td><b>${esc(c.account)}</b></td><td>${esc(c.fio)}</td><td>${esc(c.address)}</td><td class="num">${money(c.debt)}</td><td><button class="btn small primary" data-c="${c.id}">Выбрать</button></td></tr>`).join("")}
      </tbody></table></div>` : (await api("/api/clients?limit=1")).count === 0
        ? `<div class="notice warn">База абонентов пока пустая — искать не среди кого.<br>Сначала загрузите базу:
            <a href="#/clients" data-close>Абоненты → «Загрузить базу из Excel»</a>. После загрузки платежи с правильным лицевым счётом привяжутся сами.</div>`
        : '<div class="empty">Никого не нашли. Попробуйте часть фамилии или номер дома.</div>';
    $$("[data-close]", box).forEach((b) => b.addEventListener("click", closeModal));
    $$("[data-c]", box).forEach((b) => (b.onclick = () => pick(b.dataset.c)));
  };
  $("#aQ").oninput = debounce(search);
  $("#aQ").focus();
  search();
}

// ===== Нераспознанные =====
// вид версии 1.1
Pages.unmatched = async () => {
  if (UI.suggest) return Pages.unmatchedNew();
  const p = $("#page");
  p.innerHTML = head("Нераспознанные платежи", "Платежи, для которых не нашёлся абонент по лицевому счёту") +
    `<div class="notice" style="margin-bottom:14px">Почему так бывает: плательщик ошибся в номере ЛС, указал старый номер или абонента ещё нет в базе.
     Нажмите на платёж → найдите абонента по фамилии или адресу → «Выбрать». Если платёж не наш — «Исключить из учёта».</div><div id="tbl"></div>`;
  const load = async () => {
    const d = await api("/api/payments?" + qs({ status: "unmatched", limit: 500 }));
    $("#tbl").innerHTML = d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Дата</th><th>ЛС из банка</th><th>Плательщик</th><th>Назначение</th><th class="num">Сумма</th><th>Банк</th><th></th></tr></thead><tbody>
      ${d.rows.map((r) => `<tr><td class="nowrap">${dmy(r.pay_date)}</td><td><b>${esc(r.account || "—")}</b></td><td>${esc(r.fio)}</td><td class="small">${esc(r.purpose)}</td>
        <td class="num"><b>${money(r.amount)}</b></td><td>${bankTag(r.bank)}</td><td class="nowrap"><button class="btn small primary" data-a="${r.id}">Найти абонента</button> <button class="btn small" data-i="${r.id}">…</button></td></tr>`).join("")}
      </tbody><tfoot><tr><td colspan="4">Всего: ${num(d.count)}</td><td class="num">${money(d.sum)}</td><td colspan="2"></td></tr></tfoot></table></div>`
      : `<div class="card empty"><b>Всё разобрано 🎉</b>Все платежи привязаны к абонентам.</div>`;
    $$("[data-a]").forEach((b) => (b.onclick = () => assignDialog(d.rows.find((r) => r.id == b.dataset.a), () => { load(); refreshSide(); })));
    $$("[data-i]").forEach((b) => (b.onclick = () => paymentDialog(d.rows.find((r) => r.id == b.dataset.i), () => { load(); refreshSide(); })));
  };
  await load();
};

// новый вид: с подсказками программы
Pages.unmatchedNew = async () => {
  const p = $("#page");
  p.innerHTML = head("Нераспознанные платежи", "Платежи, для которых не нашёлся абонент по лицевому счёту") +
    `<div class="notice" style="margin-bottom:14px">Почему так бывает: плательщик ошибся в номере ЛС, указал старый номер или абонента ещё нет в базе.
     Программа подсказывает, кто это скорее всего — проверьте подсказку и нажмите <b>«✓ Привязать»</b>. Нет подсказки — «Найти абонента».
     Если платёж не наш — «…» → «Исключить из учёта».</div><div id="bulk"></div><div id="tbl"></div>`;
  const reload = () => { load(); refreshSide(); };
  const load = async () => {
    $("#tbl").innerHTML = '<div class="card empty">Подбираю подсказки…</div>';
    const d = await api("/api/payments?" + qs({ status: "unmatched", limit: 500, suggest: 1 }));
    const sure = d.rows.filter((r) => r.suggestion?.level === "high");
    $("#bulk").innerHTML = sure.length ? `<div class="notice" style="margin-bottom:14px;display:flex;align-items:center;gap:12px;flex-wrap:wrap">
      <span>Для <b>${sure.length}</b> ${plural(sure.length, "платежа", "платежей", "платежей")} программа почти уверена, кто это.</span>
      <button class="btn primary small" id="bulkGo">Проверить и привязать все уверенные</button></div>` : "";
    $("#bulkGo")?.addEventListener("click", () => bulkDialog(sure, reload));
    $("#tbl").innerHTML = d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Дата</th><th>ЛС из банка</th><th>Плательщик</th><th class="num">Сумма</th><th>Подсказка программы</th><th></th></tr></thead><tbody>
      ${d.rows.map((r) => { const s = r.suggestion; return `<tr><td class="nowrap">${dmy(r.pay_date)}</td><td><b>${esc(r.account || "—")}</b></td><td>${esc(r.fio)}${r.purpose ? `<div class="small">${esc(r.purpose)}</div>` : ""}</td>
        <td class="num"><b>${money(r.amount)}</b><div style="margin-top:4px">${bankTag(r.bank)}</div></td>
        <td>${s ? `<span class="tag ${LEVEL[s.level][0]}">${LEVEL[s.level][1]}</span> <b>ЛС ${esc(s.account)}</b> · ${esc(s.fio)}<div class="small">${esc(s.reasons.join("; "))}</div>` : '<span class="small">нет подсказки</span>'}</td>
        <td><div class="act">${s ? `<button class="btn small primary" data-q="${r.id}" data-qc="${s.client_id}" title="Привязать к ЛС ${esc(s.account)}">✓ Привязать</button>` : ""}<div class="act-row"><button class="btn small${s ? "" : " primary"}" data-a="${r.id}">Найти</button><button class="btn small" data-i="${r.id}" title="Исключить и другое">…</button></div></div></td></tr>`; }).join("")}
      </tbody><tfoot><tr><td colspan="3">Всего: ${num(d.count)}</td><td class="num">${money(d.sum)}</td><td colspan="2"></td></tr></tfoot></table></div>`
      : `<div class="card empty"><b>Всё разобрано 🎉</b>Все платежи привязаны к абонентам.</div>`;
    $$("[data-q]").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      await api(`/api/payments/${b.dataset.q}/assign`, { method: "POST", body: { client_id: Number(b.dataset.qc) } }).catch(fail);
      toast("Платёж привязан"); reload();
    }));
    $$("[data-a]").forEach((b) => (b.onclick = () => assignDialog(d.rows.find((r) => r.id == b.dataset.a), reload)));
    $$("[data-i]").forEach((b) => (b.onclick = () => paymentDialog(d.rows.find((r) => r.id == b.dataset.i), reload)));
  };
  await load();
};

function bulkDialog(rows, after) {
  const box = modal(`<div class="modal-head"><h2>Привязать уверенные подсказки</h2><button class="x" data-close>×</button></div>
    <p class="hint">Проверьте список. Снимите галочку там, где сомневаетесь — такие платежи останутся в «Нераспознанных».</p>
    <div class="table-wrap" style="max-height:420px"><table><thead><tr><th></th><th>Платёж</th><th>→ Абонент</th><th>Почему</th></tr></thead><tbody>
    ${rows.map((r) => `<tr><td><input type="checkbox" checked data-b="${r.id}" data-bc="${r.suggestion.client_id}"></td>
      <td class="nowrap">${dmy(r.pay_date)} · <b>${money(r.amount)}</b><div class="small">ЛС ${esc(r.account || "—")} · ${esc(r.fio)}</div></td>
      <td><b>ЛС ${esc(r.suggestion.account)}</b><div class="small">${esc(r.suggestion.fio)}</div></td>
      <td class="small">${esc(r.suggestion.reasons.join("; "))}</td></tr>`).join("")}</tbody></table></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="bGo">Привязать отмеченные</button></div>`, true);
  $("#bGo", box).onclick = async () => {
    const items = $$("[data-b]", box).filter((c) => c.checked).map((c) => ({ payment_id: Number(c.dataset.b), client_id: Number(c.dataset.bc) }));
    if (!items.length) return closeModal();
    try {
      const r = await api("/api/payments/assign-batch", { method: "POST", body: { items } });
      closeModal(); toast(`Привязано платежей: ${r.assigned}`); after();
    } catch (e) { fail(e); }
  };
}

// ===== Абоненты =====
Pages.clients = async () => {
  const st = { q: "", sort: "regular", offset: 0, limit: 100 };     // по умолчанию — сначала платящие регулярно
  const p = $("#page");
  p.innerHTML = head("Абоненты", "База лицевых счетов", `<button class="btn" id="cExp" title="ЛС Чистого Петропавловска и ЛС СевКазЭнерго рядом">${icon("down")}Скачать список в Excel</button><button class="btn" id="imp">${icon("up")}Загрузить базу из Excel</button><button class="btn primary" id="add">${icon("plus")}Новый абонент</button>`) +
    `<div class="filters"><label class="search">Поиск<input id="fQ" placeholder="ЛС, фамилия, телефон (8 777…) или улица и дом («абая 13»)  (клавиша /)"></label>
      <label>Сортировка<select id="fSort"><option value="regular" selected>Сначала платящие регулярно</option><option value="account">По лицевому счёту</option><option value="fio">По ФИО</option><option value="address">По адресу</option><option value="debt">Сначала большой долг</option><option value="last_pay">Сначала недавно платившие</option>
        <option value="irregular">Сначала переставшие платить</option></select></label></div>
    <p class="hint" style="margin-top:-6px">«Оплаты за год» — в скольких из последних 12 месяцев (включая текущий) были оплаты.</p><div id="tbl"></div>`;
  const load = async (offset = 0) => {
    Object.assign(st, { q: $("#fQ").value, sort: $("#fSort").value, offset });
    const d = await api("/api/clients?" + qs(st));
    const reg = (m) => `<span class="tag ${m >= 10 ? "ok" : m >= 6 ? "warn" : m ? "bad" : "grey"}" title="Оплаты были в ${m} из последних 12 месяцев">${m} из 12</span>`;
    $("#tbl").innerHTML = d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Лицевой счёт</th><th title="Лицевой счёт в СевКазЭнерго">ЛС СевКазЭнерго</th><th>ФИО</th><th>Адрес</th><th>Телефон</th><th>Последняя оплата</th><th>Оплаты за год</th><th class="num">Долг</th></tr></thead><tbody>
      ${d.rows.map((c) => `<tr class="click" data-id="${c.id}"><td><b>${esc(c.account)}</b></td><td>${c.ske_account ? esc(c.ske_account) : '<span class="small">—</span>'}</td><td>${esc(c.fio)}</td><td>${esc(c.address)}</td><td class="nowrap">${esc(c.phone)}</td>
        <td>${c.last_pay ? dmy(c.last_pay) : '<span class="small">нет оплат</span>'}</td><td>${reg(c.pay_months || 0)}</td><td class="num ${c.debt > 0 ? "debt-pos" : "debt-neg"}">${c.debt < 0 ? "переплата " + money(-c.debt) : money(c.debt)}</td></tr>`).join("")}
      </tbody></table></div>`
      : st.q ? `<div class="card empty"><b>Никого не нашли</b>Проверьте написание или поищите по номеру дома.</div>`
      : `<div class="card empty"><b>База абонентов пуста</b>Выгрузите список абонентов из Municipal Service в Excel и нажмите «Загрузить базу из Excel».<br><br><button class="btn primary" id="imp2">${icon("up")}Загрузить базу из Excel</button></div>`;
    $("#imp2")?.addEventListener("click", () => importClientsDialog(() => load(0)));
    if (d.count > st.limit) $("#tbl").append(pager(d.count, offset, st.limit, load));
    $$("tr[data-id]").forEach((tr) => (tr.onclick = () => clientDialog(Number(tr.dataset.id), () => load(st.offset))));
  };
  $("#fQ").oninput = debounce(() => load(0));
  $("#fSort").onchange = () => load(0);
  $("#add").onclick = () => clientEdit(null, () => load(0));
  $("#cExp").onclick = () => download("/api/clients/export?" + qs({ q: $("#fQ").value })).catch(fail);
  $("#imp").onclick = () => importClientsDialog(() => load(0));
  await load(0);
};

async function clientDialog(id, after = () => {}) {
  const c = await api(`/api/clients/${id}`).catch(fail);
  if (!c) return;
  const box = modal(`<div class="modal-head"><h2>ЛС ${esc(c.account)} — ${esc(c.fio)}</h2><button class="x" data-close>×</button></div>
    <div class="grid g2"><div class="kv"><span>Адрес</span><span>${c.house_id ? `<a href="#" id="openHouse" title="Открыть дом">${esc(c.address || "—")}</a>` : esc(c.address || "—")}</span><span>Телефон</span><span>${esc(c.phone || "—")}</span>
      <span>ЛС СевКазЭнерго</span><span>${esc(c.ske_account || "—")}</span>
      <span>Проживающих</span><span>${c.residents ?? "—"}${ME.billing ? ` <button class="link-dark small" id="resEdit">изменить / история</button>` : ""}</span>${c.tariff ? `<span>Тариф / услуга</span><span>${esc(c.tariff)}</span>` : ""}${c.note ? `<span>Примечание</span><span>${esc(c.note)}</span>` : ""}</div>
    <div class="kv">${c.debt_date ? `<span>Долг на ${dmy(c.debt_date)}</span><span>${money(c.debt_start)}</span>` : ""}
      ${ME.billing ? `<span>Начислено${c.debt_date ? " после" : ""}</span><span>${money(c.charged_after)}</span>` : ""}
      <span>Оплачено${c.debt_date ? " после" : ""}</span><span>${money(c.paid_after)}</span>
      <span><b>Текущий долг</b></span><span class="${c.debt > 0 ? "debt-pos" : "debt-neg"}" style="font-size:18px">${c.debt < 0 ? "переплата " + money(-c.debt) : money(c.debt)}</span>
      ${c.debt_date ? `<span>Всего оплачено</span><span>${money(c.paid_total)}</span>` : ""}</div></div>
    <div class="head mt" style="margin-bottom:8px"><h2 style="margin:0">История оплат по месяцам</h2>
      <div class="actions legend"><span><i class="lg paid"></i>оплачено</span><span><i class="lg unpaid"></i>не оплачено</span><span><i class="lg none"></i>нет данных</span></div></div>
    <div id="cal"></div><div id="monthInfo" class="mt"></div>
    <div class="modal-foot" style="flex-wrap:wrap"><button class="btn" id="edit">Изменить данные</button>
      ${ME.billing ? `<button class="btn" id="stmt">${icon("log")}Выписка лицевого счёта</button><button class="btn" id="mrc">${icon("down")}Квитанция за месяц</button>
        <button class="btn" id="rcl">Перерасчёт</button>` : ""}
      <button class="btn" id="cash">${icon("cash")}Принять наличные</button><button class="btn primary" data-close>Закрыть</button></div>`, true);
  $("#edit", box).onclick = () => clientEdit(c, after);
  $("#cash", box).onclick = () => cashDialog(c, after);
  $("#stmt", box)?.addEventListener("click", () => statementDialog(c));
  $("#mrc", box)?.addEventListener("click", () => monthReceiptDialog(c));
  $("#rcl", box)?.addEventListener("click", () => recalcDialog(c, after));
  $("#resEdit", box)?.addEventListener("click", () => residentsDialog(c, after));
  $("#openHouse", box)?.addEventListener("click", (e) => { e.preventDefault(); houseDialog(c.house_id, receiptMonth(), after); });
  renderCalendar(c, box);
}

const MONTHS_SHORT = ["Янв", "Фев", "Мар", "Апр", "Май", "Июн", "Июл", "Авг", "Сен", "Окт", "Ноя", "Дек"];
const MONTHS_FULL = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"];

/** Календарь: каждый месяц — зелёный (были оплаты) или красный (не было). Клик — подробности. */
function renderCalendar(c, box) {
  const byMonth = {};
  // платёж ставится в месяц, ЗА который он (если указан в назначении), иначе — в месяц оплаты
  for (const p of c.payments) (byMonth[p.pay_date.slice(0, 7)] ||= []).push(p);
  const now = today().slice(0, 7);
  // с какого месяца ведём учёт: первая оплата, дата сверки долга или дата добавления абонента
  const start = [Object.keys(byMonth).sort()[0], c.debt_date?.slice(0, 7), c.created_at?.slice(0, 7)].filter(Boolean).sort()[0] || now;
  const years = [];
  for (let y = Number(now.slice(0, 4)); y >= Number(start.slice(0, 4)); y--) years.push(y);
  const ym = (y, m) => `${y}-${String(m + 1).padStart(2, "0")}`;
  let tracked = 0, paid = 0, streak = 0;
  for (let y = Number(start.slice(0, 4)); y <= Number(now.slice(0, 4)); y++)
    for (let m = 0; m < 12; m++) {
      const k = ym(y, m);
      if (k < start || k > now) continue;
      tracked++;
      if (byMonth[k]) { paid++; streak = 0; } else streak++;
    }
  // текущий месяц ещё идёт — не считаем его «долгом без оплаты»
  if (!byMonth[now] && streak > 0) streak--;
  $("#cal", box).innerHTML = `<div class="cal-sum">Оплачено <b>${paid}</b> ${plural(paid, "месяц", "месяца", "месяцев")} из ${tracked}
      ${streak ? ` · <span class="debt-pos">не платит ${streak} ${plural(streak, "месяц", "месяца", "месяцев")} подряд</span>` : ""}</div>
    ${years.map((y, yi) => `<div class="cal-row${yi >= 3 ? " cal-old hidden" : ""}"><div class="cal-year">${y}</div>${MONTHS_SHORT.map((name, m) => {
      const k = ym(y, m), list = byMonth[k];
      const cls = list ? "paid" : k > now ? "future" : k < start ? "none" : k === now ? "current" : "unpaid";
      const sum = list ? list.reduce((s, p) => s + p.amount, 0) : 0;
      const sub = list ? moneyShort(sum) : cls === "unpaid" ? "нет оплаты" : cls === "current" ? "пока нет" : "";
      return `<button class="cal-m ${cls}" data-m="${k}" ${cls === "future" || cls === "none" ? "disabled" : ""} title="${MONTHS_FULL[m]} ${y}">
        <b>${name}</b><small>${sub}</small>${list && list.length > 1 ? `<i class="cal-n">${list.length}</i>` : ""}</button>`;
    }).join("")}</div>`).join("")}
    ${years.length > 3 ? `<button class="link-dark small" id="calAll">Показать все годы (с ${years[years.length - 1]})</button>` : ""}`;
  $("#calAll", box)?.addEventListener("click", (e) => { $$(".cal-old", box).forEach((r) => r.classList.remove("hidden")); e.target.remove(); });
  const show = (k) => {
    $$(".cal-m", box).forEach((b) => b.classList.toggle("sel", b.dataset.m === k));
    const list = byMonth[k], [y, m] = k.split("-");
    const title = `${MONTHS_FULL[Number(m) - 1]} ${y}`;
    $("#monthInfo", box).innerHTML = !list
      ? `<div class="notice warn"><b>${title}:</b> оплат не было.${c.debt > 0 ? ` Текущий долг абонента: <b>${money(c.debt)}</b>.` : ""}</div>`
      : `<h2>${title} — оплачено ${money(list.reduce((s, p) => s + p.amount, 0))}</h2>` + list.map((p) => `
        <div class="card pay-card"><div class="pay-sum">${money(p.amount)}<div class="small">оплачено ${dmy(p.pay_date)} ${esc(p.pay_time)}</div></div>
          <div class="kv"><span>Лицевой счёт</span><span><b>${esc(p.account || c.account)}</b></span>
            <span>Плательщик (из банка)</span><span>${esc(p.fio || "—")}</span>
            <span>Банк</span><span>${bankTag(p.bank)}</span>
            ${p.purpose ? `<span>Назначение</span><span>${esc(p.purpose)}</span>` : ""}
            <span>Получен</span><span>${p.import_source === "mail" ? "📧 с почты" : "👤 загружен вручную"}${p.import_filename ? `, файл «${esc(p.import_filename)}»` : ""}</span>
            <span>Выгружен в 1С</span><span>${p.exported_at ? "да, " + dmy(p.exported_at) : "нет"}</span></div>
          <div class="pay-btns"><button class="btn primary small" data-rc="${p.id}">${icon("down")}Квитанция (PDF)</button>
            ${p.import_id ? `<button class="btn small" data-src="${p.import_id}">${icon("down")}Исходная выписка банка</button>` : ""}</div></div>`).join("");
    $$("[data-rc]", box).forEach((b) => (b.onclick = () => download(`/api/payments/${b.dataset.rc}/receipt`).catch(fail)));
    $$("[data-src]", box).forEach((b) => (b.onclick = () => download(`/api/imports/${b.dataset.src}/file`).catch(fail)));
  };
  $$(".cal-m:not([disabled])", box).forEach((b) => (b.onclick = () => show(b.dataset.m)));
  const last = Object.keys(byMonth).sort().pop();
  if (last) show(last);
  else $("#monthInfo", box).innerHTML = '<div class="empty">Оплат от этого абонента ещё не было</div>';
}

async function clientEdit(c, after) {
  const v = c || { account: "", fio: "", address: "", phone: "", residents: "", tariff: "", debt_start: 0, debt_date: ME.billing ? "" : today(), note: "", house_id: null, flat: "" };
  const houses = ME.billing ? await api("/api/houses").catch(() => []) : [];
  const resLocked = ME.billing && c;     // при начислениях проживающие меняются только с датой — через историю
  const box = modal(`<div class="modal-head"><h2>${c ? "Изменить абонента" : "Новый абонент"}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>Лицевой счёт *<input id="eAcc" value="${esc(v.account)}"></label><label>ЛС СевКазЭнерго<input id="eSke" value="${esc(v.ske_account || "")}" placeholder="если есть"></label>
    <label class="full">ФИО<input id="eFio" value="${esc(v.fio)}"></label>
    ${ME.billing ? `<label>Дом<select id="eHouse"><option value="">— без дома (адрес вручную) —</option>${houses.map((h) => `<option value="${h.id}" ${h.id == v.house_id ? "selected" : ""}>${esc(h.street)} ${esc(h.number)}${esc(h.letter || "")}</option>`).join("")}</select></label>
      <label>Квартира<input id="eFlat" value="${esc(v.flat || "")}"></label>` : ""}
    <label class="full" id="eAddrL">Адрес<input id="eAddr" value="${esc(v.address)}"></label>
    <label>Телефон<input id="ePhone" value="${esc(v.phone)}"></label><label>Кол-во проживающих<input id="eRes" type="number" min="0" value="${v.residents ?? ""}" ${resLocked ? 'disabled title="Меняется в карточке: «Проживающих — изменить / история», с датой"' : ""}></label>
    <label>Тариф / услуга<input id="eTar" value="${esc(v.tariff)}"></label><span></span>
    <label>Долг (сальдо), ₸<input id="eDebt" type="number" step="0.01" value="${v.debt_start}"></label><label>На дату<input id="eDate" type="date" value="${v.debt_date || ""}"></label>
    <label class="full">Примечание<textarea id="eNote" rows="2">${esc(v.note)}</textarea></label></div>
    <p class="hint">${ME.billing ? "Адрес собирается из справочника домов. Число проживающих у существующего абонента меняется в карточке — с датой, чтобы начисление пересчиталось. Поле «Долг на дату» оставьте пустым — долг считается по начислениям и оплатам."
      : "Долг считается так: долг на указанную дату минус все платежи, пришедшие после этой даты."}</p>
    <div class="err" id="eErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="eSave">Сохранить</button></div>`);
  const syncAddr = () => $("#eAddrL", box).classList.toggle("hidden", !!$("#eHouse")?.value);
  $("#eHouse")?.addEventListener("change", syncAddr);
  if ($("#eHouse")) syncAddr();
  $("#eSave", box).onclick = async () => {
    const body = { account: $("#eAcc").value, fio: $("#eFio").value, address: $("#eAddr").value, phone: $("#ePhone").value,
      house_id: $("#eHouse")?.value ? Number($("#eHouse").value) : null, flat: $("#eFlat")?.value || "", ske_account: $("#eSke").value.trim(),
      residents: $("#eRes").value === "" ? null : Number($("#eRes").value), tariff: $("#eTar").value,
      debt_start: Number($("#eDebt").value) || 0, debt_date: $("#eDate").value || null, note: $("#eNote").value };
    try {
      if (c) await api(`/api/clients/${c.id}`, { method: "PUT", body });
      else await api("/api/clients", { method: "POST", body });
      closeModal(); toast("Сохранено"); after();
    } catch (e) { $("#eErr").textContent = e.message; }
  };
}

function importClientsDialog(after, preset) {
  const box = modal(`<div class="modal-head"><h2>Загрузка базы абонентов</h2><button class="x" data-close>×</button></div>
    <div class="notice">1. В Municipal Service выгрузите список абонентов (с долгами) в Excel.<br>2. Перетащите файл сюда.<br>3. Проверьте, что колонки сопоставлены правильно, и нажмите «Загрузить».<br>
    Существующие абоненты обновятся, новые добавятся. Ничего не удаляется. Загружать можно повторно — например, раз в месяц для сверки долгов.</div>
    <div class="drop mt" id="dz"><b>Перетащите сюда файл Excel с абонентами</b>или нажмите, чтобы выбрать</div><div id="map"></div>`, true);
  const handle = async (file) => {
    const fd = new FormData(); fd.append("file", file);
    $("#map").innerHTML = '<div class="notice mt">Читаю файл…</div>';
    let pv;
    try { pv = await api("/api/clients/import/preview", { method: "POST", body: fd }); }
    catch (e) { $("#map").innerHTML = `<div class="notice warn mt">${esc(e.message)}</div>`; return; }
    $("#dz").classList.add("hidden");
    const opts = (sel) => `<option value="">— нет —</option>` + pv.header.map((h, j) => `<option value="${j}" ${sel === j ? "selected" : ""}>${esc(h)}</option>`).join("");
    $("#map").innerHTML = `<h2 class="mt">Какая колонка за что отвечает</h2><p class="hint">Файл: ${esc(file.name)}, строк: ${num(pv.total)}. Программа угадала колонки сама — проверьте.</p>
      <div class="form">${Object.entries(pv.fields).map(([k, name]) => `<label>${name}${k === "account" ? " *" : ""}<select data-f="${k}">${opts(pv.mapping[k])}</select></label>`).join("")}
      <label>Долг указан на дату<input type="date" id="dDate" value="${today()}"></label>
      <label class="check full"><input type="checkbox" id="upd" checked> Обновлять данные уже существующих абонентов</label></div>
      <h2 class="mt">Первые строки файла</h2>
      <div class="table-wrap" style="max-height:240px"><table><thead><tr>${pv.header.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
      <tbody>${pv.sample.map((r) => `<tr>${pv.header.map((_, j) => `<td>${esc(r[j] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      <div class="err" id="iErr"></div>
      <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="go">Загрузить ${num(pv.total)} ${plural(pv.total, "строку", "строки", "строк")}</button></div>`;
    $$("[data-close]", box).forEach((b) => (b.onclick = closeModal));
    $("#go").onclick = async () => {
      const mapping = {};
      $$("[data-f]", box).forEach((s) => { if (s.value !== "") mapping[s.dataset.f] = Number(s.value); });
      if (mapping.account === undefined) return ($("#iErr").textContent = "Укажите колонку с лицевым счётом");
      $("#go").disabled = true; $("#go").textContent = "Загружаю…";
      try {
        const r = await api("/api/clients/import/commit", { method: "POST", body: { token: pv.token, header_row: pv.header_row, mapping, debt_date: $("#dDate").value, update_existing: $("#upd").checked } });
        $("#map").innerHTML = `<div class="notice mt">Готово! Добавлено новых: <b>${num(r.added)}</b>, обновлено: <b>${num(r.updated)}</b>${r.skipped ? `, пропущено: ${num(r.skipped)}` : ""}.
          ${r.matched ? `<br>Заодно привязано ранее нераспознанных платежей: <b>${num(r.matched)}</b>.` : ""}</div><div class="modal-foot"><button class="btn primary" data-close>Готово</button></div>`;
        $$("[data-close]", box).forEach((b) => (b.onclick = () => { closeModal(); after(); }));
      } catch (e) { $("#iErr").textContent = e.message; $("#go").disabled = false; $("#go").textContent = "Загрузить"; }
    };
  };
  dropZone($("#dz", box), ".xlsx,.xls,.xlsm,.csv,.pdf", handle);
  if (preset) handle(preset);
}

// ===== Начисления, дома, квитанции =====
const ymNow = () => today().slice(0, 7);
const ymAdd = (ym, n) => iso(new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)) - 1 + n, 1, 12)).slice(0, 7);
const ymTitle = (ym) => `${MONTHS_FULL[Number(ym.slice(5, 7)) - 1]} ${ym.slice(0, 4)}`;
// квитанции делают в начале месяца — за прошлый месяц, с долгом на 1-е число следующего
const receiptMonth = () => ymAdd(ymNow(), -1);
const monthInput = (id, v) => `<input type="month" id="${id}" value="${v}">`;
const debtCell = (v) => `<td class="num ${v > 0 ? "debt-pos" : "debt-neg"}">${v < 0 ? "перепл. " + money(-v) : money(v)}</td>`;

Pages.houses = async (params) => {
  const ctrls = await api("/api/controllers");
  const p = $("#page");
  p.innerHTML = head("Дома и квитанции", "Нажмите «Квитанции» — получите PDF сразу на всех жильцов дома (по 2 на лист A4)",
      `<button class="btn" id="hlX" title="Отмеченные галочками дома, а если ничего не отмечено — все по фильтру">${icon("down")}Список домов (Excel)</button>
       <button class="btn primary" id="hlP" title="Для печати">${icon("down")}Список домов (PDF)</button>
       <button class="btn" id="hlR" title="Отчёт по абонентам для контролёра по отмеченным домам — за месяц из поля «Квитанции за месяц»">${icon("down")}Отчёт контролёра по отмеченным (PDF)</button>`) +
    `<div class="filters"><label class="search">Улица, дом<input id="fQ" placeholder="например «победы 3» или «жамбыла»"></label>
      <label>Контролёр<select id="fCtrl"><option value="0">Все</option>${ctrls.filter((c) => c.active).map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <label>Месяц (квитанции и отчёт)${monthInput("fMonth", params.get("month") || receiptMonth())}</label></div>
    <p class="hint" style="margin-top:-6px">В квитанции: долг на 1-е число, начислено, перерасчёт, оплачено (все банки, касса и контролёр), долг на 1-е число следующего месяца.
      <b>«Отчёт контролёру»</b> — список квартир дома для обхода, как в Municipal Service: долг на 1-е число месяца, начислено, оплачено по сегодня и текущий долг.</p>
    <div id="tbl"></div>`;
  const load = async () => {
    const rows = await api("/api/houses?" + qs({ q: $("#fQ").value, controller_id: $("#fCtrl").value }));
    $("#tbl").innerHTML = rows.length ? `<div class="table-wrap"><table><thead><tr><th><input type="checkbox" id="hsAll" title="Отметить все"></th><th>Дом</th><th>Контролёр</th><th class="num">Абонентов</th><th class="num" title="Проживающих">Прожив.</th><th class="num">Должников</th><th class="num">Долг</th><th></th></tr></thead><tbody>
      ${rows.map((h) => `<tr class="click" data-id="${h.id}"><td><input type="checkbox" data-hs="${h.id}"></td><td><b>${esc(h.street)} ${esc(h.number)}${h.letter ? `"${esc(h.letter)}"` : ""}</b>${h.evro ? ' <span class="tag grey" title="Тариф для домов с евроконтейнером">евро</span>' : ""}${h.closed ? ' <span class="tag bad">закрыт</span>' : ""}</td>
        <td>${esc(h.controller || "—")}</td><td class="num">${num(h.clients)}</td><td class="num">${num(h.residents)}</td><td class="num">${num(h.debtors)}</td>${debtCell(h.debt)}
        <td class="nowrap"><div class="house-btns"><button class="btn small primary" data-rc="${h.id}">${icon("down")}Квитанции</button>
          <button class="btn small" data-cr="${h.id}" title="Отчёт по абонентам этого дома для контролёра (PDF)">${icon("down")}Отчёт контролёру</button></div></td></tr>`).join("")}
      </tbody><tfoot><tr><td colspan="3">Домов: ${num(rows.length)}</td><td class="num">${num(rows.reduce((s, h) => s + h.clients, 0))}</td><td class="num">${num(rows.reduce((s, h) => s + h.residents, 0))}</td>
        <td class="num">${num(rows.reduce((s, h) => s + h.debtors, 0))}</td><td class="num">${money(rows.reduce((s, h) => s + h.debt, 0))}</td><td></td></tr></tfoot></table></div>`
      : `<div class="card empty"><b>Домов не найдено</b>${ME.billing ? "Измените условия поиска." : "Дома появляются после переноса базы из Municipal Service."}</div>`;
    $$("[data-rc]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); houseReceipts(b.dataset.rc, $("#fMonth").value); }));
    $$("[data-cr]").forEach((b) => (b.onclick = (e) => { e.stopPropagation(); controllerPdf(b, b.dataset.cr, $("#fMonth").value); }));
    $$("[data-hs]").forEach((i) => (i.onclick = (e) => e.stopPropagation()));
    $("#hsAll")?.addEventListener("change", (e) => $$("[data-hs]").forEach((i) => (i.checked = e.target.checked)));
    $$("tr[data-id]").forEach((tr) => (tr.onclick = () => houseDialog(Number(tr.dataset.id), $("#fMonth").value, load)));
  };
  $("#fQ").oninput = debounce(load);
  $("#fCtrl").onchange = load;
  const houseList = (fmt) => {
    const ids = $$("[data-hs]").filter((i) => i.checked).map((i) => i.dataset.hs).join(",");
    download("/api/houses/export?" + qs({ ids, q: ids ? "" : $("#fQ").value, controller_id: ids ? "" : $("#fCtrl").value, fmt })).catch(fail);
  };
  $("#hlX").onclick = () => houseList("xlsx");
  $("#hlP").onclick = () => houseList("pdf");
  $("#hlR").onclick = (e) => {
    const ids = $$("[data-hs]").filter((i) => i.checked).map((i) => i.dataset.hs);
    if (!ids.length) return toast("Отметьте галочками дома слева", true);
    controllerPdf(e.currentTarget, ids.join(","), $("#fMonth").value);
  };
  await load();
};

/** Отчёт по абонентам для контролёра (PDF) по одному или нескольким домам. Кнопка показывает, что идёт работа,
 *  и не даёт нажать второй раз, пока файл формируется (на слабом ноутбуке это может занять несколько секунд). */
async function controllerPdf(btn, houseIds, month) {
  if (!month) return toast("Выберите месяц", true);
  if (btn.disabled) return;
  const t = btn.innerHTML;
  btn.disabled = true; btn.textContent = "Формирую…";
  try { await download("/api/reports/controller?" + qs({ fmt: "pdf", month, house_ids: houseIds })); } catch (er) { fail(er); }
  btn.disabled = false; btn.innerHTML = t;
}

function houseReceipts(hid, month) {
  if (!month) return toast("Выберите месяц", true);
  download(`/api/houses/${hid}/receipts?month=${month}`).catch(fail);
}

async function houseDialog(hid, month = receiptMonth(), after = () => {}) {
  const h = await api(`/api/houses/${hid}`).catch(fail);
  if (!h) return;
  const box = modal(`<div class="modal-head"><h2>${esc(h.title)}</h2><button class="x" data-close>×</button></div>
    <div class="kv"><span>Контролёр</span><span>${esc(h.controller || "—")}</span>
      <span>Тариф</span><span>${h.evro ? "дом с евроконтейнером" : "обычный"}</span>
      <span>Абонентов</span><span>${num(h.clients.length)}, проживает ${num(h.clients.reduce((s, c) => s + (c.residents || 0), 0))} чел.</span></div>
    <div class="filters mt" style="margin-bottom:8px"><label>Месяц${monthInput("hMonth", month)}</label>
      <button class="btn primary" id="hRc" style="margin-bottom:1px">${icon("down")}Квитанции на весь дом</button>
      <button class="btn" id="hSel" style="margin-bottom:1px">${icon("down")}Квитанции на отмеченных</button>
      <button class="btn" id="hRecalc" style="margin-bottom:1px" title="Например, если начисление за месяц по дому сделано ошибочно">Перерасчёт по дому…</button>
      <button class="btn" id="hRep" style="margin-bottom:1px" title="Отчёт по абонентам для контролёра, как в Municipal Service">${icon("down")}Отчёт контролёру (PDF)</button>
      ${ME.role === "admin" ? '<button class="btn" id="hEdit" style="margin-bottom:1px">Изменить дом…</button>' : ""}</div>
    <div class="table-wrap" style="max-height:52vh"><table><thead><tr><th><input type="checkbox" id="hAll" title="Отметить всех"></th><th>Кв.</th><th>ЛС</th><th>ФИО</th><th class="num">Прож.</th><th>Последняя оплата</th><th class="num">Долг</th></tr></thead><tbody>
    ${h.clients.map((c) => `<tr class="click" data-id="${c.id}"><td><input type="checkbox" data-ck="${c.id}"></td><td>${esc(c.flat || "—")}</td><td><b>${esc(c.account)}</b></td><td>${esc(c.fio)}</td>
      <td class="num">${c.residents ?? "—"}</td><td>${c.last_pay ? dmy(c.last_pay) : '<span class="small">нет</span>'}</td>${debtCell(c.debt)}</tr>`).join("")}
    </tbody></table></div>
    <div class="modal-foot"><button class="btn primary" data-close>Закрыть</button></div>`, true);
  const checked = () => $$("[data-ck]", box).filter((i) => i.checked).map((i) => Number(i.dataset.ck));
  $("#hAll", box).onchange = (e) => $$("[data-ck]", box).forEach((i) => (i.checked = e.target.checked));
  $$("[data-ck]", box).forEach((i) => (i.onclick = (e) => e.stopPropagation()));
  $$("tr[data-id]", box).forEach((tr) => (tr.onclick = () => clientDialog(Number(tr.dataset.id), after)));
  $("#hRc", box).onclick = () => houseReceipts(hid, $("#hMonth", box).value);
  $("#hSel", box).onclick = () => {
    const ids = checked();
    if (!ids.length) return toast("Отметьте галочками квартиры", true);
    download(`/api/houses/${hid}/receipts?` + qs({ month: $("#hMonth", box).value, ids: ids.join(",") })).catch(fail);
  };
  $("#hRecalc", box).onclick = () => houseRecalcDialog(h, $("#hMonth", box).value, checked(), after);
  $("#hRep", box).onclick = (e) => controllerPdf(e.currentTarget, hid, $("#hMonth", box).value);
  $("#hEdit", box)?.addEventListener("click", async () => {
    const [streets, ctrls] = await Promise.all([api("/api/streets"), api("/api/controllers")]);
    houseEdit({ ...h, street: h.street }, streets, ctrls, () => houseDialog(hid, $("#hMonth")?.value || month, after));
  });
}

function houseRecalcDialog(h, month, ids, after) {
  const box = modal(`<div class="modal-head"><h2>Перерасчёт по дому ${esc(h.title)}</h2><button class="x" data-close>×</button></div>
    <p class="hint">Снимает начисление за выбранный месяц — долг жильцов уменьшится на начисленную сумму.
      Используйте, если начисление по дому сделано по ошибке (например, дом не обслуживался). Операцию можно отменить.</p>
    <div class="form"><label>Месяц${monthInput("rMonth", month)}</label>
      <label>Кому<select id="rWho"><option value="all">Всем абонентам дома (${h.clients.length})</option>${ids.length ? `<option value="sel" selected>Только отмеченным (${ids.length})</option>` : ""}</select></label>
      <label class="full">Причина (будет видна в выписке)<input id="rCom" placeholder="например: дом не обслуживался"></label></div>
    <div class="err" id="rErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="rGo">Сделать перерасчёт</button></div>`);
  $("#rGo", box).onclick = async () => {
    const m = $("#rMonth", box).value;
    if (!m) return void ($("#rErr", box).textContent = "Укажите месяц");
    try {
      const r = await api(`/api/houses/${h.id}/recalc`, { method: "POST", body: { month: m, comment: $("#rCom", box).value, client_ids: $("#rWho", box).value === "sel" ? ids : null } });
      const res = modal(`<div class="modal-head"><h2>Перерасчёт сделан</h2></div>
        <div class="notice">${ymTitle(m)}: снято начисление у <b>${num(r.clients)}</b> абонентов на сумму <b>${money(r.total)}</b>.
          ${r.clients ? "" : "<br>За этот месяц у абонентов дома нечего снимать (начисления не было или оно уже снято)."}</div>
        <div class="modal-foot">${r.clients && ME.role === "admin" ? `<button class="btn" id="undo">Отменить перерасчёт</button>` : ""}<button class="btn primary" data-close>Готово</button></div>`);
      $$("[data-close]", res).forEach((b) => (b.onclick = () => { closeModal(); after(); }));
      $("#undo", res)?.addEventListener("click", async () => {
        await api(`/api/billing/undo/${encodeURIComponent(r.batch)}`, { method: "POST" }).catch(fail);
        closeModal(); toast("Перерасчёт отменён"); after();
      });
    } catch (e) { $("#rErr", box).textContent = e.message; }
  };
}

Pages.billing = async () => {
  if (ME.role !== "admin") return void ($("#page").innerHTML = head("Начисления") + '<div class="card empty">Доступно только администратору</div>');
  const st = await api("/api/billing/status");
  const p = $("#page");
  const next = st.next;
  p.innerHTML = head("Начисления", "Ежемесячное начисление за вывоз мусора: проживающие × тариф") +
    `<div class="card"><h2>Начислить за месяц</h2>
      <p class="hint">Начисление делается один раз в месяц на всех абонентов. Если число проживающих менялось внутри месяца — сумма считается по дням.
        Закрытые дома пропускаются. Перед начислением программа сохраняет резервную копию базы.</p>
      <div class="filters" style="margin:0"><label>Месяц${monthInput("bMonth", next)}</label>
        <button class="btn" id="bPrev" style="margin-bottom:1px">Посчитать (без записи)</button>
        <button class="btn primary" id="bRun" style="margin-bottom:1px">Начислить</button></div>
      <div id="bRes" class="mt"></div></div>
    <div class="card mt"><h2>Закрытие отчётного периода</h2>
      <p class="hint">Закрытый месяц защищён: в нём нельзя отменить начисление, принять наличные задним числом, исключить платёж или заменить проводку.
        Банковские выписки, которые пришли с опозданием, по-прежнему загружаются.</p>
      <div class="filters" style="margin:0">${st.closed_until ? `<span style="margin:0 12px 8px 0">Закрыт по <b>${ymTitle(st.closed_until)}</b> включительно.</span>
        <button class="btn" id="pOpen" style="margin-bottom:1px">Открыть период</button>` : '<span style="margin:0 12px 8px 0">Сейчас все месяцы открыты.</span>'}
        <label>Закрыть по месяц${monthInput("pMonth", ymAdd(ymNow(), -1))}</label><button class="btn primary" id="pClose" style="margin-bottom:1px">Закрыть период</button>
        <button class="btn" id="pCheck" style="margin-bottom:1px" title="Сверить долг каждого абонента с суммой всех его операций">Проверка сальдо</button></div>
      <div id="pRes" class="mt"></div></div>
    <div class="grid g2 mt">
      <div class="card"><h2>Начисления по месяцам</h2>${st.months.length ? `<div class="table-wrap"><table><thead><tr><th>Месяц</th><th class="num">Абонентов</th><th class="num">Начислено</th><th class="num">Перерасчёт</th><th>Откуда</th><th></th></tr></thead><tbody>
        ${st.months.map((m) => `<tr><td>${ymTitle(m.month)}</td><td class="num">${num(m.clients)}</td><td class="num">${money(m.charged)}</td><td class="num">${money(m.recalc)}</td>
          <td>${m.source === "app" ? "эта программа" : m.source === "ms" ? '<span class="small">Municipal Service</span>' : '<span class="small">только перерасчёты</span>'}</td>
          <td>${m.source === "app" ? `<button class="btn small danger" data-cancel="${m.month}">Отменить</button>` : ""}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">Начислений ещё не было</div>'}</div>
      <div class="card"><h2>Тарифы</h2>
        <div class="table-wrap"><table><thead><tr><th>Действует с</th><th class="num">Обычный дом, ₸/чел</th><th class="num">С евроконтейнером, ₸/чел</th><th></th></tr></thead><tbody>
        ${st.tariffs.map((t) => `<tr><td>${dmy(t.date_from)}</td><td class="num">${money(t.t0)}</td><td class="num">${money(t.t1)}</td><td><button class="link-dark small" data-tdel="${t.id}">удалить</button></td></tr>`).join("") || '<tr><td colspan="4" class="empty">Тарифов нет</td></tr>'}</tbody></table></div>
        <h2 class="mt" style="font-size:15px">Новый тариф</h2>
        <div class="filters" style="margin:0"><label>С даты<input type="date" id="tFrom" value="${next}-01"></label>
          <label>Обычный<input type="number" id="tT0" style="width:110px" value="${st.tariffs[0]?.t0 ?? ""}"></label>
          <label>Евро<input type="number" id="tT1" style="width:110px" value="${st.tariffs[0]?.t1 ?? ""}"></label>
          <button class="btn primary" id="tAdd" style="margin-bottom:1px">Добавить</button></div></div>
    </div>`;
  const preview = async () => {
    const r = await api("/api/billing/preview", { method: "POST", body: { month: $("#bMonth").value } });
    $("#bRes").innerHTML = `<div class="notice">${esc(r.title)}: будет начислено <b>${money(r.total)}</b> на <b>${num(r.clients)}</b> абонентов.</div>`;
    return r;
  };
  $("#bPrev").onclick = () => preview().catch((e) => ($("#bRes").innerHTML = `<div class="notice warn">${esc(e.message)}</div>`));
  $("#bRun").onclick = async () => {
    try {
      const pv = await preview();
      if (!confirm(`Начислить за ${pv.title} — ${money(pv.total)} на ${num(pv.clients)} абонентов?`)) return;
      // перед начислением сохраняется копия всей базы — это около полуминуты, кнопку блокируем
      $("#bRun").disabled = $("#bPrev").disabled = true;
      $("#bRun").textContent = "Начисляю…";
      $("#bRes").innerHTML = '<div class="notice">Сохраняю резервную копию и начисляю — это до 1 минуты. Не закрывайте окно.</div>';
      const r = await api("/api/billing/run", { method: "POST", body: { month: $("#bMonth").value } });
      toast(`Начислено за ${r.title}: ${money(r.total)}`); route();
    } catch (e) {
      $("#bRes").innerHTML = `<div class="notice warn">${esc(e.message)}</div>`;
      $("#bRun").disabled = $("#bPrev").disabled = false;
      $("#bRun").textContent = "Начислить";
    }
  };
  $$("[data-cancel]").forEach((b) => (b.onclick = async () => {
    if (!confirm(`Отменить начисление за ${ymTitle(b.dataset.cancel)}? Долги абонентов уменьшатся на начисленные суммы. Потом можно начислить заново.`)) return;
    await api("/api/billing/cancel", { method: "POST", body: { month: b.dataset.cancel } }).catch(fail);
    toast("Начисление отменено"); route();
  }));
  $("#pClose").onclick = async () => {
    const m = $("#pMonth").value;
    if (!confirm(`Закрыть отчётный период по ${ymTitle(m)} включительно?`)) return;
    await api("/api/billing/close", { method: "POST", body: { month: m } }).then(() => { toast("Период закрыт"); route(); }).catch(fail);
  };
  $("#pOpen")?.addEventListener("click", async () => {
    if (!confirm("Открыть закрытый период? Операции прошлых месяцев снова можно будет менять.")) return;
    await api("/api/billing/reopen", { method: "POST" }).then(() => { toast("Период открыт"); route(); }).catch(fail);
  });
  $("#pCheck").onclick = async () => {
    $("#pRes").innerHTML = '<div class="notice">Проверяю… это может занять до минуты.</div>';
    const r = await api("/api/billing/check-saldo", { method: "POST" }).catch(fail);
    if (!r) return;
    $("#pRes").innerHTML = r.fixed_count ? `<div class="notice warn">Проверено ${num(r.clients)} абонентов. Исправлено расхождений: <b>${num(r.fixed_count)}</b>.
      <div class="small">${r.fixed.slice(0, 20).map((x) => `ЛС ${esc(x.account)}: было ${money(x.was)}, стало ${money(x.now)}`).join("<br>")}</div></div>`
      : `<div class="notice">Проверено ${num(r.clients)} абонентов — расхождений нет ✓</div>`;
  };
  $$("[data-tdel]").forEach((b) => (b.onclick = async () => {
    if (!confirm("Удалить тариф?")) return;
    await api(`/api/tariffs/${b.dataset.tdel}`, { method: "DELETE" }).then(route).catch(fail);
  }));
  $("#tAdd").onclick = () => api("/api/tariffs", { method: "POST", body: { date_from: $("#tFrom").value, t0: Number($("#tT0").value), t1: Number($("#tT1").value) } })
    .then(() => { toast("Тариф добавлен"); route(); }).catch(fail);
};

/** Изменение числа проживающих с даты + история изменений. */
async function residentsDialog(c, after) {
  const hist = await api(`/api/clients/${c.id}/residents`).catch(fail);
  if (!hist) return;
  const box = modal(`<div class="modal-head"><h2>Проживающие — ЛС ${esc(c.account)}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>Сколько проживает теперь<input type="number" id="rVal" min="0" max="50" value="${c.residents ?? 0}"></label>
      <label>С какого числа<input type="date" id="rDate" value="${today()}"></label>
      <label class="full">Комментарий<input id="rCom" placeholder="например: заявление жильца, справка"></label>
      <label class="check full"><input type="checkbox" id="rAuto" checked> Пересчитать уже начисленные месяцы (если дата в прошлом)</label></div>
    <p class="hint">Например: с 13 июня проживает 2 человека вместо 3 — за июнь начислится по дням: 12 дней за троих и 18 дней за двоих.</p>
    <div class="err" id="rErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="rGo">Сохранить</button></div>
    <h2 class="mt">История изменений</h2>
    ${hist.length ? `<div class="table-wrap" style="max-height:240px"><table><thead><tr><th>С даты</th><th class="num">Было</th><th class="num">Стало</th><th>Комментарий</th><th>Кто</th></tr></thead><tbody>
      ${hist.map((h) => `<tr><td>${h.change_date <= "2000-01-01" ? "изначально" : dmy(h.change_date)}</td><td class="num">${h.old_value ?? "—"}</td><td class="num"><b>${h.new_value}</b></td><td>${esc(h.comment || "")}</td><td class="small">${esc(h.user_name || "")}</td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">Изменений не было</div>'}`, true);
  $("#rGo", box).onclick = async () => {
    try {
      const r = await api(`/api/clients/${c.id}/residents`, { method: "POST", body: { value: Number($("#rVal", box).value), date: $("#rDate", box).value, comment: $("#rCom", box).value, auto_recalc: $("#rAuto", box).checked } });
      toast(`Проживающих: ${r.old} → ${r.new}` + (r.recalcs.length ? `. Перерасчёт: ${r.recalcs.map((x) => `${ymTitle(x.month)} ${money(x.amount)}`).join(", ")}` : ""));
      clientDialog(c.id, after); after();
    } catch (e) { $("#rErr", box).textContent = e.message; }
  };
}

function cashDialog(c, after) {
  const box = modal(`<div class="modal-head"><h2>Приём наличных — ЛС ${esc(c.account)}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>Сумма, ₸<input type="number" id="cSum" min="1" step="1"></label><label>Дата оплаты<input type="date" id="cDate" value="${today()}"></label>
      <label>Где принята<select id="cCh"><option value="office">Касса офиса</option><option value="controller">Через контролёра</option></select></label>
      <label>№ квитанции / ПКО<input id="cDoc"></label><label class="full">Комментарий<input id="cCom"></label></div>
    <p class="hint">Оплата засчитывается в том месяце, когда внесена, и сразу уменьшает долг. В выписке и квитанции видно, что это наличные (касса или контролёр).</p>
    <div class="err" id="cErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="cGo">Принять оплату</button></div>`);
  $("#cGo", box).onclick = async () => {
    try {
      await api("/api/payments/cash", { method: "POST", body: { client_id: c.id, amount: Number($("#cSum", box).value), pay_date: $("#cDate", box).value, channel: $("#cCh", box).value, doc_no: $("#cDoc", box).value, comment: $("#cCom", box).value } });
      toast("Оплата принята"); clientDialog(c.id, after); after();
    } catch (e) { $("#cErr", box).textContent = e.message; }
  };
}

function recalcDialog(c, after) {
  const box = modal(`<div class="modal-head"><h2>Перерасчёт — ЛС ${esc(c.account)}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>За месяц${monthInput("pMonth", ymNow())}</label><label>Сумма, ₸<input type="number" id="pSum" step="0.01"></label>
      <label class="full">Причина<input id="pCom" placeholder="например: временно не проживали"></label></div>
    <p class="hint">Положительная сумма <b>уменьшает</b> долг, отрицательная — доначисляет (как в Municipal Service).</p>
    <div class="err" id="pErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="pGo">Сохранить</button></div>`);
  $("#pGo", box).onclick = async () => {
    try {
      await api(`/api/clients/${c.id}/recalc`, { method: "POST", body: { month: $("#pMonth", box).value, amount: Number($("#pSum", box).value), comment: $("#pCom", box).value } });
      toast("Перерасчёт сохранён"); clientDialog(c.id, after); after();
    } catch (e) { $("#pErr", box).textContent = e.message; }
  };
}

/** Выписка лицевого счёта за период: долг на начало, по месяцам начислено/перерасчёт/оплачено (с банком), долг на конец. */
function statementDialog(c) {
  const box = modal(`<div class="modal-head"><h2>Выписка лицевого счёта ${esc(c.account)}</h2><button class="x" data-close>×</button></div>
    <div class="filters" style="margin:0"><label>С<input type="date" id="sFrom" value="${today().slice(0, 4)}-01-01"></label><label>По<input type="date" id="sTo" value="${today()}"></label>
      <button class="btn" id="sPdf" style="margin-bottom:1px">${icon("down")}PDF для печати</button><button class="btn" id="sXls" style="margin-bottom:1px">${icon("down")}Excel</button></div>
    <div id="sBody" class="mt"></div><div class="modal-foot"><button class="btn primary" data-close>Закрыть</button></div>`, true);
  const q = () => qs({ date_from: $("#sFrom", box).value, date_to: $("#sTo", box).value });
  const load = async () => {
    let st;
    try { st = await api(`/api/clients/${c.id}/statement?` + q()); }
    catch (e) { $("#sBody", box).innerHTML = `<div class="notice warn">${esc(e.message)}</div>`; return; }
    const kind = { charge: "Начислено", recalc: "Перерасчёт", payment: "Оплата" };
    $("#sBody", box).innerHTML = `<div class="grid g4"><div class="card stat"><div class="label">Долг на ${dmy(st.date_from)}</div><div class="value">${st.opening < 0 ? "перепл. " + money(-st.opening) : money(st.opening)}</div></div>
      <div class="card stat"><div class="label">Начислено</div><div class="value">${money(st.charged)}</div><div class="note">перерасчёт ${money(st.recalc)}</div></div>
      <div class="card stat"><div class="label">Оплачено</div><div class="value">${money(st.paid)}</div></div>
      <div class="card stat ${st.closing > 0 ? "bad" : ""}"><div class="label">Долг на ${dmy(st.date_to)}</div><div class="value">${st.closing < 0 ? "перепл. " + money(-st.closing) : money(st.closing)}</div></div></div>
      <div class="table-wrap mt" style="max-height:46vh"><table><thead><tr><th>Месяц</th><th>Дата</th><th>Операция</th><th class="num">Сумма</th><th>Подробно</th></tr></thead><tbody>
      ${st.months.map((m) => m.rows.map((o, i) => `<tr><td>${i ? "" : `<b>${esc(m.title)}</b>`}</td><td>${dmy(o.date)}</td><td>${kind[o.type]}</td>
        <td class="num ${o.type === "payment" ? "debt-neg" : ""}">${money(o.amount)}</td><td>${o.type === "payment" ? bankTag(o.comment) : esc(o.comment || "")}</td></tr>`).join("")).join("")
        || '<tr><td colspan="5" class="empty">За период операций нет</td></tr>'}</tbody></table></div>`;
  };
  ["sFrom", "sTo"].forEach((id) => ($("#" + id, box).onchange = load));
  $("#sPdf", box).onclick = () => download(`/api/clients/${c.id}/statement?fmt=pdf&` + q()).catch(fail);
  $("#sXls", box).onclick = () => download(`/api/clients/${c.id}/statement?fmt=xlsx&` + q()).catch(fail);
  load();
}

function monthReceiptDialog(c) {
  const box = modal(`<div class="modal-head"><h2>Квитанция за месяц — ЛС ${esc(c.account)}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>Месяц${monthInput("mMonth", receiptMonth())}</label></div>
    <p class="hint">Долг указывается на 1-е число следующего месяца (за сентябрь — на 01.10).</p>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="mGo">${icon("down")}Скачать PDF</button></div>`);
  $("#mGo", box).onclick = () => download(`/api/clients/${c.id}/receipt?month=${$("#mMonth", box).value}`).catch(fail);
}

/** Отчёт по абонентам контролёра за месяц (как в Municipal Service): по домам. */
async function controllerReport(el) {
  const ctrls = (await api("/api/controllers")).filter((c) => c.active);
  el.innerHTML = `<h2>Отчёт по абонентам контролёра</h2>
    <div class="filters" style="margin:0"><label>Контролёр<select id="crC">${ctrls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}<option value="0">Все</option></select></label>
      <label>Дом<select id="crH"><option value="">Все дома контролёра</option></select></label>
      <label>Месяц${monthInput("crM", receiptMonth())}</label>
      <button class="btn" id="crShow" style="margin-bottom:1px">Показать</button>
      <button class="btn primary" id="crPdf" style="margin-bottom:1px">${icon("down")}PDF для печати</button>
      <button class="btn" id="crX" style="margin-bottom:1px">${icon("down")}Excel (по каждому абоненту)</button></div>
    <p class="hint">Как «Отчёт по абонентам. Контроллер» в Municipal Service: по каждому дому — абоненты, долг на 1-е число месяца, начислено, перерасчёт и оплачено с 1-го числа по сегодня, текущий долг. В PDF каждый дом на отдельной странице с подписью директора. Отчёт по одному дому быстрее всего сделать на странице «Дома» — кнопка «Отчёт контролёру» в строке дома.</p>
    <div id="crBody" class="mt"></div>`;
  const loadHouses = async () => {
    const hs = await api("/api/houses?" + qs({ controller_id: $("#crC").value })).catch(() => []);
    $("#crH").innerHTML = `<option value="">Все дома (${num(hs.length)})</option>` + hs.map((h) => `<option value="${h.id}">${esc(h.street)} ${esc(h.number)}${h.letter ? `"${esc(h.letter)}"` : ""}</option>`).join("");
  };
  $("#crC").onchange = loadHouses;
  loadHouses();
  const q = () => qs({ month: $("#crM").value, controller_id: $("#crH").value ? 0 : $("#crC").value, house_ids: $("#crH").value });
  $("#crX").onclick = () => download("/api/reports/controller?fmt=xlsx&" + q()).catch(fail);
  $("#crPdf").onclick = async (e) => {
    const b = e.currentTarget, t = b.innerHTML;
    b.disabled = true; b.textContent = "Формирую…";
    try { await download("/api/reports/controller?fmt=pdf&" + q()); } catch (er) { fail(er); }
    b.disabled = false; b.innerHTML = t;
  };
  $("#crShow").onclick = async () => {
    const d = await api("/api/reports/controller?" + q()).catch(fail);
    if (!d) return;
    const T = d.houses.reduce((a, h) => { for (const k in h.tot) a[k] = (a[k] || 0) + h.tot[k]; a.n += h.rows.length; return a; }, { n: 0 });
    $("#crBody").innerHTML = `<div class="table-wrap" style="max-height:60vh"><table><thead><tr><th>Дом</th><th class="num">Абонентов</th><th class="num">Долг на начало</th><th class="num">Начислено</th><th class="num">Перерасчёт</th><th class="num">Оплачено</th><th class="num">Долг текущий</th></tr></thead><tbody>
      ${d.houses.map((h) => `<tr class="click" data-h="${h.house_id}"><td>${esc(h.title)}</td><td class="num">${num(h.rows.length)}</td><td class="num">${money(h.tot.opening)}</td><td class="num">${money(h.tot.charged)}</td>
        <td class="num">${money(h.tot.recalc)}</td><td class="num">${money(h.tot.paid)}</td>${debtCell(h.tot.closing)}</tr>`).join("")}</tbody>
      <tfoot><tr><td>Итого: ${esc(d.controller)}, ${esc(d.title)}</td><td class="num">${num(T.n)}</td><td class="num">${money(T.opening)}</td><td class="num">${money(T.charged)}</td><td class="num">${money(T.recalc)}</td><td class="num">${money(T.paid)}</td><td class="num">${money(T.closing)}</td></tr></tfoot></table></div>`;
    $$("tr[data-h]", $("#crBody")).forEach((tr) => (tr.onclick = () => Number(tr.dataset.h) && houseDialog(Number(tr.dataset.h), $("#crM").value)));
  };
}

// ===== Справочники: дома, улицы, контролёры, проводки =====
Pages.refs = async (params) => {
  if (ME.role !== "admin") return void ($("#page").innerHTML = head("Справочники") + '<div class="card empty">Доступно только администратору</div>');
  const tab = params.get("tab") || "houses";
  const tabs = [["houses", "Дома"], ["streets", "Улицы"], ["controllers", "Контролёры"], ["conductings", "Проводки"]];
  $("#page").innerHTML = head("Справочники", "Как в Municipal Service: дома, улицы, контролёры и проводки для 1С") +
    `<div class="chips" style="margin-bottom:14px">${tabs.map(([k, n]) => `<a class="chip ${k === tab ? "on" : ""}" href="#/refs?tab=${k}">${n}</a>`).join("")}</div><div id="refBody"></div>`;
  await RefTabs[tab]($("#refBody"));
};

const RefTabs = {};
const yesNo = (v) => (v ? "✓" : "");

RefTabs.houses = async (el) => {
  const [streets, ctrls] = await Promise.all([api("/api/streets"), api("/api/controllers")]);
  el.innerHTML = `<div class="filters"><label class="search">Улица, дом<input id="rq" placeholder="например «победы»"></label>
      <label>Контролёр<select id="rc"><option value="0">Все</option>${ctrls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
      <button class="btn primary" id="hAdd" style="margin-bottom:1px">${icon("plus")}Новый дом</button>
      <button class="btn" id="hMove" style="margin-bottom:1px" title="Передать отмеченные дома другому контролёру">Передать отмеченные контролёру…</button></div><div id="rt"></div>`;
  const load = async () => {
    const rows = await api("/api/houses?" + qs({ q: $("#rq").value, controller_id: $("#rc").value }));
    $("#rt").innerHTML = `<div class="table-wrap"><table><thead><tr><th><input type="checkbox" id="ra"></th><th>Дом</th><th>Контролёр</th><th>Общежитие</th><th>Евроконтейнер</th><th>Закрыт</th><th class="num">Абонентов</th><th>Примечание</th></tr></thead><tbody>
      ${rows.map((h) => `<tr class="click" data-id="${h.id}"><td><input type="checkbox" data-ck="${h.id}"></td><td><b>${esc(h.street)} ${esc(h.number)}${h.letter ? `"${esc(h.letter)}"` : ""}</b></td>
        <td>${esc(h.controller || "—")}</td><td>${yesNo(h.hostel)}</td><td>${yesNo(h.evro)}</td><td>${h.closed ? '<span class="tag bad">закрыт</span>' : ""}</td><td class="num">${num(h.clients)}</td><td class="small">${esc(h.note || "")}</td></tr>`).join("")}
      </tbody></table></div>`;
    $("#ra").onchange = (e) => $$("[data-ck]").forEach((i) => (i.checked = e.target.checked));
    $$("[data-ck]").forEach((i) => (i.onclick = (e) => e.stopPropagation()));
    $$("tr[data-id]", $("#rt")).forEach((tr) => (tr.onclick = () => houseEdit(rows.find((h) => h.id == tr.dataset.id), streets, ctrls, load)));
  };
  $("#rq").oninput = debounce(load);
  $("#rc").onchange = load;
  $("#hAdd").onclick = () => houseEdit(null, streets, ctrls, load);
  $("#hMove").onclick = () => {
    const ids = $$("[data-ck]").filter((i) => i.checked).map((i) => Number(i.dataset.ck));
    if (!ids.length) return toast("Отметьте дома галочками", true);
    const box = modal(`<div class="modal-head"><h2>Передать ${ids.length} ${plural(ids.length, "дом", "дома", "домов")}</h2><button class="x" data-close>×</button></div>
      <div class="form"><label class="full">Новый контролёр<select id="mc">${ctrls.filter((c) => c.active).map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label></div>
      <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="mGo">Передать</button></div>`);
    $("#mGo", box).onclick = async () => {
      await api("/api/houses/assign-controller", { method: "POST", body: { house_ids: ids, controller_id: Number($("#mc", box).value) } }).catch(fail);
      closeModal(); toast("Дома переданы"); load();
    };
  };
  await load();
};

function houseEdit(h, streets, ctrls, after) {
  const v = h || { street_id: "", number: "", letter: "", controller_id: ctrls.find((c) => c.active)?.id, evro: 0, closed: 0, hostel: 0, note: "" };
  const box = modal(`<div class="modal-head"><h2>${h ? "Дом " + esc(h.street) + " " + esc(h.number) + esc(h.letter || "") : "Новый дом"}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label class="full">Улица<select id="hs"><option value="">— выберите —</option>${streets.map((s) => `<option value="${s.id}" ${s.id == v.street_id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></label>
      <label>Номер дома<input id="hn" value="${esc(v.number)}"></label><label>Литера<input id="hl" value="${esc(v.letter)}" placeholder="А, Б…"></label>
      <label class="full">Контролёр<select id="hc"><option value="">— не указан —</option>${ctrls.map((c) => `<option value="${c.id}" ${c.id == v.controller_id ? "selected" : ""}>${esc(c.name)}${c.active ? "" : " (не работает)"}</option>`).join("")}</select></label>
      <label class="check"><input type="checkbox" id="he" ${v.evro ? "checked" : ""}> Евроконтейнер (второй тариф)</label>
      <label class="check"><input type="checkbox" id="hh" ${v.hostel ? "checked" : ""}> Общежитие</label>
      <label class="check full"><input type="checkbox" id="hx" ${v.closed ? "checked" : ""}> Карточка дома закрыта — <b>не начислять</b></label>
      <label class="full">Примечание<input id="hno" value="${esc(v.note || "")}"></label></div>
    <p class="hint">Адреса жильцов поменяются сами, если изменить улицу, номер или литеру.</p>
    <div class="err" id="hErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="hGo">Сохранить</button></div>`);
  $("#hGo", box).onclick = async () => {
    const body = { street_id: Number($("#hs", box).value), number: $("#hn", box).value, letter: $("#hl", box).value,
      controller_id: $("#hc", box).value ? Number($("#hc", box).value) : null, evro: $("#he", box).checked, hostel: $("#hh", box).checked,
      closed: $("#hx", box).checked, note: $("#hno", box).value };
    try {
      await api(h ? `/api/houses/${h.id}` : "/api/houses", { method: h ? "PUT" : "POST", body });
      closeModal(); toast("Сохранено"); after();
    } catch (e) { $("#hErr", box).textContent = e.message; }
  };
}

RefTabs.streets = async (el) => {
  const rows = await api("/api/streets");
  el.innerHTML = `<div class="filters"><label class="search">Поиск<input id="sq"></label>
      <label>Новая улица<input id="sn" placeholder="ул.Новая"></label><button class="btn primary" id="sAdd" style="margin-bottom:1px">${icon("plus")}Добавить</button></div>
    <div class="table-wrap"><table><thead><tr><th>Улица</th><th class="num">Домов</th><th></th></tr></thead><tbody id="sb"></tbody></table></div>`;
  const draw = () => {
    const q = $("#sq").value.toLowerCase();
    $("#sb").innerHTML = rows.filter((s) => s.name.toLowerCase().includes(q)).map((s) => `<tr><td>${esc(s.name)}</td><td class="num">${num(s.houses)}</td>
      <td><button class="link-dark small" data-ren="${s.id}">переименовать</button></td></tr>`).join("");
    $$("[data-ren]").forEach((b) => (b.onclick = async () => {
      const s = rows.find((x) => x.id == b.dataset.ren);
      const name = prompt("Новое название улицы (адреса жильцов изменятся):", s.name);
      if (!name || name === s.name) return;
      const r = await api(`/api/streets/${s.id}`, { method: "PUT", body: { name } }).catch(fail);
      if (r) { toast(`Переименовано. Обновлено адресов: ${r.clients}`); route(); }
    }));
  };
  $("#sq").oninput = draw;
  $("#sAdd").onclick = () => api("/api/streets", { method: "POST", body: { name: $("#sn").value } }).then(() => { toast("Улица добавлена"); route(); }).catch(fail);
  draw();
};

RefTabs.controllers = async (el) => {
  const rows = await api("/api/controllers");
  el.innerHTML = `<div class="filters"><label>ФИО<input id="cn" style="width:280px" placeholder="Фамилия Имя Отчество"></label>
      <button class="btn primary" id="cAdd" style="margin-bottom:1px">${icon("plus")}Добавить контролёра</button></div>
    <div class="table-wrap"><table><thead><tr><th>ФИО</th><th>Коротко</th><th class="num">Домов</th><th>Работает</th><th></th></tr></thead><tbody>
    ${rows.map((c) => `<tr><td>${esc(c.name)}</td><td>${esc(c.short)}</td><td class="num">${num(c.houses)}</td><td>${c.active ? '<span class="tag ok">да</span>' : '<span class="tag grey">нет</span>'}</td>
      <td><button class="link-dark small" data-ed="${c.id}">изменить</button> · <button class="link-dark small" data-act="${c.id}">${c.active ? "отключить" : "включить"}</button></td></tr>`).join("")}</tbody></table></div>
    <p class="hint">Отключённый контролёр не показывается в списках выбора. Его дома передайте другому во вкладке «Дома».</p>`;
  $("#cAdd").onclick = () => api("/api/controllers", { method: "POST", body: { name: $("#cn").value } }).then(() => { toast("Контролёр добавлен"); route(); }).catch(fail);
  $$("[data-ed]").forEach((b) => (b.onclick = async () => {
    const c = rows.find((x) => x.id == b.dataset.ed);
    const name = prompt("ФИО контролёра:", c.name);
    if (name) await api(`/api/controllers/${c.id}`, { method: "PUT", body: { name, short: "", active: !!c.active } }).then(route).catch(fail);
  }));
  $$("[data-act]").forEach((b) => (b.onclick = async () => {
    const c = rows.find((x) => x.id == b.dataset.act);
    await api(`/api/controllers/${c.id}`, { method: "PUT", body: { name: c.name, short: c.short, active: !c.active } }).then(route).catch(fail);
  }));
};

RefTabs.conductings = async (el) => {
  const rows = await api("/api/conductings");
  const kind = { charge: "Начисление", recalc: "Перерасчёт", payment: "Оплата" };
  el.innerHTML = `<p class="hint">Проводка — бухгалтерский счёт, по которому 1С разносит операцию (как в Municipal Service). Дебет/кредит попадают в выгрузку для 1С и в журнал-ордер.</p>
    <div class="table-wrap"><table><thead><tr><th>Вид</th><th>Источник в программе</th><th>Дебет</th><th>Кредит</th><th>Название</th><th class="num">Платежей</th><th></th></tr></thead><tbody>
    ${rows.map((c) => `<tr><td>${kind[c.kind]}</td><td>${c.kind === "payment" ? bankTag(c.bank) : "—"}</td>
      <td><input data-d="${c.id}" value="${esc(c.debet)}" style="width:80px"></td><td><input data-c="${c.id}" value="${esc(c.credit)}" style="width:80px"></td>
      <td><input data-n="${c.id}" value="${esc(c.name)}" style="width:260px"></td><td class="num">${c.payments == null ? "" : num(c.payments)}</td>
      <td><button class="btn small" data-save="${c.id}">Сохранить</button></td></tr>`).join("")}</tbody></table></div>
    <h2 class="mt" style="font-size:15px">Новый источник оплаты</h2>
    <div class="filters" style="margin:0"><label>Источник (как называется в программе)<input id="nb" placeholder="например: Евразийский банк"></label>
      <label>Дебет<input id="nd" style="width:90px" placeholder="441.10"></label><label>Кредит<input id="nc" style="width:90px" value="301.1"></label>
      <button class="btn primary" id="nAdd" style="margin-bottom:1px">Добавить</button></div>`;
  $$("[data-save]").forEach((b) => (b.onclick = () => {
    const id = b.dataset.save;
    api(`/api/conductings/${id}`, { method: "PUT", body: { debet: $(`[data-d="${id}"]`).value, credit: $(`[data-c="${id}"]`).value, name: $(`[data-n="${id}"]`).value } })
      .then(() => toast("Сохранено")).catch(fail);
  }));
  $("#nAdd").onclick = () => api("/api/conductings", { method: "POST", body: { kind: "payment", bank: $("#nb").value, debet: $("#nd").value, credit: $("#nc").value, name: $("#nb").value } })
    .then(() => { toast("Добавлено"); route(); }).catch(fail);
};

/** Отчёты как в Municipal Service: движение средств, журнал-ордер, оплата по домам, численность. */
async function msReports(el) {
  const ctrls = (await api("/api/controllers")).filter((c) => c.active);
  const pm = receiptMonth();
  const from = pm + "-01", to = iso(new Date(Number(pm.slice(0, 4)), Number(pm.slice(5, 7)), 0, 12));
  el.innerHTML = `<h2>Отчёты как в Municipal Service</h2>
    <div class="filters" style="margin:0 0 10px"><label>С<input type="date" id="mFrom" value="${from}"></label><label>По<input type="date" id="mTo" value="${to}"></label>
      <label>Контролёр (для «Оплаты по домам»)<select id="mC"><option value="0">Все</option>${ctrls.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label></div>
    <div style="display:flex;flex-wrap:wrap;gap:8px">
      <button class="btn" data-r="movement">Сводные данные по движению средств</button>
      <button class="btn" data-r="journal">Журнал-ордер (по проводкам)</button>
      <button class="btn" data-r="houses-pay">Оплата по домам</button>
      <button class="btn" data-r="population">Справка о численности абонентов и начислении</button></div>
    <div id="mBody" class="mt"></div>`;
  const per = () => ({ date_from: $("#mFrom").value, date_to: $("#mTo").value });
  const xbtn = (kind, q) => `<button class="btn primary small" id="mX">${icon("down")}Скачать в Excel</button>`;
  const show = async (kind) => {
    const q = kind === "population" ? { month: $("#mFrom").value.slice(0, 7) } : kind === "houses-pay" ? { ...per(), controller_id: $("#mC").value } : per();
    const d = await api(`/api/reports/${kind}?` + qs(q)).catch(fail);
    if (!d) return;
    let html = "";
    if (kind === "movement") {
      html = `<h2>Движение средств ${dmy(d.date_from)} – ${dmy(d.date_to)} ${xbtn()}</h2><div class="table-wrap"><table><tbody>
        <tr><td>Сальдо на начало — дебет (долг абонентов)</td><td class="num">${money(d.debet0)}</td></tr>
        <tr><td>Сальдо на начало — кредит (переплата)</td><td class="num">${money(d.credit0)}</td></tr>
        <tr><td><b>Начислено</b> (301.1 – 701.1)</td><td class="num"><b>${money(d.charged)}</b></td></tr>
        <tr><td><b>Перерасчёт</b> (701.0 – 301.1)</td><td class="num"><b>${money(d.recalc)}</b></td></tr>
        <tr><td><b>Оплачено всего</b></td><td class="num"><b>${money(d.paid)}</b></td></tr>
        ${d.by_source.map((s) => `<tr><td style="padding-left:28px">${bankTag(s.bank)} <span class="small">${esc(s.debet || "")} · ${num(s.n)} шт.</span></td><td class="num">${money(s.s)}</td></tr>`).join("")}
        <tr><td>Сальдо на конец — дебет (долг абонентов)</td><td class="num debt-pos">${money(d.debet1)}</td></tr>
        <tr><td>Сальдо на конец — кредит (переплата)</td><td class="num debt-neg">${money(d.credit1)}</td></tr></tbody></table></div>`;
    } else if (kind === "journal") {
      html = `<h2>Журнал-ордер ${dmy(d.date_from)} – ${dmy(d.date_to)} ${xbtn()}</h2><p class="hint">В Excel — разбивка по дням.</p>
        <div class="table-wrap"><table><thead><tr><th>Дебет</th><th>Кредит</th><th>Операция</th><th class="num">Кол-во</th><th class="num">Сумма</th></tr></thead><tbody>
        ${d.lines.map((x) => `<tr><td>${esc(x.debet || "—")}</td><td>${esc(x.credit)}</td><td>${esc(x.name)}</td><td class="num">${num(x.n)}</td><td class="num">${money(x.sum)}</td></tr>`).join("")}</tbody></table></div>`;
    } else if (kind === "houses-pay") {
      html = `<h2>Оплата по домам ${dmy(d.date_from)} – ${dmy(d.date_to)}: ${money(d.total)} ${xbtn()}</h2>
        <div class="table-wrap" style="max-height:60vh"><table><thead><tr><th>Дом</th><th class="num">Платежей</th>${d.banks.map((b) => `<th class="num">${esc(b)}</th>`).join("")}<th class="num">Всего</th></tr></thead><tbody>
        ${d.houses.map((h) => `<tr class="click" data-h="${h.house_id}"><td>${esc(h.title)}</td><td class="num">${num(h.n)}</td>${d.banks.map((b) => `<td class="num">${h.by[b] ? money(h.by[b]) : ""}</td>`).join("")}<td class="num"><b>${money(h.sum)}</b></td></tr>`).join("")}
        </tbody><tfoot><tr><td>Итого домов: ${num(d.houses.length)}</td><td class="num">${num(d.n)}</td>${d.banks.map(() => "<td></td>").join("")}<td class="num">${money(d.total)}</td></tr></tfoot></table></div>`;
    } else {
      html = `<h2>Справка о численности и начислении — ${esc(d.title)} ${xbtn()}</h2>
        <div class="table-wrap"><table><thead><tr><th>Дома</th><th class="num">Тариф</th><th class="num">Абонентов</th><th class="num">Проживающих (чел.-мес.)</th><th class="num">Начислено</th></tr></thead><tbody>
        ${d.rows.map((r) => `<tr><td>${esc(r.kind)}</td><td class="num">${money(r.tariff)}</td><td class="num">${num(r.clients)}</td><td class="num">${num(r.residents)}</td><td class="num">${money(r.amount)}</td></tr>`).join("") || '<tr><td colspan="5" class="empty">За этот месяц начисления не было</td></tr>'}
        </tbody><tfoot><tr><td colspan="2">Итого</td><td class="num">${num(d.charged_clients)}</td><td></td><td class="num">${money(d.charged)}</td></tr></tfoot></table></div>
        <p class="hint">Всего абонентов в базе: ${num(d.totals.clients)}, домов: ${num(d.totals.houses)}, проживает сейчас: ${num(d.totals.residents)}. Перерасчёт за месяц: ${money(d.recalc)} (${num(d.recalc_clients)} абонентов). Месяц берётся из поля «С».</p>`;
    }
    $("#mBody").innerHTML = html;
    $("#mX").onclick = () => download(`/api/reports/${kind}?` + qs({ ...q, fmt: "xlsx" })).catch(fail);
    $$("tr[data-h]", $("#mBody")).forEach((tr) => (tr.onclick = () => houseDialog(Number(tr.dataset.h), $("#mFrom").value.slice(0, 7))));
  };
  $$("[data-r]", el).forEach((b) => (b.onclick = () => show(b.dataset.r)));
}

/** Сверка с Municipal Service: долги из «Отчёта по абонентам контроллера» против долгов в программе. */
async function msCompare(el) {
  el.innerHTML = `<h2>Сверка с Municipal Service</h2>
    <p class="hint">Пока работают обе программы, проверяйте, что долги совпадают. В Municipal Service: <b>Отчёты → Отчёт по абонентам (контроллера)</b> → выберите дома →
      сохраните в Excel и перетащите файл сюда. Можно по одному дому или сразу по всем.</p>
    <div id="cmpDup"></div>
    <div class="drop" id="cmpDz"><b>Перетащите сюда отчёт Municipal Service (Excel)</b>или нажмите, чтобы выбрать файл</div>
    <div id="cmpBody" class="mt"></div>`;
  const dups = async () => {
    const d = await api("/api/compare/ms-duplicates");
    $("#cmpDup").innerHTML = !d.count ? "" : `<div class="notice warn" style="margin-bottom:10px">Найдено <b>${nOpl(d.count)}</b> на <b>${money(d.sum)}</b>, учтённых дважды:
      они уже были перенесены из Municipal Service и ещё раз пришли реестром банка. Из-за этого у этих абонентов долг в программе меньше настоящего.
      ${ME.role === "admin" ? `<div style="margin-top:8px"><button class="btn primary small" id="cmpDupRm">Убрать двойные платежи</button>
      <span class="small">перед этим программа сама сохранит копию базы</span></div>` : "<div class=\"small\">Убрать их может администратор.</div>"}</div>`;
    $("#cmpDupRm")?.addEventListener("click", async (e) => {
      if (!confirm(`Убрать ${d.count} двойных платежей на ${money(d.sum)}? Платежи из Municipal Service останутся, уберутся только их повторы из реестров банков.`)) return;
      e.target.disabled = true; e.target.textContent = "Убираю…";
      try {
        const r = await api("/api/compare/ms-duplicates/remove", { method: "POST" });
        toast(`Убрано ${nOpl(r.removed)} на ${money(r.sum)}. Копия базы до этого: ${r.backup}`);
        refreshSide?.(); dups();
      } catch (er) { fail(er); e.target.disabled = false; }
    });
  };
  dups().catch(fail);
  dropZone($("#cmpDz"), ".xls,.xlsx", async (file) => {
    const fd = new FormData(); fd.append("file", file);
    $("#cmpBody").innerHTML = '<div class="empty">Сверяю…</div>';
    let d;
    try { d = await api("/api/compare/ms", { method: "POST", body: fd }); } catch (e) { $("#cmpBody").innerHTML = ""; return fail(e); }
    const k = d.diffs.length;
    $("#cmpBody").innerHTML = `<div class="grid g4">
        <div class="card stat"><div class="label">Сверено абонентов</div><div class="value">${num(d.total)}</div><div class="note">отчёт MS от ${dmy(d.report_date)}</div></div>
        <div class="card stat ${d.same === d.total ? "" : "ok"}"><div class="label">Совпало</div><div class="value">${num(d.same)}</div></div>
        <div class="card stat ${k ? "bad" : ""}"><div class="label">Расхождений</div><div class="value">${num(k)}</div><div class="note">${k ? `на ${money(d.diffs.reduce((s, x) => s + Math.abs(x.diff), 0))}` : "всё сходится ✓"}</div></div>
        <div class="card stat"><div class="label">Долг: MS / программа</div><div class="value" style="font-size:18px">${money(d.sum_ms)}<br>${money(d.sum_app)}</div></div></div>
      ${d.missing_count ? `<div class="notice warn mt">${num(d.missing_count)} ЛС из отчёта нет в программе: ${d.missing.slice(0, 15).map((m) => esc(m.account)).join(", ")}${d.missing_count > 15 ? "…" : ""}</div>` : ""}
      ${k ? `<p class="hint mt">Разница = долг в MS − долг в программе. Плюс — в программе долг меньше (оплата/перерасчёт есть только в программе), минус — больше.
          ${d.report_date && d.cut && d.report_date < d.cut ? `Отчёт сформирован ${dmy(d.report_date)} — раньше переноса базы (${dmy(d.cut)}), поэтому часть оплат в него ещё не попала.` : ""}
          Нажмите на строку — откроется карточка абонента.
          <button class="btn small" id="cmpX">${icon("down")}Скачать расхождения в Excel</button></p>
        <div class="table-wrap" style="max-height:60vh"><table><thead><tr><th>ЛС</th><th>ФИО</th><th>Адрес</th><th class="num">Долг в MS</th><th class="num">Долг в программе</th><th class="num">Разница</th><th>Вероятная причина</th></tr></thead><tbody>
        ${d.diffs.map((x) => `<tr class="click" data-acc="${esc(x.account)}"><td><b>${esc(x.account)}</b></td><td>${esc(x.fio)}</td><td>${esc(x.address)}</td>
          <td class="num">${money(x.ms_debt)}</td><td class="num">${money(x.app_debt)}</td><td class="num ${x.diff > 0 ? "debt-neg" : "debt-pos"}"><b>${x.diff > 0 ? "+" : ""}${money(x.diff)}</b></td>
          <td class="small">${esc(x.reason)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="notice mt">Долги всех ${num(d.total)} абонентов из отчёта совпадают с программой ✓</div>`}`;
    $("#cmpX")?.addEventListener("click", () => download(`/api/compare/ms/${d.token}`).catch(fail));
    $$("tr[data-acc]", $("#cmpBody")).forEach((tr) => (tr.onclick = async () => {
      const c = (await api("/api/clients?" + qs({ q: tr.dataset.acc }))).rows?.find((r) => r.account === tr.dataset.acc);
      if (c) clientDialog(c.id); else toast("Абонент не найден", true);
    }));
    dups().catch(fail);
  });
}

// ===== Что сделано: лента работы программы и сотрудников =====
const WEEKDAYS = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];
const MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
const dayTitle = (d) => {
  const x = new Date(d + "T12:00:00");
  const rel = d === today() ? "Сегодня, " : d === iso(new Date(Date.now() - 86400000 + 0)) ? "Вчера, " : "";
  return `${rel}${x.getDate()} ${MONTHS_GEN[x.getMonth()]}, ${WEEKDAYS[x.getDay()]}`;
};
const nOpl = (n) => `${num(n)} ${plural(n, "оплата", "оплаты", "оплат")}`;

Pages.activity = async (params) => {
  const st = { date_from: params.get("from") || iso(new Date(Date.now() - 6 * 86400000)), date_to: params.get("to") || today(), bank: params.get("bank") || "" };
  const p = $("#page");
  p.innerHTML = head("Что сделано", "Что программа получила с почты и внесла, и что сделали сотрудники — по дням") +
    `<div id="actMail"></div>
    <div class="filters">${periodInputs(st.date_from, st.date_to)}<div id="chips" style="margin-bottom:6px"></div></div>
    <div class="chips" id="actBanks" style="margin-bottom:14px"></div><div id="actBody"></div>`;
  $("#chips").append(periodChips((f, t) => { $("#fFrom").value = f; $("#fTo").value = t; load(); }));
  const load = async () => {
    Object.assign(st, { date_from: $("#fFrom").value, date_to: $("#fTo").value });
    const d = await api("/api/activity?" + qs(st));
    const m = d.mail;
    $("#actMail").innerHTML = !m.enabled ? '<div class="notice warn" style="margin-bottom:12px">Автоматическая проверка почты выключена — включите её в «Настройках».</div>'
      : m.state === "error" ? `<div class="notice warn" style="margin-bottom:12px">Почта сейчас не проверяется: ${esc(m.error || "ошибка подключения")}. Последняя удачная проверка: ${esc(m.last_check || "—")}.</div>`
      : `<div class="notice" style="margin-bottom:12px">✓ Программа работает: почта проверяется каждую минуту${m.last_check ? `, последняя проверка — ${esc(m.last_check.slice(11, 16))}` : ""}.</div>`;
    $("#actBanks").innerHTML = ["", ...d.banks].map((b) => `<button class="chip ${b === st.bank ? "on" : ""}" data-b="${esc(b)}">${b ? esc(b) : "Все"}</button>`).join("");
    $$("#actBanks [data-b]").forEach((b) => (b.onclick = () => { st.bank = b.dataset.b; load(); }));
    if (!d.days.length) return void ($("#actBody").innerHTML = `<div class="card empty"><b>За эти дни ничего не было</b>Выберите другой период или банк.</div>`);
    $("#actBody").innerHTML = d.days.map((day) => `<div class="card act-day">
      <div class="act-head"><h2>${dayTitle(day.date)}</h2>
        <div>${day.n ? `Внесено <b>${nOpl(day.n)}</b> на <b>${money(day.sum)}</b>` : '<span class="small">новых оплат не было</span>'}</div></div>
      ${Object.keys(day.by_bank).length ? `<div class="act-banks">${Object.entries(day.by_bank).map(([b, s]) => `<span>${bankTag(b)} ${money(s)}</span>`).join("")}</div>` : ""}
      <div class="act-list">${day.events.filter((e) => !isJunk(e)).map(actRow).join("")}</div>
      ${day.events.some(isJunk) ? `<details class="act-junk"><summary>Ещё ${day.events.filter(isJunk).length} ${plural(day.events.filter(isJunk).length, "письмо", "письма", "писем")} не от банков — пропущены, показать</summary>
        <div class="act-list">${day.events.filter(isJunk).map(actRow).join("")}</div></details>` : ""}</div>`).join("");
    $$("[data-act-imp]").forEach((r) => (r.onclick = () => (location.hash = `#/payments?import_id=${r.dataset.actImp}`)));
    $$("#actBody [data-block]").forEach((b) => (b.onclick = (ev) => { ev.stopPropagation(); blockSender(b.dataset.block, load); }));
  };
  ["fFrom", "fTo"].forEach((id) => ($("#" + id).onchange = load));
  await load();
};

const isJunk = (e) => e.status === "skip" && String(e.reason || "").includes("нет в списке банков");

function actRow(e) {
  const t = `<span class="act-time">${esc(e.ts.slice(11, 16))}</span>`;
  if (e.kind === "action") {
    // «652028819.92 ₸» в журнале → «652 028 820 ₸»
    const det = esc(e.details || "").replace(/(-?\d+(?:\.\d+)?)\s*₸/g, (_, n) => money(n));
    return `<div class="act-row">${t}<span class="act-ico">✎</span><div><b>${esc(e.user)}</b> — ${esc(e.action)}${det ? `<div class="small">${det}</div>` : ""}</div></div>`;
  }
  if (e.kind === "cash") {
    return `<div class="act-row click" data-act-imp="${e.import_id}">${t}<span class="act-ico">💵</span><div>Принято наличными ${bankTag(e.bank)} <b>${money(e.sum)}</b>
      <div class="small">принял(а): ${esc(e.user || "—")}</div></div></div>`;
  }
  const src = e.kind === "mail" ? `Письмо${e.from ? ` от <b>${esc(e.from)}</b>` : ""}` : `Загружен вручную (${esc(e.user || "—")})`;
  let res;
  if (e.status === "error") res = `<span class="tag bad">ошибка</span> ${esc(e.reason)}`;
  else if (e.status === "skip") res = isJunk(e)
    ? `<span class="tag grey">пропущен</span> <span class="small">не от банка</span> <button class="btn small" data-block="${esc(e.from)}">Игнорировать адрес</button>`
    : `<span class="tag grey">пропущен</span> <span class="small">${esc(String(e.reason || "").split(/(?<=\.)\s|\s—\s/)[0])}</span>`;
  else if (!e.added && e.dup) res = `<span class="tag grey">уже был загружен</span> <span class="small">${nOpl(e.dup)} — повторы, не добавлены</span>`;
  else res = `внесено <b>${nOpl(e.added)}</b> на <b>${money(e.sum)}</b> · привязано к абонентам ${num(e.matched)}`
    + (e.unmatched ? ` · <span class="debt-pos">без абонента ${num(e.unmatched)}</span> — <a href="#/unmatched">разобрать</a>` : " ✓");
  const ico = e.status === "error" ? "⚠" : e.status === "skip" ? "⤼" : e.kind === "mail" ? "📧" : "📄";
  const clickable = e.status === "ok" && e.added;
  return `<div class="act-row ${clickable ? "click" : ""}" ${clickable ? `data-act-imp="${e.import_id}" title="Показать эти оплаты"` : ""}>${t}<span class="act-ico">${ico}</span>
    <div>${src} · ${e.bank && e.bank !== "Другое" ? bankTag(e.bank) + " " : ""}<span class="small">${esc(e.filename)}</span><div>${res}</div></div></div>`;
}

// ===== Должники =====
Pages.debtors = async () => {
  const p = $("#page");
  p.innerHTML = head("Должники", "Текущий долг = долг на дату сверки − оплаты после неё", `<button class="btn primary" id="exp">${icon("down")}Скачать список в Excel</button>`) +
    `<div class="filters"><label class="search">Поиск<input id="fQ" placeholder="ЛС, фамилия, телефон или «абая 13»"></label>
      <label>Долг больше, ₸<input id="fMin" type="number" value="0" style="width:140px"></label>
      <label>Не платили<select id="fDays"><option value="0">неважно</option><option value="30">больше 1 месяца</option><option value="60">больше 2 месяцев</option><option value="90">больше 3 месяцев</option><option value="180">больше полугода</option></select></label></div>
    <div id="tbl"></div>`;
  const f = () => ({ q: $("#fQ").value, min_debt: $("#fMin").value || 0, no_pay_days: $("#fDays").value });
  const load = async () => {
    const d = await api("/api/debtors?" + qs(f()));
    $("#tbl").innerHTML = d.rows.length ? `<div class="grid g4" style="margin-bottom:14px"><div class="card stat bad"><div class="label">Должников</div><div class="value">${num(d.count)}</div></div>
      <div class="card stat bad"><div class="label">Общая сумма долга</div><div class="value">${moneyShort(d.sum)}</div></div></div>
      <div class="table-wrap"><table><thead><tr><th>Лицевой счёт</th><th>ФИО</th><th>Адрес</th><th>Телефон</th><th>Последняя оплата</th><th class="num">Долг</th></tr></thead><tbody>
      ${d.rows.map((c) => `<tr class="click" data-id="${c.id}"><td><b>${esc(c.account)}</b></td><td>${esc(c.fio)}</td><td>${esc(c.address)}</td><td class="nowrap">${esc(c.phone)}</td>
        <td>${c.last_pay ? dmy(c.last_pay) : '<span class="tag bad">не платил</span>'}</td><td class="num debt-pos">${money(c.debt)}</td></tr>`).join("")}
      </tbody></table></div>${d.count > d.rows.length ? `<p class="hint">Показаны первые ${num(d.rows.length)}. Полный список — в Excel.</p>` : ""}`
      : `<div class="card empty"><b>Должников по этим условиям нет</b>Если база абонентов ещё не загружена — загрузите её во вкладке «Абоненты».</div>`;
    $$("tr[data-id]").forEach((tr) => (tr.onclick = () => clientDialog(Number(tr.dataset.id), load)));
  };
  $("#fQ").oninput = debounce(load);
  $("#fMin").oninput = debounce(load);
  $("#fDays").onchange = load;
  $("#exp").onclick = () => download("/api/debtors/export?" + qs(f())).catch(fail);
  await load();
};

// ===== Отчёты и 1С =====
Pages.reports = async () => {
  const p = $("#page");
  p.innerHTML = head("Отчёты и выгрузка в 1С") +
    `<div class="card"><h2>Выгрузка платежей в 1С / биллинг</h2>
      <p class="hint">Формирует реестр привязанных к абонентам платежей. Выгруженные платежи помечаются, чтобы в следующий раз не выгрузить их повторно.</p>
      <div class="filters" style="margin:0"><label>С<input type="date" id="eFrom"></label><label>По<input type="date" id="eTo" value="${today()}"></label>
      <label class="check" style="margin-bottom:8px"><input type="checkbox" id="eNew" checked> Только ещё не выгруженные</label>
      <label>Формат<select id="eFmt"><option value="xlsx">Excel (.xlsx)</option><option value="csv">CSV для загрузки в 1С (.csv)</option></select></label>
      <button class="btn primary" id="e1c" style="margin-bottom:1px">${icon("down")}Выгрузить</button></div></div>
    ${ME.billing ? '<div class="card mt" id="ctrlRep"></div><div class="card mt" id="msRep"></div>' : ""}
    <div class="card mt" id="msCmp"></div>
    <div class="card mt"><h2>Отчёт о поступлениях</h2>
      <div class="filters">${periodInputs(monthStart(), today())}<div id="chips" style="margin-bottom:6px"></div></div>
      <div id="rep"></div></div>`;
  $("#chips").append(periodChips((f, t) => { $("#fFrom").value = f; $("#fTo").value = t; load(); }));
  if ($("#ctrlRep")) controllerReport($("#ctrlRep")).catch(fail);
  if ($("#msRep")) msReports($("#msRep")).catch(fail);
  msCompare($("#msCmp")).catch(fail);
  $("#e1c").onclick = () => download("/api/export/1c?" + qs({ date_from: $("#eFrom").value, date_to: $("#eTo").value, only_new: $("#eNew").checked, fmt: $("#eFmt").value })).then(refreshSide).catch(fail);
  const load = async () => {
    const per = { date_from: $("#fFrom").value, date_to: $("#fTo").value };
    if (!per.date_from || !per.date_to) return;
    const d = await api("/api/reports/summary?" + qs(per));
    $("#rep").innerHTML = `<div class="grid g4"><div class="card stat"><div class="label">Поступило всего</div><div class="value">${moneyShort(d.total.s)}</div><div class="note">${num(d.total.n)} платежей</div></div>
      ${d.by_bank.slice(0, 3).map((b) => `<div class="card stat"><div class="label">${bankTag(b.bank)}</div><div class="value">${moneyShort(b.s)}</div><div class="note">${num(b.n)} платежей</div></div>`).join("")}</div>
      <div class="grid g2 mt">
        <div class="card"><h2>Скачать отчёт в Excel</h2><div style="display:flex;flex-direction:column;gap:8px;align-items:flex-start">
          <button class="btn" data-k="by_day">${icon("down")}Поступления по дням (с разбивкой по банкам)</button>
          <button class="btn" data-k="by_bank">${icon("down")}Итоги по банкам</button>
          <button class="btn" data-k="no_payment">${icon("down")}Абоненты, не оплатившие за период (${num(d.no_payment)})</button></div></div>
        <div class="card"><h2>Обратите внимание</h2>${d.unmatched.n ? `<div class="notice warn">В этом периоде <b>${num(d.unmatched.n)}</b> нераспознанных платежей на ${money(d.unmatched.s)}. <a href="#/unmatched">Разобрать →</a></div>` : '<div class="notice">Все платежи за период привязаны к абонентам ✓</div>'}</div>
      </div>
      ${d.by_day.length ? `<div class="table-wrap mt"><table><thead><tr><th>Дата</th><th class="num">Платежей</th>${d.banks.map((b) => `<th class="num">${esc(b)}</th>`).join("")}<th class="num">Всего</th></tr></thead><tbody>
        ${d.by_day.map((r) => `<tr><td>${dmy(r.d)}</td><td class="num">${num(r.n)}</td>${d.banks.map((b) => `<td class="num">${r.by[b] ? money(r.by[b]) : ""}</td>`).join("")}<td class="num"><b>${money(r.s)}</b></td></tr>`).join("")}
        </tbody><tfoot><tr><td>Итого</td><td class="num">${num(d.total.n)}</td>${d.banks.map((b) => `<td class="num">${money((d.by_bank.find((x) => (x.bank || "Без источника") === b) || {}).s || 0)}</td>`).join("")}<td class="num">${money(d.total.s)}</td></tr></tfoot></table></div>` : ""}`;
    $$("[data-k]").forEach((b) => (b.onclick = () => download("/api/reports/export?" + qs({ kind: b.dataset.k, ...per })).catch(fail)));
  };
  ["fFrom", "fTo"].forEach((id) => ($("#" + id).onchange = load));
  await load();
};

// ===== Сверка с банком =====
const RC_STATE = { ok: ["ok", "сходится"], less: ["bad", "не хватает"], more: ["warn", "пришло больше"],
  no_transfer: ["grey", "поступления нет"], no_registry: ["warn", "нет реестра"] };

Pages.reconcile = async () => {
  const p = $("#page");
  p.innerHTML = head("Сверка с банком", "Сколько банк должен был перечислить по реестрам — и сколько реально пришло на расчётный счёт",
    `<button class="btn" id="rcSet">${icon("set")}Комиссии и сроки банков</button><button class="btn primary" id="rcImp">${icon("up")}Загрузить выписку по счёту</button>`) +
    `<div class="notice" style="margin-bottom:14px">Поступления на счёт можно <b>загрузить из выписки по расчётному счёту</b> (Excel или PDF из интернет-банка) или <b>внести вручную</b>.
      Программа сама сложит платежи по реестрам, учтёт комиссию банка и покажет расхождения.</div>
    <div class="filters">${periodInputs(monthStart(), today())}
      <label>Показать банк<select id="rcBank"><option value="">Все банки</option><option>Kaspi</option><option>Halyk</option><option>BCC</option></select></label>
      <div id="chips" style="margin-bottom:6px"></div></div>
    <div class="card" style="margin-bottom:14px"><h2 style="font-size:15px">➕ Внести поступление на счёт вручную</h2>
      <p class="hint" style="margin:-6px 0 10px">Если выписки по счёту нет в файле — впишите сумму, которая пришла от банка на расчётный счёт.</p>
      <div class="filters" style="margin:0">
      <label>Дата поступления<input type="date" id="tDate" value="${today()}"></label>
      <label>От какого банка<select id="tBank"><option>Kaspi</option><option>Halyk</option><option>BCC</option></select></label>
      <label>Сумма, ₸<input type="number" step="0.01" id="tSum" style="width:160px"></label>
      <label class="search">Примечание<input id="tNote" placeholder="необязательно"></label>
      <button class="btn primary" id="tAdd" style="margin-bottom:1px">${icon("plus")}Внести поступление</button></div></div>
    <div id="rc"></div>`;
  $("#chips").append(periodChips((f, t) => { $("#fFrom").value = f; $("#fTo").value = t; load(); }));
  const load = async () => {
    const per = { date_from: $("#fFrom").value, date_to: $("#fTo").value };
    const d = await api("/api/reconcile?" + qs(per));
    const onlyBank = $("#rcBank").value;
    if (onlyBank) {
      d.rows = d.rows.filter((r) => r.bank === onlyBank);
      d.totals = Object.fromEntries(Object.entries(d.totals).filter(([b]) => b === onlyBank));
    }
    const tot = Object.entries(d.totals);
    $("#rc").innerHTML = (tot.length ? `<div class="grid g4" style="margin-bottom:14px">${tot.map(([b, t]) => `
      <div class="card stat ${Math.abs(t.diff) > 1 ? "bad" : ""}"><div class="label">${bankTag(b)} за период</div>
        <div class="value" style="font-size:20px">${Math.abs(t.diff) <= 1 ? "✓ сходится" : (t.diff < 0 ? "не хватает " : "лишние ") + moneyShort(Math.abs(t.diff))}</div>
        <div class="note">по реестрам ${moneyShort(t.expected)} · пришло ${moneyShort(t.received)}</div></div>`).join("")}</div>` : "") +
      (d.rows.length ? `<div class="table-wrap"><table><thead><tr><th>Дата поступления</th><th>Банк</th><th class="num">По реестрам</th><th class="num">Ожидалось (− комиссия)</th><th class="num">Пришло на счёт</th><th class="num">Разница</th><th>Итог</th></tr></thead><tbody>
      ${d.rows.map((r, i) => `<tr class="click" data-r="${i}"><td class="nowrap">${dmy(r.date)}${r.days.length && (r.days.length > 1 || r.days[0] !== r.date) ? `<div class="small">платежи за ${r.days.map(dmy).join(", ")}</div>` : ""}</td>
        <td>${bankTag(r.bank)}</td><td class="num">${money(r.registry)}<div class="small">${r.n} шт.</div></td><td class="num">${money(r.expected)}</td>
        <td class="num">${r.transfers.length ? money(r.received) : "—"}</td>
        <td class="num ${r.state === "less" ? "debt-pos" : ""}">${r.state === "ok" ? "0" : r.transfers.length && r.n ? (r.diff > 0 ? "+" : "") + money(r.diff) : ""}</td>
        <td><span class="tag ${RC_STATE[r.state][0]}">${RC_STATE[r.state][1]}</span></td></tr>`).join("")}</tbody></table></div>`
      : `<div class="card empty"><b>За период нет ни платежей, ни поступлений</b>Выберите другой период.</div>`);
    $$("tr[data-r]").forEach((tr) => (tr.onclick = () => rcDialog(d.rows[tr.dataset.r], load)));
  };
  ["fFrom", "fTo", "rcBank"].forEach((id) => ($("#" + id).onchange = load));
  // при выборе банка в фильтре форма ручного ввода сразу подставляет его же
  $("#rcBank").addEventListener("change", () => { if ($("#rcBank").value) $("#tBank").value = $("#rcBank").value; });
  $("#tAdd").onclick = async () => {
    try {
      await api("/api/transfers", { method: "POST", body: { pay_date: $("#tDate").value, bank: $("#tBank").value, amount: Number($("#tSum").value), note: $("#tNote").value } });
      $("#tSum").value = ""; $("#tNote").value = ""; toast("Поступление внесено"); load();
    } catch (e) { fail(e); }
  };
  $("#rcImp").onclick = () => pickFile(".xlsx,.xls,.csv,.pdf", async (file) => {
    const fd = new FormData(); fd.append("file", file);
    try {
      const r = await api("/api/transfers/import", { method: "POST", body: fd });
      toast(`Поступлений от банков: ${r.added}${r.dup ? `, уже были: ${r.dup}` : ""}${r.skipped ? `, других операций пропущено: ${r.skipped}` : ""}`);
      load();
    } catch (e) { fail(e); }
  });
  $("#rcSet").onclick = () => rcSettings(load);
  await load();
};

function rcDialog(r, after) {
  const box = modal(`<div class="modal-head"><h2>${bankTag(r.bank)} · поступление ${dmy(r.date)}</h2><button class="x" data-close>×</button></div>
    <div class="kv"><span>Платежей по реестрам</span><span>${r.n} шт. на ${money(r.registry)}${r.days.length ? ` (платежи за ${r.days.map(dmy).join(", ")})` : ""}</span>
      <span>Ожидалось с учётом комиссии</span><span>${money(r.expected)}</span><span>Пришло на счёт</span><span>${money(r.received)}</span>
      <span>Итог</span><span><span class="tag ${RC_STATE[r.state][0]}">${RC_STATE[r.state][1]}</span> ${r.state === "less" || r.state === "more" ? money(Math.abs(r.diff)) : ""}</span></div>
    <h2 class="mt">Поступления на счёт</h2>
    ${r.transfers.length ? `<div class="table-wrap"><table><thead><tr><th class="num">Сумма</th><th>Откуда</th><th>Примечание</th><th></th></tr></thead><tbody>
      ${r.transfers.map((t) => `<tr><td class="num"><b>${money(t.amount)}</b></td><td>${t.source === "import" ? "из выписки" : "вручную, " + esc(t.user_name)}</td><td class="small">${esc(t.note)}</td>
        <td><button class="btn small danger" data-del="${t.id}">Удалить</button></td></tr>`).join("")}</tbody></table></div>` : '<div class="empty">Поступлений не внесено</div>'}
    ${r.state === "less" ? `<p class="hint">Если не хватает — проверьте, не пришло ли поступление другим днём, верна ли комиссия банка, и нет ли в реестре платежей, которые надо исключить (возвраты).</p>` : ""}
    <div class="modal-foot">${r.days.length ? '<button class="btn" id="toPays">Платежи из этих реестров</button>' : ""}<button class="btn primary" data-close>Закрыть</button></div>`, true);
  $("#toPays", box)?.addEventListener("click", () => {
    const days = [...r.days].sort();
    closeModal();
    location.hash = "#/payments?" + qs({ date_from: days[0], date_to: days[days.length - 1], bank: r.bank });
  });
  $$("[data-del]", box).forEach((b) => (b.onclick = async () => {
    if (!confirm("Удалить это поступление?")) return;
    await api(`/api/transfers/${b.dataset.del}`, { method: "DELETE" }).catch(fail);
    closeModal(); after();
  }));
}

async function rcSettings(after) {
  const cfg = (await api("/api/reconcile?" + qs({ date_from: today(), date_to: today() }))).cfg;
  const box = modal(`<div class="modal-head"><h2>Комиссии и сроки банков</h2><button class="x" data-close>×</button></div>
    <p class="hint">Комиссия — какой процент банк удерживает с платежей. Срок — через сколько рабочих дней банк перечисляет деньги за платежи дня.
      Точные значения есть в договоре с банком. Изменять может администратор.</p>
    <div class="table-wrap"><table><thead><tr><th>Банк</th><th>Комиссия, %</th><th>Перечисляет</th></tr></thead><tbody>
    ${Object.entries(cfg).map(([b, c]) => `<tr><td>${bankTag(b)}</td><td><input type="number" step="0.01" min="0" data-com="${b}" value="${c.commission}" style="width:110px"></td>
      <td><select data-sh="${b}">${[0, 1, 2, 3].map((n) => `<option value="${n}" ${c.shift == n ? "selected" : ""}>${n === 0 ? "в тот же день" : `через ${n} раб. ${plural(n, "день", "дня", "дней")}`}</option>`).join("")}</select></td></tr>`).join("")}
    </tbody></table></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="rsSave">Сохранить</button></div>`);
  $("#rsSave", box).onclick = async () => {
    const body = {};
    Object.keys(cfg).forEach((b) => (body[b] = { commission: $(`[data-com="${b}"]`, box).value, shift: $(`[data-sh="${b}"]`, box).value }));
    try { await api("/api/reconcile/settings", { method: "POST", body }); closeModal(); toast("Сохранено"); after(); } catch (e) { fail(e); }
  };
}

// ===== Журнал загрузок =====
Pages.imports = async () => {
  const rows = await api("/api/imports?limit=300");
  $("#page").innerHTML = head("Журнал загрузок", "Все выписки, полученные с почты и загруженные вручную. Нажмите на строку, чтобы увидеть платежи.") + importsTable(rows);
};

// ===== Настройки =====
Pages.settings = async () => {
  if (ME.role !== "admin") return void ($("#page").innerHTML = head("Настройки") + '<div class="card empty">Доступно только администратору</div>');
  const s = await api("/api/settings");
  const users = await api("/api/users");
  const p = $("#page");
  p.innerHTML = head("Настройки") + `
    <div class="card"><h2>📧 Автоматическая загрузка выписок с почты</h2>
      <div class="notice" style="margin-bottom:14px">Для mail.ru нужен <b>пароль для внешнего приложения</b> (не обычный пароль от почты):
        mail.ru → Настройки → Безопасность → «Пароли для внешних приложений» → Добавить → доступ «IMAP». Скопируйте пароль сюда.</div>
      <div class="form">
        <label class="check full"><input type="checkbox" id="sOn" ${s.mail_enabled === "1" ? "checked" : ""}> <b>Включить автоматическую проверку почты</b></label>
        <label>Адрес почты<input id="sLogin" value="${esc(s.mail_login)}" placeholder="chistyy@mail.ru"></label>
        <label>Пароль для внешнего приложения<input id="sPass" type="password" placeholder="${s.mail_password_set ? "•••••••• (сохранён)" : ""}"></label>
        <label>Сервер IMAP<input id="sHost" value="${esc(s.mail_host)}"></label><label>Порт<input id="sPort" value="${esc(s.mail_port)}"></label>
        <label>Проверять каждые, сек.<input id="sInt" type="number" min="20" value="${esc(s.mail_interval)}"></label><label>Папка<input id="sFolder" value="${esc(s.mail_folder)}"></label>
        <label class="check full"><input type="checkbox" id="sKnown" ${s.mail_only_known_senders === "1" ? "checked" : ""}> Брать файлы только из писем банков (по списку ниже). Если выключить — Excel-вложения из любых писем.</label>
        <label class="full">Адреса банков (по одному в строке: <i>домен или адрес = название банка</i>)<textarea id="sBanks" rows="4">${esc(s.bank_senders)}</textarea></label>
        <label class="full">Игнорировать письма с адресов (по одному в строке: адрес или домен) — такие письма не появляются в программе<textarea id="sBlocked" rows="2" placeholder="например: info@goszakup.kz">${esc(s.mail_blocked || "")}</textarea></label>
        <label class="full">Пароли архивов (если банк присылает zip/7z под паролем — по одному в строке)<textarea id="sArch" rows="2" placeholder="Архивы без пароля распаковываются сами">${esc(s.archive_passwords)}</textarea></label>
      </div>
      <div class="err" id="sErr"></div>
      <div class="modal-foot" style="justify-content:flex-start"><button class="btn primary" id="sSave">Сохранить</button><button class="btn" id="sTest">Проверить подключение</button>
        <button class="btn" id="sRecent" title="Кто и что прислал на почту — чтобы вписать адреса банков">Показать последние письма</button></div></div>

    <div class="card mt"><h2>Общие и реквизиты компании</h2>
      <p class="hint">Реквизиты, руководитель и тексты печатаются в квитанциях и выписках.</p><div class="form">
      <label>Название организации<input id="sCompany" value="${esc(s.company_name)}"></label>
      <label>БИН<input id="sBin" value="${esc(s.company_bin)}" placeholder="12 цифр"></label>
      <label class="full">Адрес<input id="sAddr" value="${esc(s.company_address)}" placeholder="г. Петропавловск, ул. …"></label>
      <label>Телефон<input id="sPhone" value="${esc(s.company_phone)}"></label>
      <label>ИИК (IBAN)<input id="sIban" value="${esc(s.company_iban)}" placeholder="KZ…"></label>
      <label>Банк компании<input id="sBank" value="${esc(s.company_bank)}" placeholder="АО «…», БИК …"></label>
      <label>Услуга (в квитанции)<input id="sServ" value="${esc(s.company_service)}" placeholder="Вывоз ТБО"></label>
      <label>Должность руководителя<input id="sDirT" value="${esc(s.company_director_title)}" placeholder="Директор"></label>
      <label>Руководитель (ФИО)<input id="sDir" value="${esc(s.company_director)}"></label>
      <label>Главный бухгалтер (ФИО)<input id="sAcc" value="${esc(s.company_accountant)}"></label>
      <label class="full">Срок оплаты (в квитанции)<input id="sDl" value="${esc(s.receipt_deadline)}" placeholder="Оплатить до 25 числа текущего месяца"></label>
      <label class="full">Текст внизу квитанции, строка 1<input id="sN1" value="${esc(s.receipt_note1)}"></label>
      <label class="full">Текст внизу квитанции, строка 2<input id="sN2" value="${esc(s.receipt_note2)}"></label>
      <label class="check full"><input type="checkbox" id="sRound" ${s.round_tenge === "1" ? "checked" : ""}> Показывать суммы целыми тенге, без тиын (в программе и в квитанциях)</label>
      <label>Считать должником, если долг больше, ₸<input id="sThr" type="number" value="${esc(s.debt_threshold)}"></label></div>
      <div class="modal-foot" style="justify-content:flex-start"><button class="btn primary" id="sSave2">Сохранить</button></div></div>

    ${UI.backup ? '<div class="card mt"><h2>💾 Резервные копии базы</h2><div id="bk">Загружаю…</div></div>' : ""}

    <div class="card mt"><h2>🛟 Поддержка: уведомления разработчику в Telegram</h2>
      <p class="hint">Программа сама сообщает разработчику о неполадках: почта не проверяется, выписки не приходят 2 рабочих дня,
        файл банка не читается, нет резервной копии, мало места на диске. 1-го числа приходит отчёт о работе за месяц.
        Отправляются только технические сведения — ФИО, адреса и лицевые счета жителей не передаются.</p>
      <div class="form">
        <label class="check full"><input type="checkbox" id="tOn" ${s.tg_enabled === "1" ? "checked" : ""}> <b>Отправлять уведомления</b></label>
        <label>Токен бота (от @BotFather)<input id="tTok" type="password" placeholder="${s.tg_token_set ? "•••••••• (сохранён)" : "123456789:AA..."}"></label>
        <label>Telegram разработчика<input id="tUser" value="@${esc(s.tg_username)}"></label>
        <label>Chat ID <input id="tChat" value="${esc(s.tg_chat_id)}" placeholder="заполнится по кнопке «Найти»"></label>
      </div>
      <div class="err" id="tErr"></div>
      <div class="modal-foot" style="justify-content:flex-start;flex-wrap:wrap">
        <button class="btn" id="tFind">1. Найти chat ID</button><button class="btn primary" id="tSave">2. Сохранить</button>
        <button class="btn" id="tTest">3. Отправить проверочное сообщение</button></div></div>

    <div class="card mt"><h2>⬆️ Обновления программы</h2>
      <div class="kv" style="margin-bottom:12px"><span>Установлена версия</span><span><b>${esc(s.version)}</b></span>
        <span>Последняя проверка</span><span>${s.update.last_check ? dmy(s.update.last_check) + " " + esc(s.update.last_check.slice(11, 16)) : "ещё не было"}</span>
        <span>Новая версия</span><span>${s.update.available ? `<b style="color:var(--accent)">${esc(s.update.available.version)}</b> — ${esc(s.update.available.notes || "")}` : "нет"}</span></div>
      ${s.update.error ? `<div class="notice warn" style="margin-bottom:12px">${esc(s.update.error)}</div>` : ""}
      <div class="form">
        <label class="full">Адрес обновлений (version.json, даёт разработчик)<input id="uUrl" value="${esc(s.update_url)}" placeholder="https://..."></label>
        <label class="check full"><input type="checkbox" id="uAuto" ${s.update_auto === "1" ? "checked" : ""}> Устанавливать обновления автоматически ночью (с 2:00 до 5:00), когда никто не работает</label></div>
      <div class="modal-foot" style="justify-content:flex-start;flex-wrap:wrap"><button class="btn primary" id="uSave">Сохранить</button>
        <button class="btn" id="uCheck">Проверить сейчас</button>
        ${s.update.available ? `<button class="btn primary" id="uInstall">Установить ${esc(s.update.available.version)} сейчас</button>` : ""}</div>
      <p class="hint">Перед обновлением автоматически сохраняется копия базы. Если что-то пойдёт не так, вернётся прежняя версия. Данные не затрагиваются.</p></div>

    <div class="card mt"><h2>📊 Отчёты о работе программы</h2>
      <p class="hint">Создаются автоматически 1-го числа за прошлый месяц: сколько платежей загружено, работал ли сервер, были ли проблемы, делались ли копии.</p>
      <div class="filters" style="margin:0"><label>Месяц<input type="month" id="rMonth" value="${today().slice(0, 7)}"></label>
        <button class="btn" id="rMake" style="margin-bottom:1px">Сформировать</button></div>
      ${s.reports.length ? `<div class="mt" style="display:flex;flex-direction:column;gap:6px;align-items:flex-start">${s.reports.map((n) => `<button class="link-dark" data-rep="${esc(n)}">📄 ${esc(n)}</button>`).join("")}</div>` : ""}</div>

    <div class="card mt"><div class="head" style="margin-bottom:10px"><h2 style="margin:0">Пользователи</h2><div class="actions"><button class="btn primary small" id="uAdd">${icon("plus")}Добавить сотрудника</button></div></div>
      <div class="table-wrap"><table><thead><tr><th>Логин</th><th>Имя</th><th>Роль</th><th>Статус</th><th></th></tr></thead><tbody>
      ${users.map((u) => `<tr><td><b>${esc(u.login)}</b></td><td>${esc(u.name)}</td><td>${u.role === "admin" ? "Администратор" : "Оператор"}</td><td>${u.active ? '<span class="tag ok">Активен</span>' : '<span class="tag grey">Отключён</span>'}</td><td><button class="btn small" data-u="${u.id}">Изменить</button></td></tr>`).join("")}
      </tbody></table></div><p class="hint">Оператор может всё, кроме настроек и управления пользователями.</p></div>

    <div class="card mt"><h2>Журнал действий</h2><div id="audit"><button class="btn small" id="aShow">Показать</button></div></div>

    <div class="card mt danger-zone"><h2>🗑 Очистка базы</h2>
      <p class="hint">Например, чтобы убрать тестовые данные перед началом настоящей работы. Перед удалением программа сама сохраняет
        полную копию базы в папку <b>backups</b>, так что ошибку можно исправить. Пользователи и настройки не удаляются.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn danger" data-wipe="payments">Удалить все платежи и загрузки</button>
        <button class="btn danger" data-wipe="all">Удалить всё: абонентов, платежи и загрузки</button></div></div>`;
  $$("[data-wipe]").forEach((b) => (b.onclick = () => wipeDialog(b.dataset.wipe)));
  if (UI.backup) renderBackup();
  // --- Telegram ---
  const tgBody = () => ({ tg_enabled: $("#tOn").checked ? "1" : "0", tg_token: $("#tTok").value.trim(),
    tg_username: $("#tUser").value.trim().replace(/^@/, ""), tg_chat_id: $("#tChat").value.trim() });
  $("#tFind").onclick = async () => {
    $("#tErr").textContent = "";
    try { const r = await api("/api/telegram/find-chat", { method: "POST", body: tgBody() }); $("#tChat").value = r.chat_id; toast("Chat ID найден: " + r.chat_id); }
    catch (e) { $("#tErr").textContent = e.message; }
  };
  $("#tSave").onclick = () => api("/api/settings", { method: "POST", body: tgBody() }).then(() => { toast("Сохранено"); $("#tTok").value = ""; }).catch(fail);
  $("#tTest").onclick = async () => {
    $("#tErr").textContent = "";
    try { await api("/api/settings", { method: "POST", body: tgBody() }); await api("/api/telegram/test", { method: "POST" }); toast("Сообщение отправлено — проверьте Telegram"); }
    catch (e) { $("#tErr").textContent = e.message; }
  };
  // --- обновления ---
  $("#uSave").onclick = () => api("/api/settings", { method: "POST", body: { update_url: $("#uUrl").value.trim(), update_auto: $("#uAuto").checked ? "1" : "0" } })
    .then(() => toast("Сохранено")).catch(fail);
  $("#uCheck").onclick = async () => {
    try {
      await api("/api/settings", { method: "POST", body: { update_url: $("#uUrl").value.trim(), update_auto: $("#uAuto").checked ? "1" : "0" } });
      const r = await api("/api/update/check", { method: "POST" });
      toast(r.available ? `Есть новая версия ${r.available.version}` : `У вас последняя версия (${r.version})`);
      route();
    } catch (e) { fail(e); }
  };
  $("#uInstall")?.addEventListener("click", () => installUpdate(s.update.available));
  // --- отчёты ---
  $("#rMake").onclick = async () => {
    try { const r = await api("/api/reports/monthly", { method: "POST", body: { month: $("#rMonth").value } }); await download("/api/reports/monthly/" + encodeURIComponent(r.name)); route(); }
    catch (e) { fail(e); }
  };
  $$("[data-rep]").forEach((b) => (b.onclick = () => download("/api/reports/monthly/" + encodeURIComponent(b.dataset.rep)).catch(fail)));
  const mailBody = () => ({ mail_enabled: $("#sOn").checked ? "1" : "0", mail_login: $("#sLogin").value.trim(), mail_password: $("#sPass").value,
    mail_host: $("#sHost").value.trim(), mail_port: $("#sPort").value.trim(), mail_interval: $("#sInt").value, mail_folder: $("#sFolder").value.trim(),
    mail_only_known_senders: $("#sKnown").checked ? "1" : "0", bank_senders: $("#sBanks").value, archive_passwords: $("#sArch").value, mail_blocked: $("#sBlocked").value });
  $("#sSave").onclick = async () => { try { await api("/api/settings", { method: "POST", body: mailBody() }); toast("Настройки почты сохранены"); $("#sPass").value = ""; refreshSide(); } catch (e) { fail(e); } };
  $("#sRecent").onclick = recentMailDialog;
  $("#sTest").onclick = async () => {
    $("#sErr").textContent = ""; $("#sTest").disabled = true;
    try { const r = await api("/api/settings/test-mail", { method: "POST", body: mailBody() }); toast(r.message); }
    catch (e) { $("#sErr").textContent = e.message; } finally { $("#sTest").disabled = false; }
  };
  $("#sSave2").onclick = () => api("/api/settings", { method: "POST", body: { company_name: $("#sCompany").value, debt_threshold: $("#sThr").value || "0",
    company_bin: $("#sBin").value.trim(), company_address: $("#sAddr").value.trim(), company_phone: $("#sPhone").value.trim(),
    company_iban: $("#sIban").value.trim(), company_bank: $("#sBank").value.trim(), company_service: $("#sServ").value.trim(),
    company_director_title: $("#sDirT").value.trim(), company_director: $("#sDir").value.trim(), company_accountant: $("#sAcc").value.trim(),
    receipt_deadline: $("#sDl").value.trim(), receipt_note1: $("#sN1").value.trim(), receipt_note2: $("#sN2").value.trim(),
    round_tenge: $("#sRound").checked ? "1" : "0" } }).then(() => { ME.round = $("#sRound").checked; toast("Сохранено"); }).catch(fail);
  $("#uAdd").onclick = () => userEdit(null);
  $$("[data-u]").forEach((b) => (b.onclick = () => userEdit(users.find((u) => u.id == b.dataset.u))));
  $("#aShow").onclick = async () => {
    const a = await api("/api/audit");
    $("#audit").innerHTML = `<div class="table-wrap" style="max-height:400px"><table><thead><tr><th>Когда</th><th>Кто</th><th>Действие</th><th>Подробности</th></tr></thead><tbody>
      ${a.map((r) => `<tr><td class="nowrap">${dmy(r.ts)} ${esc(r.ts.slice(11, 16))}</td><td>${esc(r.user_name)}</td><td>${esc(r.action)}</td><td class="small">${esc(r.details)}</td></tr>`).join("")}</tbody></table></div>`;
  };
};

async function renderBackup() {
  const b = await api("/api/backup/status").catch(() => null);
  if (!b) return;
  const el = $("#bk");
  const okDrives = b.drives.filter((d) => !d.same_as_data);
  const ago = b.extra_last ? Math.round((Date.now() - new Date(b.extra_last.replace(" ", "T"))) / 3600000) : null;
  el.innerHTML = `
    <div class="kv" style="margin-bottom:12px"><span>Копии на этом компьютере</span><span>${b.local_count} шт., последняя ${b.local_last ? dmy(b.local_last) : "—"} · каждый день, 30 дней</span>
      <span>Вторая копия</span><span>${!b.extra_dir ? '<span class="tag bad">не настроена</span> — если сломается диск, пропадут и база, и копии'
        : b.extra_error && (ago === null || ago > 24) ? `<span class="tag bad">ошибка</span> ${esc(b.extra_error)}`
        : `<span class="tag ok">работает</span> ${esc(b.extra_dir)} · последняя ${b.extra_last ? dmy(b.extra_last) + " " + esc(b.extra_last.slice(11, 16)) : "—"}`}</span></div>
    <p class="hint">Вторая копия делается автоматически каждый день на флешку, внешний диск или в сетевую папку (например, на компьютере бухгалтера: <code>\\\\BUH-PC\\Копии</code>).
      Если флешку вынули — копия сделается, когда её вставят, а через 3 дня без копии придёт уведомление разработчику.</p>
    ${okDrives.length ? `<div class="hint" style="margin-bottom:6px">Найденные диски — нажмите, чтобы выбрать:</div><div class="chips" style="margin-bottom:10px">
      ${okDrives.map((d) => `<button class="chip" data-drv="${esc(d.path)}">${d.kind.startsWith("Флешка") ? "🔌" : d.kind.startsWith("Сетевой") ? "🌐" : "💽"} ${esc(d.path)} ${esc(d.label || d.kind)} · свободно ${d.free_gb} ГБ</button>`).join("")}</div>`
      : '<div class="hint" style="margin-bottom:10px">Флешек и других дисков не найдено. Вставьте флешку и обновите страницу, или укажите сетевую папку.</div>'}
    <div class="filters" style="margin:0"><label class="search">Папка для второй копии<input id="bkDir" value="${esc(b.extra_dir)}" placeholder="E:\\  или  \\\\BUH-PC\\Копии"></label>
      <button class="btn primary" id="bkSave" style="margin-bottom:1px">Сохранить и сделать копию сейчас</button>
      ${b.extra_dir ? '<button class="btn" id="bkOff" style="margin-bottom:1px">Отключить</button>' : ""}</div>
    <div class="err" id="bkErr"></div>
    <div class="head mt" style="margin-bottom:8px"><h2 style="margin:0;font-size:15px">Скачать копию</h2>
      <div class="actions"><button class="btn small" id="bkNow">${icon("refresh")}Сделать копию сейчас</button></div></div>
    <p class="hint" style="margin-top:0">Копию можно скачать и сохранить куда угодно — например, перед важными изменениями или чтобы передать разработчику.
      «Восстановить» возвращает всю базу к состоянию на дату копии — используйте, только если данные испорчены. Текущая база перед этим сохраняется.</p>
    <div id="bkFiles"></div>`;
  const files = await api("/api/backup/files").catch(() => []);
  $("#bkFiles", el).innerHTML = files.length ? `<div class="table-wrap" style="max-height:300px"><table><thead><tr><th>Дата</th><th>Вид</th><th class="num">Размер</th><th></th></tr></thead><tbody>
    ${files.map((f) => `<tr><td class="nowrap">${dmy(f.time)} <span class="small">${esc(f.time.slice(11, 16))}</span></td><td>${esc(f.kind)}</td>
      <td class="num">${f.size_mb} МБ</td><td class="nowrap"><button class="btn small" data-bf="${esc(f.name)}">${icon("down")}Скачать</button>
        <button class="btn small danger" data-br="${esc(f.name)}" data-bt="${esc(f.time)}">Восстановить</button></td></tr>`).join("")}</tbody></table></div>`
    : '<div class="empty">Копий пока нет — нажмите «Сделать копию сейчас».</div>';
  $$("[data-bf]", el).forEach((b) => (b.onclick = () => download("/api/backup/download/" + encodeURIComponent(b.dataset.bf)).catch(fail)));
  $$("[data-br]", el).forEach((b) => (b.onclick = () => restoreDialog(b.dataset.br, b.dataset.bt)));
  $("#bkNow", el).onclick = async () => {
    const b = $("#bkNow", el);
    b.disabled = true; b.textContent = "Сохраняю копию… (до 1 минуты)";
    try { await api("/api/backup/now", { method: "POST" }); toast("Копия базы сделана"); renderBackup(); }
    catch (e) { fail(e); b.disabled = false; b.textContent = "Сделать копию сейчас"; }
  };
  $$("[data-drv]", el).forEach((c) => (c.onclick = () => { $("#bkDir").value = c.dataset.drv; }));
  $("#bkSave").onclick = async () => {
    $("#bkErr").textContent = ""; $("#bkSave").disabled = true;
    try { const r = await api("/api/backup/external", { method: "POST", body: { dir: $("#bkDir").value } }); toast("Копия сохранена: " + r.path); renderBackup(); }
    catch (e) { $("#bkErr").textContent = e.message; $("#bkSave").disabled = false; }
  };
  $("#bkOff")?.addEventListener("click", async () => { await api("/api/backup/external", { method: "POST", body: { dir: "" } }).catch(fail); renderBackup(); });
}

function restoreDialog(name, time) {
  const box = modal(`<div class="modal-head"><h2>Вернуть базу к копии от ${dmy(time)} ${esc(time.slice(11, 16))}?</h2><button class="x" data-close>×</button></div>
    <div class="notice warn">Все изменения после этой даты исчезнут: загруженные выписки, привязки, новые абоненты.
      Используйте это, только если данные испорчены (например, по ошибке удалили базу).<br><br>
      Текущая база перед восстановлением <b>сохранится отдельной копией</b> — восстановление можно отменить.
      После восстановления всем сотрудникам нужно будет войти заново.</div>
    <label class="mt">Чтобы подтвердить, введите слово <b>ВОССТАНОВИТЬ</b><input id="rsC" autocomplete="off"></label>
    <div class="err" id="rsErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="rsGo" style="background:var(--bad);border-color:var(--bad)">Восстановить</button></div>`);
  $("#rsC", box).focus();
  $("#rsGo", box).onclick = async () => {
    $("#rsGo").disabled = true; $("#rsGo").textContent = "Восстанавливаю…";
    try {
      await api("/api/backup/restore", { method: "POST", body: { name, confirm: $("#rsC").value } });
      closeModal(); alert("База восстановлена. Войдите в программу заново."); location.reload();
    } catch (e) { $("#rsErr").textContent = e.message; $("#rsGo").disabled = false; $("#rsGo").textContent = "Восстановить"; }
  };
}

function installUpdate(info) {
  const box = modal(`<div class="modal-head"><h2>Обновить программу до версии ${esc(info.version)}?</h2><button class="x" data-close>×</button></div>
    ${info.notes ? `<div class="notice">Что нового: ${esc(info.notes)}</div>` : ""}
    <p class="hint">Программа будет недоступна примерно 1 минуту — у всех сотрудников. Перед обновлением сохранится копия базы.
      Лучше обновлять, когда никто не вносит данные.</p>
    <div class="err" id="iuErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Позже</button><button class="btn primary" id="iuGo">Обновить сейчас</button></div>`);
  $("#iuGo", box).onclick = async () => {
    $("#iuGo").disabled = true; $("#iuGo").textContent = "Скачиваю обновление…";
    try {
      await api("/api/update/install", { method: "POST" });
      $("#modalBox").innerHTML = `<div class="modal-head"><h2>Устанавливаю обновление…</h2></div>
        <div class="notice">Программа перезапускается. Страница обновится сама, как только всё будет готово.</div>`;
      const wait = setInterval(async () => {
        try { const r = await fetch("/api/ping").then((x) => x.json()); if (r.version === info.version) { clearInterval(wait); location.reload(); } } catch {}
      }, 3000);
    } catch (e) { $("#iuErr").textContent = e.message; $("#iuGo").disabled = false; $("#iuGo").textContent = "Обновить сейчас"; }
  };
}

function wipeDialog(what) {
  const all = what === "all";
  const box = modal(`<div class="modal-head"><h2>${all ? "Удалить всех абонентов и платежи?" : "Удалить все платежи?"}</h2><button class="x" data-close>×</button></div>
    <div class="notice warn">Будут удалены: <b>все платежи</b>, журнал загрузок и сохранённые файлы выписок${all ? ", а также <b>все абоненты</b> с их начислениями, перерасчётами и историей проживающих (дома, улицы и тарифы остаются)" : ""}.
      ${all ? "" : "Абоненты останутся, их долг вернётся к сальдо из базы."}<br>Перед удалением сохранится резервная копия.</div>
    <label class="mt">Чтобы подтвердить, введите слово <b>УДАЛИТЬ</b><input id="wC" autocomplete="off"></label>
    <div class="err" id="wErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="wGo" style="background:var(--bad);border-color:var(--bad)">Удалить</button></div>`);
  $("#wC", box).focus();
  $("#wGo", box).onclick = async () => {
    try {
      const r = await api("/api/admin/wipe", { method: "POST", body: { what, confirm: $("#wC").value } });
      closeModal();
      toast(`Удалено платежей: ${num(r.payments)}${all ? `, абонентов: ${num(r.clients)}` : ""}. Копия сохранена.`);
      refreshSide();
    } catch (e) { $("#wErr").textContent = e.message; }
  };
}

function userEdit(u) {
  const box = modal(`<div class="modal-head"><h2>${u ? "Изменить пользователя" : "Новый сотрудник"}</h2><button class="x" data-close>×</button></div>
    <div class="form"><label>Логин<input id="uLogin" value="${esc(u?.login || "")}" ${u ? "disabled" : ""}></label><label>Имя<input id="uName" value="${esc(u?.name || "")}"></label>
    <label>Роль<select id="uRole"><option value="operator">Оператор</option><option value="admin" ${u?.role === "admin" ? "selected" : ""}>Администратор</option></select></label>
    <label>${u ? "Новый пароль (если нужно сбросить)" : "Пароль"}<input id="uPass" type="text"></label>
    ${u ? `<label class="check full"><input type="checkbox" id="uActive" ${u.active ? "checked" : ""}> Доступ разрешён</label>` : ""}</div>
    <p class="hint">При первом входе сотрудник должен будет сменить пароль на свой.</p><div class="err" id="uErr"></div>
    <div class="modal-foot"><button class="btn" data-close>Отмена</button><button class="btn primary" id="uSave">Сохранить</button></div>`);
  $("#uSave", box).onclick = async () => {
    const body = { login: $("#uLogin").value, name: $("#uName").value, role: $("#uRole").value, password: $("#uPass").value, active: u ? $("#uActive").checked : true };
    try {
      if (u) await api(`/api/users/${u.id}`, { method: "PUT", body }); else await api("/api/users", { method: "POST", body });
      closeModal(); toast("Сохранено"); route();
    } catch (e) { $("#uErr").textContent = e.message; }
  };
}

// ===== Справка =====
Pages.help = async () => {
  const step = (n, title, body) => `<div class="card help-step"><div class="help-n">${n}</div><div><h2>${title}</h2>${body}</div></div>`;
  $("#page").innerHTML = head("Справка", "Как работать с программой") + `
    <div class="notice" style="margin-bottom:16px"><b>Главное отличие от ручной работы.</b> Раньше выписки из банков открывали и переносили в Municipal Service вручную.
      Теперь программа сама забирает выписки с почты, сама находит абонента по лицевому счёту и сама считает долг.
      Ваша задача — <b>разобрать платежи, которые программа не смогла узнать</b>, и <b>выгрузить реестр в 1С</b>.</div>

    <h2 class="mt">Каждый день — 5 минут</h2>
    <div class="grid help-grid">
    ${step(1, "Откройте «Главную»", `<p>Посмотрите, сколько поступило сегодня. В блоке «Последние загрузки» видно, какие выписки пришли с почты.</p>
      <p>Если у загрузки стоит <span class="tag bad">Ошибка</span> — программа не смогла прочитать файл. Сообщите администратору.</p>`)}
    ${step(2, "Разберите «Нераспознанные»", `<p>Жёлтая цифра в меню слева — сколько платежей ждут вас. Это платежи, где плательщик ошибся в лицевом счёте.</p>
      <p>Программа сама подсказывает, кто это скорее всего. Проверьте подсказку и нажмите <b>«✓ Привязать»</b>. Если подсказки нет — <b>«Найти»</b> → фамилия, телефон или «улица дом» → <b>«Выбрать»</b>.</p>
      <p>Если платёж не за наши услуги (ошибочный, возврат) — нажмите <b>«…» → «Исключить из учёта»</b>.</p>`)}
    ${step(3, "Выгрузите в 1С", `<p>Откройте <b>«Отчёты и 1С»</b> → блок «Выгрузка в 1С» → <b>«Выгрузить»</b>. Файл сохранится в папку «Загрузки».</p>
      <p>Галочка «Только ещё не выгруженные» гарантирует, что один платёж не попадёт в 1С дважды.</p>`)}
    </div>

    <h2 class="mt">Частые задачи</h2>
    <div class="card"><table><tbody>
      <tr><td style="width:40%"><b>Абонент говорит, что заплатил</b></td><td>«Платежи» → в поиске введите ЛС или фамилию. Если платежа нет — проверьте «Нераспознанные»: возможно, он ввёл чужой ЛС.</td></tr>
      <tr><td><b>Узнать долг абонента</b></td><td>«Абоненты» → поиск → нажмите на строку. В карточке — текущий долг и все оплаты.</td></tr>
      <tr><td><b>Список должников для обзвона</b></td><td>«Должники» → «Не платили: больше 3 месяцев» → «Скачать список в Excel».</td></tr>
      ${UI.reconcile ? `<tr><td><b>Проверить, всё ли банк перечислил</b></td><td>«Сверка с банком» → загрузите выписку по расчётному счёту (или внесите поступление вручную). Красным — где не хватает денег.</td></tr>` : ""}
      <tr><td><b>Найти по телефону или адресу</b></td><td>В любом поиске: «87771234567», «555-11-22», «абая 13», «13 пушкина» — формат и порядок слов не важны.</td></tr>
      ${UI.backup ? `<tr><td><b>Нужна копия базы</b></td><td>«Настройки» → «Резервные копии базы» → «Скачать» у нужной даты. Копии делаются каждый день сами.</td></tr>` : ""}
      <tr><td><b>Отчёт для руководителя за месяц</b></td><td>«Отчёты и 1С» → «Прошлый месяц» → «Поступления по дням».</td></tr>
      <tr><td><b>Выписку прислали не на почту, а в WhatsApp</b></td><td>Сохраните файл → «Платежи» → «Загрузить выписку» → перетащите файл в окно. Повторная загрузка не создаёт дублей.</td></tr>
      <tr><td><b>Новый абонент</b></td><td>«Абоненты» → «Новый абонент». Его платежи, которые уже пришли, привяжутся автоматически.</td></tr>
      ${ME.billing ? `<tr><td><b>Квитанции на весь дом</b></td><td>«Дома и квитанции» → найдите дом («победы 3») → выберите месяц → <b>«Квитанции»</b>. Получится один PDF на всех жильцов, по 2 квитанции на лист. Долг в квитанции — на 1-е число следующего месяца (за сентябрь — на 01.10).</td></tr>
      <tr><td><b>Изменилось число проживающих</b></td><td>Карточка абонента → «Проживающих: изменить / история» → новое число и <b>с какой даты</b>. Если дата в прошлом — уже начисленные месяцы пересчитаются сами (по дням).</td></tr>
      <tr><td><b>Снять начисление по дому</b></td><td>«Дома и квитанции» → дом → «Перерасчёт по дому…» → месяц. Можно всем жильцам или только отмеченным галочкой. Отменяется одной кнопкой.</td></tr>
      <tr><td><b>Выписка лицевого счёта</b></td><td>Карточка абонента → «Выписка лицевого счёта» → период (например, с 01.01.2026 по сегодня) → PDF или Excel. Видно каждое начисление и каждую оплату с банком.</td></tr>
      <tr><td><b>Оплата наличными (касса или контролёр)</b></td><td>Карточка абонента → «Принять наличные» → сумма, дата, где принята. Долг уменьшится сразу.</td></tr>
      <tr><td><b>Начисление за месяц</b></td><td>Администратор: «Начисления» → месяц → «Посчитать» → «Начислить». Один раз в месяц, на всех. Ошибочное начисление можно отменить.</td></tr>
      <tr><td><b>Отчёт по абонентам контролёра</b></td><td>«Отчёты и 1С» → «Отчёт по абонентам контролёра» → месяц → «Показать» или «Excel».</td></tr>
      <tr><td><b>Файл из Казпочты, Касса24, Aplat</b></td><td>Загрузите как обычную выписку. Если программа не узнала, откуда файл, — выберите источник в списке. Если в файле нет лицевого счёта, программа подскажет абонента по адресу и ФИО (раздел «Нераспознанные»).</td></tr>` : ""}
      <tr><td><b>Обновить долги из Municipal Service</b></td><td>Выгрузите список абонентов с сальдо в Excel → «Абоненты» → «Загрузить базу из Excel» → укажите дату, на которую посчитано сальдо.</td></tr>
    </tbody></table></div>

    <h2 class="mt">Как считается долг</h2>
    <div class="card"><p style="margin:0">${ME.billing ? `Долг = <b>все начисления</b> − <b>перерасчёты</b> − <b>все оплаты</b> (банки, Казпочта, касса, контролёр).
      Начисление за месяц = проживающие × тариф. Оплата засчитывается в том месяце, когда её внесли. Зелёным показана переплата.`
      : `Текущий долг = <b>долг на дату сверки</b> (из Municipal Service) − <b>все оплаты после этой даты</b>.
      Зелёным показана переплата. Чтобы долги были точными, раз в месяц загружайте свежее сальдо из Municipal Service.`}</p></div>

    <h2 class="mt">Если что-то не работает</h2>
    <div class="card"><table><tbody>
      <tr><td style="width:40%"><b>Программа не открывается на моём ПК</b></td><td>Проверьте, что главный компьютер включён. Возле часов на нём должен быть зелёный значок «₸».</td></tr>
      <tr><td><b>Слева «Ошибка почты»</b></td><td>Администратор: «Настройки» → «Проверить подключение». Чаще всего сменили пароль от почты — создайте новый пароль для внешнего приложения.</td></tr>
      <tr><td><b>Выписки перестали приходить</b></td><td>Нажмите «Проверить почту сейчас» на Главной. Посмотрите «Журнал загрузок».</td></tr>
      <tr><td><b>Забыл пароль</b></td><td>Администратор: «Настройки» → «Пользователи» → «Изменить» → задайте новый пароль.</td></tr>
    </tbody></table></div>`;
};

// клавиша «/» — к поиску
document.addEventListener("keydown", (e) => {
  if (e.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) { const s = $("#fQ"); if (s) { e.preventDefault(); s.focus(); } }
});

start().then(() => { if (!ME) showLogin(); });
