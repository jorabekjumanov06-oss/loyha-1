"use strict";

const $ = (id) => document.getElementById(id);

const state = {
  tab: "online",
  query: "", lang: "",
  page: 1, items: [], itemKeys: new Set(), hasMore: false,
  searchSeq: 0, controller: null,
  catalog: [], mine: [],
  keys: {},                       // saqlangan kitoblar: kalit -> shaxsiy ro'yxatdagi id
  user: null,
  token: localStorage.getItem("token") || "",
  open: null,                     // {kind: "online" | "catalog" | "mine", item}
  authMode: "login",
};

const SPINES = {
  "Dasturlash": "#2f5d8a", "Kiberxavfsizlik": "#5b3a6e", "Falsafa": "#7a5230",
  "Badiiy adabiyot": "#8a3b3b", "Tarix": "#6b6232", "Fan va texnika": "#2b6b6a",
  "Boshqa": "#56627a",
};
const LANG_NAMES = {
  en: "English", eng: "English", ru: "Русский", rus: "Русский", uz: "O'zbekcha", uzb: "O'zbekcha",
  tr: "Türkçe", tur: "Türkçe", de: "Deutsch", ger: "Deutsch", fr: "Français", fre: "Français",
  es: "Español", spa: "Español",
};
const SUGGESTIONS = ["Python", "Alisher Navoiy", "Cryptography", "Philosophy", "Algorithms"];

// ---------------------------------------------------------------- yordamchilar
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function toast(text, isError = false) {
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " error" : "");
  el.textContent = text;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

async function api(path, { method = "GET", body, signal } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  let res;
  try {
    res = await fetch(path, { method, headers, signal, body: body !== undefined ? JSON.stringify(body) : undefined });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new Error("Serverga ulanib bo'lmadi. server.py ishlayotganini tekshiring.");
  }
  let data = {};
  try { data = await res.json(); } catch { /* bo'sh javob */ }
  if (!res.ok) {
    if (res.status === 401 && state.token) {   // sessiya tugagan (masalan, server qayta ishga tushgan)
      setUser(null, "");
      toast("Sessiya tugadi. Qaytadan kiring.", true);
    }
    throw new Error(data.error || `Xato (HTTP ${res.status})`);
  }
  return data;
}

function langLabels(codes) {
  return [...new Set((codes || []).map((c) => LANG_NAMES[c]).filter(Boolean))];
}

const isAdmin = () => state.user && state.user.role === "admin";
const savedId = (item) => (item.key ? state.keys[item.key] : null) || null;

