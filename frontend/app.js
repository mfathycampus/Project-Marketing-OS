import { render } from "preact";
import { useState, useEffect, useRef } from "preact/hooks";
import { html, API, PLATFORMS, toastSetter, can, api, useFetch, LoadErrors, useHash, arDate, Busy, session } from "./lib.js";
import { Login, Users, Audit, Account } from "./pages/account.js";
import { CampaignPage } from "./pages/campaigns.js";
import { Home } from "./pages/home.js";
import { MediaLibraryPage } from "./pages/media.js";
import { PlacesPage } from "./pages/places.js";
import { Projects, Project } from "./pages/projects.js";
import { Studio } from "./pages/studio.js";
import { SystemStatus } from "./pages/system.js";

/* ---------- App shell: auth, navigation, routing ---------- */
function App() {
  const parts = useHash();
  const [toast, setToast] = useState(null);
  const [auth, setAuth] = useState(null);  // /auth/me
  const [menu, setMenu] = useState(false);  // phone: the drawer with every page
  const timer = useRef();
  session.setToast((m, ok = false) => { setToast({ m, ok }); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(null), 6000); });
  const loadMe = () => fetch(API + "/auth/me").then((r) => r.json()).then((m) => { session.setCsrf(m.csrf); session.setUser(m.user); setAuth(m); }).catch(() => setAuth({ auth: false }));
  useEffect(() => { loadMe(); }, []);
  session.setOnUnauthorized(() => setAuth((a) => (a && a.mode === "users" ? { ...a, user: null } : a)));
  if (!auth) return html`<main><${Busy} text="تحميل..." /></main>`;
  if (auth.mode === "users" && !auth.user) return html`<main><${Login} onDone=${(r) => { session.setCsrf(r.csrf); session.setUser(r.user); setAuth({ ...auth, user: r.user, csrf: r.csrf }); }} /></main>`;
  const ui = { api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), PLATFORMS, arDate };
  const logout = async () => { try { await api("/auth/logout", { method: "POST" }); } catch {} session.setCsrf(""); session.setUser(null); location.hash = "#/"; loadMe(); };
  const me = auth.user;
  let view;
  if (parts[0] === "p" && parts[1]) view = parts[2] === "c" && parts[3] ? html`<${CampaignPage} pid=${parts[1]} cid=${parts[3]} />` : html`<${Project} id=${parts[1]} tab=${parts[2]} key=${parts[1]} />`;
  else if (parts[0] === "studio") view = html`<${Studio} />`;
  else if (parts[0] === "places") view = html`<${PlacesPage} />`;
  else if (parts[0] === "users" && can("admin")) view = html`<${Users} ui=${ui} />`;
  else if (parts[0] === "audit" && can("admin")) view = html`<${Audit} ui=${ui} />`;
  else if (parts[0] === "system" && can("admin")) view = html`<${SystemStatus} ui=${ui} />`;
  else if (parts[0] === "account" && me) view = html`<${Account} ui=${ui} me=${me} />`;
  else if ((parts[0] || "").split("?")[0] === "media") {
    const q = Object.fromEntries(new URLSearchParams((parts[0] || "").split("?")[1] || ""));
    view = html`<${MediaLibraryPage} fromUrl=${q.p || ""} />`;
  }
  else view = html`<${Home} /><${Projects} />`;
  const here = parts[0] || "";
  const links = [["#/", "الرئيسية", "⌂", here === "" || here === "p"], ["#/studio", "استوديو الفيديو", "🎬", here === "studio"],
    ["#/media", "مكتبة الوسائط", "🖼", here.startsWith("media")], ["#/places", "أماكن من جوجل", "📍", here === "places"]];
  const admin = me && can("admin") ? [["#/system", "حالة النظام"], ["#/users", "المستخدمون"], ["#/audit", "السجل"]] : [];
  const who = me ? `${me.name || me.username} · ${{ admin: "مدير", reviewer: "مراجع", editor: "كاتب" }[me.role]}` : "";
  return html`<header class="top">
      <a class="logo" href="#/">Marketing OS</a>
      <nav class="desk">${links.map(([href, label, , on]) => html`<a href=${href} class=${on ? "on" : ""}>${label}</a>`)}</nav>
      <span class="sp"></span>
      <nav class="desk">${admin.map(([href, label]) => html`<a href=${href} class=${here === href.slice(2) ? "on" : ""}>${label}</a>`)}</nav>
      ${me ? html`<a href="#/account" class="desk muted who">${who}</a><button class="desk" onClick=${logout}>خروج</button>` : html`<a href="/docs" class="desk muted who">API</a>`}
      <button class="mob menu-btn" aria-label="القائمة" onClick=${() => setMenu(!menu)}>${menu ? "✕" : "☰"}</button>
    </header>
    ${menu && html`<div class="drawer" onClick=${() => setMenu(false)}><nav onClick=${(e) => e.target.tagName === "A" && setMenu(false)}>
      ${links.map(([href, label, icon]) => html`<a href=${href}>${icon} ${label}</a>`)}
      ${admin.length > 0 && html`<hr />`}${admin.map(([href, label]) => html`<a href=${href}>${label}</a>`)}
      <hr />${me ? html`<a href="#/account">👤 ${who}</a><button onClick=${logout}>خروج</button>` : ""}
    </nav></div>`}
    <main><${LoadErrors} />${view}</main>
    <nav class="bottom-nav mob">${links.map(([href, label, icon, on]) => html`<a href=${href} class=${on ? "on" : ""}><span>${icon}</span>${label.split(" ")[0]}</a>`)}
      <a href="#" onClick=${(e) => { e.preventDefault(); setMenu(true); }}><span>☰</span>المزيد</a></nav>
    ${toast && html`<div class=${"toast" + (toast.ok ? " ok" : "")} onClick=${() => setToast(null)}>${toast.m}</div>`}`;
}

render(html`<${App} />`, document.getElementById("app"));