// ---------------------------------------------------------------- kartalar
function coverHTML(item, withRibbon = false) {
  const spine = SPINES[item.genre] || SPINES["Boshqa"];
  const img = item.cover
    ? `<img src="${esc(item.cover)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : "";
  const ribbon = withRibbon && savedId(item) ? `<span class="ribbon">Saqlangan</span>` : "";
  return `<div class="cover" style="--spine:${spine}">
    <div class="ph"><span>${esc(item.title)}</span><small>${esc((item.authors || [])[0] || "")}</small></div>
    ${img}${ribbon}
  </div>`;
}

function cardHTML(item, i, list) {
  const by = (item.authors || []).join(", ") || "Muallif noma'lum";
  const src = list === "online" ? (item.sources || []).join(" · ") : "";
  return `<button type="button" class="book" data-list="${list}" data-i="${i}">
    ${coverHTML(item, list !== "mine")}
    <h3>${esc(item.title)}</h3>
    <span class="by">${esc(by)}</span>
    ${src ? `<span class="src">${esc(src)}</span>` : ""}
  </button>`;
}

function skeletons(n = 10) {
  return Array.from({ length: n }, () =>
    `<div class="skel"><div class="cover"></div><div class="line"></div><div class="line s"></div></div>`).join("");
}

function message(title, text, extra = "") {
  return `<div class="msg"><strong>${esc(title)}</strong>${esc(text)}${extra}</div>`;
}

function renderOnline() {
  $("onlineGrid").innerHTML = state.items.map((it, i) => cardHTML(it, i, "online")).join("");
  $("moreBtn").hidden = !state.hasMore;
}

function renderCatalog() {
  $("catGrid").innerHTML = state.catalog.length
    ? state.catalog.map((b, i) => cardHTML(b, i, "catalog")).join("")
    : message("Katalogda kitob topilmadi", "Boshqa so'z bilan qidirib ko'ring.");
}

function renderMine() {
  const grid = $("mineGrid");
  $("mineTools").hidden = !state.user;
  if (!state.user) {
    grid.innerHTML = message("Kitoblaringizni saqlash uchun kiring",
      "Har bir foydalanuvchining ro'yxati alohida bo'ladi va faqat o'ziga ko'rinadi.",
      `<div class="suggest"><button type="button" data-auth="login">Kirish</button>
       <button type="button" class="solid" data-auth="register">Ro'yxatdan o'tish</button></div>`);
    return;
  }
  grid.innerHTML = state.mine.length
    ? state.mine.map((b, i) => cardHTML(b, i, "mine")).join("")
    : message(state.keysTotal ? "Bunday kitob topilmadi" : "Ro'yxatingiz hozircha bo'sh",
        state.keysTotal ? "Qidiruv yoki janr filtrini o'zgartiring."
          : "Internetdan yoki katalogdan kitob topib, \"Mening kitoblarimga saqlash\" tugmasini bosing.");
}

function renderAll() {
  renderOnline();
  renderCatalog();
  renderMine();
}

// ---------------------------------------------------------------- internetdan qidirish
function showWelcome() {
  $("sourceStatus").innerHTML = "";
  $("onlineGrid").innerHTML = message(
    "Qaysi kitobni qidiryapsiz?",
    "Nom, muallif yoki mavzuni yozing. Natijalar uch xalqaro kutubxonadan yig'iladi.",
    `<div class="suggest">${SUGGESTIONS.map((s) => `<button type="button" class="chip" data-suggest="${esc(s)}">${esc(s)}</button>`).join("")}</div>`
  );
  $("moreBtn").hidden = true;
}

async function doSearch(reset = true) {
  const q = $("searchInput").value.trim();
  if (q.length < 2) { if (reset) showWelcome(); return; }
  if (state.tab !== "online") switchTab("online");

  if (reset) {
    state.page = 1; state.items = []; state.itemKeys = new Set(); state.hasMore = false;
    $("onlineGrid").innerHTML = skeletons();
    $("sourceStatus").innerHTML = "";
    $("moreBtn").hidden = true;
  } else {
    state.page += 1;
  }
  state.query = q;
  state.lang = $("langSelect").value;

  if (state.controller) state.controller.abort();
  state.controller = new AbortController();
  const seq = ++state.searchSeq;
  $("searchBtn").disabled = true;
  $("moreBtn").disabled = true;

  try {
    const params = new URLSearchParams({ q, page: state.page });
    if (state.lang) params.set("lang", state.lang);
    const data = await api("/api/search?" + params, { signal: state.controller.signal });
    if (seq !== state.searchSeq) return;

    for (const it of data.results) {
      if (!state.itemKeys.has(it.key)) { state.itemKeys.add(it.key); state.items.push(it); }
    }
    state.hasMore = data.has_more;

    const statuses = Object.values(data.sources);
    $("sourceStatus").innerHTML = statuses.map((s) => s.ok
      ? `<span class="chip">${esc(s.name)}: ${s.count} ta</span>`
      : `<span class="chip fail" title="${esc(s.error)}">${esc(s.name)}: ${esc(s.error)}</span>`).join("");

    if (state.items.length === 0) {
      const allFailed = statuses.every((s) => !s.ok);
      $("onlineGrid").innerHTML = allFailed
        ? message("Manbalarga ulanib bo'lmadi", "Internet aloqasini tekshirib, qaytadan urinib ko'ring.")
        : message("Hech narsa topilmadi", "Boshqa so'z bilan yoki tilni \"Barcha tillar\"ga o'zgartirib qidiring.");
      $("moreBtn").hidden = true;
    } else {
      renderOnline();
    }
  } catch (e) {
    if (e.name === "AbortError" || seq !== state.searchSeq) return;
    if (reset) $("onlineGrid").innerHTML = message("Qidirib bo'lmadi", e.message);
    else { state.page -= 1; toast(e.message, true); }
  } finally {
    if (seq === state.searchSeq) { $("searchBtn").disabled = false; $("moreBtn").disabled = false; }
  }
}

// ---------------------------------------------------------------- katalog va shaxsiy ro'yxat
async function loadCatalog() {
  const params = new URLSearchParams();
  const q = $("catSearch").value.trim();
  const genre = $("catGenre").value;
  if (q) params.set("q", q);
  if (genre !== "all") params.set("genre", genre);
  try {
    const data = await api("/api/catalog?" + params);
    state.catalog = data.books;
    $("catCount").textContent = data.total;
    renderCatalog();
  } catch (e) {
    $("catGrid").innerHTML = message("Katalogni yuklab bo'lmadi", e.message);
  }
}

async function loadMine() {
  if (!state.user) {
    state.mine = []; state.keys = {}; state.keysTotal = 0;
    $("mineCount").textContent = "0";
    renderAll();
    return;
  }
  const params = new URLSearchParams();
  const q = $("mineSearch").value.trim();
  const genre = $("mineGenre").value;
  if (q) params.set("q", q);
  if (genre !== "all") params.set("genre", genre);
  try {
    const data = await api("/api/my/books?" + params);
    state.mine = data.books;
    state.keys = data.keys;
    state.keysTotal = data.total;
    $("mineCount").textContent = data.total;
    renderAll();
  } catch (e) {
    if (state.user) $("mineGrid").innerHTML = message("Ro'yxatni yuklab bo'lmadi", e.message);
  }
}

// ---------------------------------------------------------------- kitob oynasi
function detailHTML(kind, item) {
  const mine = kind === "mine";
  const facts = [];
  if (item.genre) facts.push(item.genre);
  if (item.year) facts.push(item.year + "-yil");
  if (item.pages) facts.push(item.pages + " bet");
  facts.push(...langLabels(item.languages));
  const subjects = (item.subjects || []).slice(0, 6);

  const links = (item.links || []).map((l) =>
    `<a class="${l.kind === "read" ? "read" : ""}" href="${esc(l.url)}" target="_blank" rel="noopener noreferrer">${esc(l.name)}</a>`).join("");

  const actions = [];
  if (mine) {
    actions.push(`<button type="button" class="danger" data-act="unsave">Ro'yxatimdan olib tashlash</button>`);
  } else if (savedId(item)) {
    actions.push(`<button type="button" data-act="open-saved">Mening kitoblarimda ko'rish</button>`);
    actions.push(`<button type="button" class="danger" data-act="unsave">Ro'yxatimdan olib tashlash</button>`);
  } else {
    actions.push(`<button type="button" data-act="save">Mening kitoblarimga saqlash</button>`);
  }
  if (kind === "catalog" && isAdmin()) {
    actions.push(`<button type="button" class="danger" data-act="delete-catalog">Katalogdan o'chirish</button>`);
  }

  const notes = mine ? `
    <div class="comments">
      <h3>Mening izohlarim (${item.comments.length})</h3>
      ${item.comments.map((c) => `
        <div class="comment">
          <div>${esc(c.text)}<time>${esc(new Date(c.created).toLocaleDateString())}</time></div>
          <button type="button" class="danger" data-act="del-comment" data-cid="${esc(c.id)}" aria-label="Izohni o'chirish">O'chirish</button>
        </div>`).join("") || `<p class="none">Hozircha izoh yo'q. Izohlar faqat sizga ko'rinadi.</p>`}
      <form class="comment-form" data-act="comment">
        <input name="text" maxlength="500" required placeholder="Shaxsiy izoh yozing..." aria-label="Izoh" />
        <button type="submit">Saqlash</button>
      </form>
    </div>` : "";

  return `
    <button type="button" class="close" data-act="close" aria-label="Yopish">&times;</button>
    <div class="detail">
      ${coverHTML(item)}
      <div>
        <h2 id="dlgTitle">${esc(item.title)}</h2>
        <div class="authors">${esc((item.authors || []).join(", "))}</div>
        <div class="facts">${facts.map((f) => `<span class="fact">${esc(f)}</span>`).join("")}</div>
        ${item.description ? `<p class="desc">${esc(item.description)}</p>`
          : `<p class="desc none">Bu kitob uchun tavsif topilmadi.</p>`}
        ${subjects.length ? `<div class="facts">${subjects.map((s) => `<span class="fact">${esc(s)}</span>`).join("")}</div>` : ""}
        ${links ? `<div class="links">${links}</div>` : ""}
        <div class="actions">${actions.join("")}</div>
      </div>
      ${notes}
    </div>`;
}

function openBook(kind, item) {
  state.open = { kind, item };
  const dlg = $("bookDialog");
  dlg.innerHTML = detailHTML(kind, item);
  if (!dlg.open) dlg.showModal();
}

function refreshDialog() {
  const dlg = $("bookDialog");
  if (!state.open || !dlg.open) return;
  const scroll = dlg.scrollTop;
  dlg.innerHTML = detailHTML(state.open.kind, state.open.item);
  dlg.scrollTop = scroll;
}

function requireLogin(message_) {
  if (state.user) return true;
  toast(message_ || "Avval tizimga kiring", true);
  openAuth("login");
  return false;
}

async function saveBook(item) {
  if (!requireLogin("Kitobni saqlash uchun tizimga kiring")) return;
  try {
    const payload = {
      title: item.title, authors: item.authors, genre: item.genre, year: item.year,
      pages: item.pages, cover: item.cover, description: item.description,
      subjects: item.subjects, links: item.links,
    };
    const data = await api("/api/my/books", { method: "POST", body: payload });
    toast(data.duplicate ? "Bu kitob ro'yxatingizda allaqachon bor" : "Ro'yxatingizga saqlandi");
    await loadMine();
    refreshDialog();
  } catch (e) { toast(e.message, true); }
}

async function unsaveBook(kind, item) {
  const id = kind === "mine" ? item.id : savedId(item);
  if (!id) return;
  if (!confirm(`"${item.title}" kitobini ro'yxatingizdan olib tashlaysizmi?`)) return;
  try {
    await api("/api/my/books/" + encodeURIComponent(id), { method: "DELETE" });
    toast("Ro'yxatingizdan olib tashlandi");
    if (kind === "mine") $("bookDialog").close();
    await loadMine();
    refreshDialog();
  } catch (e) { toast(e.message, true); }
}

async function deleteCatalogBook(book) {
  if (!confirm(`"${book.title}" kitobini katalogdan o'chirasizmi? (Userlarning shaxsiy ro'yxatlariga ta'sir qilmaydi)`)) return;
  try {
    await api("/api/catalog/" + encodeURIComponent(book.id), { method: "DELETE" });
    $("bookDialog").close();
    toast("Katalogdan o'chirildi");
    loadCatalog();
  } catch (e) { toast(e.message, true); }
}

async function addComment(book, text) {
  try {
    const data = await api(`/api/my/books/${encodeURIComponent(book.id)}/comments`, { method: "POST", body: { text } });
    book.comments.push(data.comment);
    refreshDialog();
  } catch (e) { toast(e.message, true); }
}

async function deleteComment(book, cid) {
  try {
    await api(`/api/my/books/${encodeURIComponent(book.id)}/comments/${encodeURIComponent(cid)}`, { method: "DELETE" });
    book.comments = book.comments.filter((c) => c.id !== cid);
    refreshDialog();
  } catch (e) { toast(e.message, true); }
}

// ---------------------------------------------------------------- foydalanuvchi
function renderAuthBox() {
  const box = $("authBox");
  if (state.user) {
    box.innerHTML = `<span class="who">${esc(state.user.username)}${isAdmin() ? "<small>admin</small>" : ""}</span>
      <button type="button" class="ghost" id="logoutBtn">Chiqish</button>`;
  } else {
    box.innerHTML = `<button type="button" class="ghost" data-auth="login">Kirish</button>
      <button type="button" class="solid" data-auth="register">Ro'yxatdan o'tish</button>`;
  }
  $("adminPanel").hidden = !isAdmin();
}

function setUser(user, token) {
  state.user = user;
  state.token = token;
  if (token) localStorage.setItem("token", token); else localStorage.removeItem("token");
  renderAuthBox();
  if (!user) {
    state.mine = []; state.keys = {}; state.keysTotal = 0;
    $("mineCount").textContent = "0";
    if (state.open && state.open.kind === "mine") $("bookDialog").close();
    renderAll();
    refreshDialog();
  }
}

function openAuth(mode) {
  state.authMode = mode;
  const reg = mode === "register";
  $("authTitle").textContent = reg ? "Ro'yxatdan o'tish" : "Kirish";
  $("authSubmit").textContent = reg ? "Ro'yxatdan o'tish" : "Kirish";
  $("authPass2Wrap").hidden = !reg;
  $("authPass").autocomplete = reg ? "new-password" : "current-password";
  $("authSwitchText").textContent = reg ? "Akkauntingiz bormi?" : "Akkauntingiz yo'qmi?";
  $("authSwitch").textContent = reg ? "Kirish" : "Ro'yxatdan o'tish";
  $("authError").textContent = "";
  $("authPass").value = ""; $("authPass2").value = "";
  const dlg = $("authDialog");
  if (!dlg.open) dlg.showModal();
  $("authUser").focus();
}

async function submitAuth(e) {
  e.preventDefault();
  const reg = state.authMode === "register";
  const username = $("authUser").value.trim();
  const password = $("authPass").value;
  if (!username || !password) { $("authError").textContent = "Barcha maydonlarni to'ldiring"; return; }
  if (reg && password !== $("authPass2").value) { $("authError").textContent = "Parollar bir xil emas"; return; }
  $("authSubmit").disabled = true;
  try {
    const data = await api(reg ? "/api/register" : "/api/login", { method: "POST", body: { username, password } });
    $("authDialog").close();
    $("authPass").value = ""; $("authPass2").value = "";
    setUser(data.user, data.token);
    toast(reg ? `Xush kelibsiz, ${data.user.username}!` : `Salom, ${data.user.username}`);
    await loadMine();
    refreshDialog();
  } catch (err) {
    $("authError").textContent = err.message;
  } finally {
    $("authSubmit").disabled = false;
  }
}

// ---------------------------------------------------------------- tablar
function switchTab(tab) {
  state.tab = tab;
  for (const [t, btn, view] of [["online", "tabOnline", "onlineView"], ["catalog", "tabCatalog", "catalogView"], ["mine", "tabMine", "mineView"]]) {
    $(btn).setAttribute("aria-selected", t === tab);
    $(view).hidden = t !== tab;
  }
  if (tab === "catalog") loadCatalog();
  if (tab === "mine") loadMine();
}

// ---------------------------------------------------------------- hodisalar
function debounced(fn, ms) {
  let t;
  return () => { clearTimeout(t); t = setTimeout(fn, ms); };
}

function init() {
  $("searchForm").addEventListener("submit", (e) => { e.preventDefault(); doSearch(true); });
  $("searchInput").addEventListener("input", debounced(() => {
    if ($("searchInput").value.trim().length >= 2) doSearch(true);
  }, 600));
  $("langSelect").addEventListener("change", () => doSearch(true));
  $("moreBtn").addEventListener("click", () => doSearch(false));

  $("tabOnline").addEventListener("click", () => switchTab("online"));
  $("tabCatalog").addEventListener("click", () => switchTab("catalog"));
  $("tabMine").addEventListener("click", () => switchTab("mine"));

  $("catSearch").addEventListener("input", debounced(loadCatalog, 250));
  $("catGenre").addEventListener("change", loadCatalog);
  $("mineSearch").addEventListener("input", debounced(loadMine, 250));
  $("mineGenre").addEventListener("change", loadMine);

  // kartalar (event delegation)
  document.addEventListener("click", (e) => {
    const auth = e.target.closest("[data-auth]");
    if (auth) return openAuth(auth.dataset.auth);
    if (e.target.id === "logoutBtn") return logout();
    const sug = e.target.closest("[data-suggest]");
    if (sug) { $("searchInput").value = sug.dataset.suggest; doSearch(true); return; }
    const card = e.target.closest(".book");
    if (card) {
      const list = card.dataset.list, i = +card.dataset.i;
      const source = list === "online" ? state.items : list === "catalog" ? state.catalog : state.mine;
      if (source[i]) openBook(list, source[i]);
    }
  });

  // rasm yuklanmasa yoki bo'sh bo'lsa - muqova o'rnida matn ko'rinadi
  document.addEventListener("error", (e) => { if (e.target.tagName === "IMG") e.target.remove(); }, true);
  document.addEventListener("load", (e) => {
    if (e.target.tagName === "IMG" && e.target.naturalWidth <= 1) e.target.remove();
  }, true);

  // kitob oynasi
  const dlg = $("bookDialog");
  dlg.addEventListener("click", (e) => {
    if (e.target === dlg) return dlg.close();
    const btn = e.target.closest("[data-act]");
    if (!btn || !state.open) return;
    const { kind, item } = state.open;
    switch (btn.dataset.act) {
      case "close": dlg.close(); break;
      case "save": saveBook(item); break;
      case "unsave": unsaveBook(kind, item); break;
      case "open-saved": {
        const id = savedId(item);
        dlg.close();
        switchTab("mine");
        const wait = setInterval(() => {   // ro'yxat yuklanguncha kutamiz
          const b = state.mine.find((x) => x.id === id);
          if (b) { clearInterval(wait); openBook("mine", b); }
        }, 100);
        setTimeout(() => clearInterval(wait), 3000);
        break;
      }
      case "delete-catalog": deleteCatalogBook(item); break;
      case "del-comment": deleteComment(item, btn.dataset.cid); break;
    }
  });
  dlg.addEventListener("submit", (e) => {
    const form = e.target.closest("form[data-act='comment']");
    if (!form || !state.open) return;
    e.preventDefault();
    const text = form.elements.text.value.trim();
    if (text) addComment(state.open.item, text);
  });

  // kirish / ro'yxatdan o'tish
  $("authForm").addEventListener("submit", submitAuth);
  $("authCancel").addEventListener("click", () => $("authDialog").close());
  $("authSwitch").addEventListener("click", () => openAuth(state.authMode === "login" ? "register" : "login"));

  // admin: katalogga kitob qo'shish
  $("adminPanel").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/catalog", {
        method: "POST",
        body: {
          title: $("newTitle").value, authors: $("newAuthor").value, genre: $("newGenre").value,
          year: $("newYear").value || null, cover: $("newCover").value, description: $("newDesc").value,
        },
      });
      e.target.reset();
      toast("Katalogga qo'shildi");
      loadCatalog();
    } catch (err) { toast(err.message, true); }
  });

  bootstrap();
}

async function logout() {
  try { await api("/api/logout", { method: "POST" }); } catch { /* e'tiborsiz */ }
  setUser(null, "");
  toast("Tizimdan chiqdingiz");
}

async function bootstrap() {
  showWelcome();
  renderAuthBox();
  try {
    const cfg = await api("/api/config");
    const options = cfg.genres.map((g) => `<option>${esc(g)}</option>`).join("");
    const filter = `<option value="all">Barcha janrlar</option>` + options;
    $("catGenre").innerHTML = filter;
    $("mineGenre").innerHTML = filter;
    $("newGenre").innerHTML = options;
    if (cfg.user) setUser(cfg.user, state.token);
    else if (state.token) setUser(null, "");   // eskirgan token
  } catch (e) {
    toast(e.message, true);
  }
  loadCatalog();
  if (state.user) loadMine();
}

init();
