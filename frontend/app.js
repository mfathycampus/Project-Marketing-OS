import { h, render } from "preact";
import { useState, useEffect, useCallback, useRef } from "preact/hooks";
import htm from "htm";
import { Autopilot } from "./pages/autopilot.js";
import { Login, Users, Audit, Account } from "./pages/account.js";
import { SystemStatus } from "./pages/system.js";
import { Quality, approvePath } from "./pages/quality.js";
import { VoiceStudio } from "./pages/voice.js";

const html = htm.bind(h);
const API = "/api/v1";

const STATUS = {
  draft: "مسودة", ai_generated: "بدون تصميم", design_pending: "جارٍ التصميم", design_ready: "التصميم جاهز",
  pending_approval: "بانتظار الموافقة", approved: "معتمد", rejected: "مرفوض", archived: "مؤرشف",
};
const PSTATUS = { scheduled: "مجدول", publishing: "جارٍ النشر", needs_check: "يحتاج تحققًا قبل الإعادة", awaiting_manual: "بانتظار النشر اليدوي", published: "تم النشر", failed: "فشل", cancelled: "ملغى" };
const PLATFORMS = { instagram: "إنستغرام", facebook: "فيسبوك", tiktok: "تيك توك", linkedin: "لينكدإن", x: "إكس" };
const OBJECTIVES = { increase_orders: "زيادة الطلبات", brand_awareness: "الوعي بالعلامة", new_product: "إطلاق منتج جديد", engagement: "رفع التفاعل" };
const TEMPLATE_LABELS = { offer_square: "عرض", quote_square: "معرفة", announcement_story: "ستوري", problem_solution_square: "مشكلة وحل", steps_square: "خطوات" };

let toastSetter = () => {};
let csrfToken = "";  // sent with every change; the server refuses changes without it (CSRF protection)
let onUnauthorized = () => {};
let currentUser = null;  // {username, role, ...} or null when the app runs without users
const can = (level) => !currentUser || ({ editor: 1, reviewer: 2, admin: 3 }[currentUser.role] || 0) >= { edit: 1, approve: 2, admin: 3 }[level];
async function api(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const res = await fetch(API + path, {
    ...opts,
    headers: { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(method !== "GET" && csrfToken ? { "X-CSRF-Token": csrfToken } : {}), ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  if (!res.ok) {
    let detail = res.statusText;
    try { const j = await res.json(); detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
    toastSetter(detail);
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

/* multipart upload (recordings, files) with the session's CSRF token; same error handling as api() */
async function upload(path, formData) {
  const res = await fetch(API + path, { method: "POST", body: formData, headers: csrfToken ? { "X-CSRF-Token": csrfToken } : {} });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  if (!res.ok) { let d = res.statusText; try { const j = await res.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} toastSetter(d); throw new Error(d); }
  return res.json();
}

/* POST JSON, get a file back (generated audio): same headers and errors as api() */
async function postBlob(path, body) {
  const res = await fetch(API + path, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}) } });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  if (!res.ok) { let d = res.statusText; try { const j = await res.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} toastSetter(d); throw new Error(d); }
  return res.blob();
}

function DesignEngine({ tick }) {
  const [h] = useFetch("/designs/health", [tick]);
  if (!h || h.provider === "canva") return null;
  if (!h.pillow_ready && h.chromium_ok === false)
    return html`<p class="error">محرك التصميم غير جاهز على هذا الجهاز: ${h.arabic_shaping === "missing" ? "حزم العربية ناقصة (شغّل start.bat مرة واحدة)" : "لا يوجد خط عربي"}.</p>`;
  const engine = h.provider === "pillow" || h.chromium_ok === false ? "المحرك المدمج (بدون متصفح)" : h.chromium_ok ? "Chromium" : "تلقائي (Chromium أو المحرك المدمج)";
  return html`<p class="muted">محرك التصميم: ${engine} · صوت الفيديو: ${h.voice ? ({ edge: "مجاني (edge-tts)", azure: "Azure", elevenlabs: "ElevenLabs" }[h.voice.split(":")[0]] || "") + " · " + h.voice.split(":")[1] : "غير مفعّل"} · لقطات الخلفية: ${h.footage || "غير مفعّلة (شغّل set-pixabay.bat)"}</p>`;
}

function useFetch(path, deps = []) {
  const [data, setData] = useState(null);
  const [tick, setTick] = useState(0);
  useEffect(() => { if (!path) { setData(null); return; } let live = true; api(path).then((d) => live && setData(d)).catch(() => {}); return () => { live = false; }; }, [path, tick, ...deps]);
  return [data, () => setTick((t) => t + 1), setData];
}

/* The project whose media library is open (media page + studio); remembered per browser. */
const MEDIA_PROJECT_KEY = "media-project";
const rememberedProject = () => { try { return localStorage.getItem(MEDIA_PROJECT_KEY) || ""; } catch { return ""; } };
const rememberProject = (id) => { try { localStorage.setItem(MEDIA_PROJECT_KEY, id); } catch {} };
const mediaPath = (pid) => (pid ? `/media?project_id=${pid}` : null);

function ProjectPicker({ projects, value, onChange, extra }) {
  return html`<div class="field" style="flex:0 0 260px"><label>المشروع</label>
    <select value=${value} onChange=${(e) => onChange(e.target.value)}>
      ${(projects || []).map((p) => html`<option value=${p.id}>${p.name}</option>`)}
      ${extra}
    </select></div>`;
}

function useMediaProject(projects, fromUrl) {
  const [pid, setPid] = useState(fromUrl || rememberedProject());
  useEffect(() => {
    if (!projects) return;
    if (fromUrl) rememberProject(fromUrl);
    if (fromUrl && fromUrl !== pid) { setPid(fromUrl); return; }
    if (pid !== "unassigned" && !projects.some((p) => p.id === pid) && projects.length) setPid(projects[0].id);
  }, [projects, fromUrl]);
  const choose = (id) => { setPid(id); if (id !== "unassigned") rememberProject(id); };
  return [pid, choose];
}

function useHash() {
  const [hash, setHash] = useState(location.hash || "#/");
  useEffect(() => { const f = () => setHash(location.hash || "#/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return hash.slice(1).split("/").filter(Boolean);
}

const LOC = "ar-SA-u-ca-gregory-nu-latn";
const fmtTime = (s) => new Date(s).toLocaleString(LOC, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const iso = (d) => d.toISOString().slice(0, 10);
const addDays = (d, n) => new Date(d.getTime() + n * 864e5);
const arDate = (s) => new Date(s + "T00:00:00Z").toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

function Badge({ status }) { return html`<span class=${"badge s-" + status}>${STATUS[status] || status}</span>`; }
function Busy({ text }) { return html`<span class="muted"><span class="spin"></span>${text}</span>`; }

/* ---------- Projects ---------- */
function Projects() {
  const [showArchived, setShowArchived] = useState(false);
  const [list, reload] = useFetch(`/projects${showArchived ? "?include_archived=true" : ""}`);
  const [name, setName] = useState("");
  const [deleting, setDeleting] = useState(null);
  const create = async (e) => {
    e.preventDefault();
    const p = await api("/projects", { method: "POST", body: { name } });
    location.hash = `#/p/${p.id}/brand`;
  };
  const restore = async (p) => { try { await api(`/projects/${p.id}/restore`, { method: "POST" }); toastSetter("استُعيد المشروع", true); reload(); } catch {} };
  const active = (list || []).filter((p) => p.status !== "archived"), archived = (list || []).filter((p) => p.status === "archived");
  return html`<h1>المشاريع</h1>
    ${can("edit") && html`<form class="card row" onSubmit=${create}>
      <div class="field"><label>اسم مشروع جديد</label><input required value=${name} onInput=${(e) => setName(e.target.value)} placeholder="مثال: مطاعم المذاق" /></div>
      <button class="primary">إنشاء مشروع</button>
    </form>`}
    ${list === null ? html`<${Busy} text="تحميل..." />` : active.length === 0 ? html`<p class="muted">لا توجد مشاريع نشطة.</p>` : html`
      <div class="grid">${active.map((p) => html`<a class="card" style="text-decoration:none;color:inherit" href=${"#/p/" + p.id}><h2>${p.name}</h2><span class="muted">${p.timezone}</span></a>`)}</div>`}
    ${can("admin") && html`<p><button type="button" class="linkish" onClick=${() => setShowArchived(!showArchived)}>${showArchived ? "إخفاء المشاريع المؤرشفة" : "عرض المشاريع المؤرشفة"}</button></p>
      ${showArchived && html`${archived.length === 0 ? html`<p class="muted">لا توجد مشاريع مؤرشفة.</p>` : html`<div class="grid">${archived.map((p) => html`<div class="card archived">
        <h2>${p.name}</h2><p class="muted">مؤرشف: لا يُنشر له شيء والطيار الآلي متوقف.</p>
        <div class="actions"><button class="primary" onClick=${() => restore(p)}>استعادة</button><button class="danger" onClick=${() => setDeleting(p)}>حذف نهائي</button></div></div>`)}</div>`}`}`}
    ${deleting && html`<${DeleteProject} p=${deleting} onClose=${() => setDeleting(null)} onDone=${() => { setDeleting(null); reload(); }} />`}`;
}

/* Admin: archive (pause, reversible) or delete (everything, permanent) a project. */
function ProjectAdmin({ project }) {
  const [deleting, setDeleting] = useState(false);
  if (!can("admin") || !project) return null;
  const archive = async () => {
    if (!confirm(`أرشفة «${project.name}»؟\n\nيختفي من القائمة، ويتوقف الطيار الآلي، وتُلغى المنشورات المجدولة القادمة. كل البيانات تبقى ويمكن استعادته من «عرض المشاريع المؤرشفة».`)) return;
    try { const r = await api(`/projects/${project.id}/archive`, { method: "POST" }); toastSetter(`أُرشف المشروع${r.cancelled_publications ? ` وأُلغي ${r.cancelled_publications} منشور مجدول` : ""}`, true); location.hash = "#/"; } catch {}
  };
  return html`<div class="actions project-admin"><button onClick=${archive}>أرشفة المشروع</button><button class="danger" onClick=${() => setDeleting(true)}>حذف المشروع نهائيًا</button>
    ${deleting && html`<${DeleteProject} p=${project} onClose=${() => setDeleting(false)} onDone=${() => { location.hash = "#/"; }} />`}</div>`;
}

function DeleteProject({ p, onClose, onDone }) {
  const [sum] = useFetch(`/projects/${p.id}/delete-summary`);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const del = async () => {
    setBusy(true);
    try { await api(`/projects/${p.id}`, { method: "DELETE", body: { confirm_name: typed } }); toastSetter(`حُذف «${p.name}» نهائيًا`, true); onDone(); } catch {} finally { setBusy(false); }
  };
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box">
    <h2 class="error">حذف «${p.name}» نهائيًا</h2>
    <p>سيُحذف المشروع وكل ما يخصه من قاعدة البيانات والملفات، ولا يمكن التراجع:</p>
    ${sum ? html`<ul class="list"><li><span>الحملات</span><b>${sum.campaigns}</b></li><li><span>المنشورات</span><b>${sum.content_items}</b></li>
      <li><span>منشورة على المنصات (تبقى على المنصات نفسها)</span><b>${sum.published}</b></li><li><span>مجدولة (تُلغى)</span><b>${sum.scheduled}</b></li>
      <li><span>صور وتسجيلات في المكتبة</span><b>${sum.media}</b></li><li><span>حسابات مربوطة (تُفصل)</span><b>${sum.connections}</b></li></ul>` : html`<${Busy} text="..." />`}
    <p class="muted">إن كنت تريد إيقافه فقط مع الاحتفاظ بالبيانات، استخدم «أرشفة المشروع» بدلًا من الحذف.</p>
    <div class="field"><label>للتأكيد اكتب اسم المشروع: <b>${p.name}</b></label><input value=${typed} onInput=${(e) => setTyped(e.target.value)} /></div>
    <div class="actions" style="margin-top:12px"><button class="danger primary-danger" disabled=${busy || typed.trim() !== p.name.trim()} onClick=${del}>${busy ? "يحذف..." : "حذف نهائي"}</button><button onClick=${onClose}>إلغاء</button></div>
  </div></div>`;
}

/* ---------- Project shell ---------- */
function Project({ id, tab: rawTab }) {
  const [tab, qs] = (rawTab || "").split("?");
  const query = Object.fromEntries(new URLSearchParams(qs || ""));
  const [project] = useFetch(`/projects/${id}`);
  const [alerts, reloadAlerts] = useFetch(`/projects/${id}/alerts?unread_only=true`);
  useEffect(() => { const t = setInterval(reloadAlerts, 30000); return () => clearInterval(t); }, [reloadAlerts]);
  const tabs = [["autopilot", "الطيار الآلي"], ["voice", "صوتي"], ["campaigns", "الحملات"], ["calendar", "التقويم"], ["publish", "النشر"], ["results", "النتائج"], ["brand", "هوية العلامة"]];
  const cur = tab || "autopilot";
  const readAlert = async (alert) => { await api(`/projects/${id}/alerts/${alert.id}/read`, { method: "POST" }); reloadAlerts(); };
  return html`<h1>${project ? project.name : "..."}</h1>
    ${currentUser && currentUser.role !== "admin" && html`<${RoleNotice} role=${currentUser.role} />`}
    ${project && project.status === "archived" && html`<p class="role-note" style="border-inline-start-color:var(--warn)">هذا المشروع مؤرشف: لا يُنشر له شيء والطيار الآلي متوقف. استعده من قائمة المشاريع ← «عرض المشاريع المؤرشفة».</p>`}
    ${alerts?.length ? html`<div class="global-alert-strip">${alerts.slice(0, 3).map((a) => html`<div><strong>${a.title}</strong><span>${a.reason}</span><button onClick=${() => readAlert(a)}>تمت القراءة</button></div>`)}</div>` : null}
    <div class="tabs">${tabs.map(([k, l]) => html`<button class=${cur === k ? "on" : ""} onClick=${() => (location.hash = `#/p/${id}/${k}`)}>${l}</button>`)}</div>
    ${cur === "autopilot" && html`<${Autopilot} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), PLATFORMS, arDate, can }} />`}
    ${cur === "voice" && html`<${VoiceStudio} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), upload, postBlob, can }} />`}
    ${cur === "campaigns" && html`<${Campaigns} pid=${id} />`}
    ${cur === "calendar" && html`<${Calendar} pid=${id} />`}
    ${cur === "publish" && html`<${Publishing} pid=${id} query=${query} />`}
    ${cur === "results" && html`<${Results} pid=${id} />`}
    ${cur === "brand" && html`<${BrandBrain} pid=${id} /><${ProjectAdmin} project=${project} />`}`;
}

function RoleNotice({ role }) {
  const text = {
    editor: "دورك «كاتب»: تكتب وتعدّل وتولّد التصاميم وترسل للاعتماد. الاعتماد والجدولة والنشر للمراجع أو المدير.",
    reviewer: "دورك «مراجع»: تعدّل وتعتمد وترفض وتجدول وتدير النشر والطيار الآلي. ربط الحسابات والمستخدمون للمدير.",
  }[role];
  return text ? html`<p class="role-note">${text}</p>` : null;
}

/* ---------- Campaigns ---------- */
function Campaigns({ pid }) {
  const [list, reload] = useFetch(`/projects/${pid}/campaigns`);
  const [busy, setBusy] = useState(false);
  const [suggesting, setSuggesting] = useState(false);
  const [f, setF] = useState({ objective: "increase_orders", duration_days: 7, post_count: 5, video_count: 0, platforms: ["instagram"], tone: "", brief: "", start_date: iso(new Date()) });
  const set = (k, v) => setF((o) => ({ ...o, [k]: v }));
  const togglePlat = (p) => set("platforms", f.platforms.includes(p) ? f.platforms.filter((x) => x !== p) : [...f.platforms, p]);
  const suggest = async () => { setSuggesting(true); try { const s = await api(`/projects/${pid}/campaign-suggestion`); setF((old) => ({ ...old, tone: s.tone, brief: s.brief })); toastSetter(`تم اقتراح زاوية جديدة: ${s.angle}`, true); } catch {} finally { setSuggesting(false); } };
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const body = { ...f, duration_days: +f.duration_days, post_count: +f.post_count, video_count: Math.min(+f.video_count || 0, +f.post_count), tone: f.tone || null };
      const key = crypto.randomUUID();
      const job = await api(`/projects/${pid}/campaigns`, { method: "POST", headers: { "X-Async": "true", "Idempotency-Key": key }, body });
      let state = job;
      for (let i = 0; i < 180 && state.status !== "completed" && state.status !== "failed"; i++) {
        await new Promise((resolve) => setTimeout(resolve, 1000));
        state = await api(`/projects/${pid}/campaign-jobs/${job.job_id}`);
      }
      if (state.status !== "completed" || !state.campaign_id) throw new Error(state.error || "انتهت مهلة إنشاء الحملة");
      location.hash = `#/p/${pid}/c/${state.campaign_id}`;
    } catch (err) { toastSetter(err.message || "تعذر إنشاء الحملة", false); } finally { setBusy(false); }
  };
  return html`<form class="card" onSubmit=${submit}>
      <h2>إنشاء حملة</h2>
      <div class="row">
        <div class="field"><label>الهدف</label><select value=${f.objective} onChange=${(e) => set("objective", e.target.value)}>${Object.entries(OBJECTIVES).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select></div>
        <div class="field"><label>المدة (أيام)</label><input type="number" min="1" max="60" value=${f.duration_days} onInput=${(e) => set("duration_days", e.target.value)} /></div>
        <div class="field"><label>عدد المنشورات</label><input type="number" min="1" max="30" value=${f.post_count} onInput=${(e) => set("post_count", e.target.value)} /></div>
        <div class="field"><label>منها فيديو (ريلز)</label><input type="number" min="0" max="30" value=${f.video_count} onInput=${(e) => set("video_count", e.target.value)} /></div>
        <div class="field"><label>تاريخ البداية</label><input type="date" value=${f.start_date} onInput=${(e) => set("start_date", e.target.value)} /></div>
      </div>
      <p><label>المنصات</label><span class="row">${Object.entries(PLATFORMS).map(([k, v]) => html`<label style="display:inline-flex;gap:6px;color:var(--ink)"><input type="checkbox" style="width:auto" checked=${f.platforms.includes(k)} onChange=${() => togglePlat(k)} />${v}</label>`)}</span></p>
      <div class="row">
        <div class="field"><label>النبرة (اختياري)</label><input value=${f.tone} onInput=${(e) => set("tone", e.target.value)} placeholder="ودية" /></div>
      </div>
      <p><label>وصف الحملة</label><textarea value=${f.brief} onInput=${(e) => set("brief", e.target.value)} placeholder="أريد حملة بمناسبة نهاية الأسبوع تستهدف العائلات في الرياض"></textarea></p>
      <p class="muted" style="max-height:none">يقرأ الاقتراح الحملات السابقة لهذا المشروع ويختار زاوية ونبرة لم تُستخدم سابقًا قدر الإمكان.</p>
      <button type="button" disabled=${busy || suggesting} onClick=${suggest}>${suggesting ? "جارٍ البحث عن زاوية غير مكررة..." : "✨ املأ الوصف والنبرة باقتراح جديد"}</button>
      <button class="primary" disabled=${busy || !f.platforms.length}>${busy ? "جارٍ إنشاء الحملة (قد تستغرق دقيقة)..." : "إنشاء الحملة"}</button>
    </form>
    <h2>الحملات السابقة</h2>
    ${list === null ? html`<${Busy} text="تحميل..." />` : list.length === 0 ? html`<p class="muted">لا توجد حملات.</p>` : html`<div class="grid">${list.map((c) => html`
      <a class="card" style="text-decoration:none;color:inherit" href=${`#/p/${pid}/c/${c.id}`}><h2>${c.name}</h2><span class="muted">${OBJECTIVES[c.objective] || c.objective} · ${c.start_date || ""}</span></a>`)}</div>`}`;
}

const toLocalInput = (iso) => { const d = new Date(iso); const z = new Date(d.getTime() - d.getTimezoneOffset() * 6e4); return z.toISOString().slice(0, 16); };

function ScheduleEditor({ pub, onDone }) {
  const [when, setWhen] = useState(toLocalInput(pub.scheduled_at));
  const [busy, setBusy] = useState(false);
  useEffect(() => setWhen(toLocalInput(pub.scheduled_at)), [pub.scheduled_at]);
  const save = async (iso) => { setBusy(true); try { await api(`/publications/${pub.id}/reschedule`, { method: "POST", body: { scheduled_at: iso } }); onDone(); } catch {} finally { setBusy(false); } };
  return html`<div class="row" style="width:100%;align-items:center;gap:6px">
    <input type="datetime-local" style="flex:1;min-width:160px" value=${when} onInput=${(e) => setWhen(e.target.value)} />
    <button disabled=${busy || !when} onClick=${() => save(new Date(when).toISOString())}>حفظ الموعد</button>
    <button class="primary" disabled=${busy} onClick=${() => save(new Date().toISOString())}>انشر الآن</button></div>`;
}

const PREVIEW_MODES = [
  { key: "instagram_feed", platform: "instagram_feed", label: "Instagram Feed", ratio: 4 / 5, source: "1080×1350" },
  { key: "instagram_story", platform: "instagram_story", label: "Instagram Story", ratio: 9 / 16, source: "1080×1920" },
  { key: "facebook", platform: "facebook", label: "Facebook", ratio: 1, source: "1200×1200" },
  { key: "tiktok", platform: "tiktok", label: "TikTok", ratio: 9 / 16, source: "1080×1920" },
  { key: "linkedin", platform: "linkedin", label: "LinkedIn", ratio: 1, source: "1200×1200" },
  { key: "x", platform: "x", label: "X", ratio: 16 / 9, source: "1600×900" },
];

function MultiPlatformPreview({ it, onClose }) {
  const [mode, setMode] = useState("square");
  const current = PREVIEW_MODES.find((x) => x.key === mode) || PREVIEW_MODES[0];
  const sourceRatio = it.design?.template_key === "announcement_story" ? 9 / 16 : 1;
  const cropSeverity = Math.abs(Math.log(current.ratio / sourceRatio));
  const cropWarning = cropSeverity > 0.16;
  const headlineWarning = it.headline.length > (mode === "x" ? 36 : mode.includes("story") || mode === "tiktok" ? 48 : 56);
  const captionLimit = mode === "x" ? 3000 : 2200;
  const captionWarning = it.caption.length > captionLimit;
  const warnings = [
    cropWarning && `سيُعاد قص التصميم من ${sourceRatio === 1 ? "مربع" : "رأسي"} إلى ${current.source}`,
    headlineWarning && "العنوان طويل وقد يقترب من منطقة القص أو يصبح صغيرًا",
    captionWarning && `النص يتجاوز الحد المقترح لهذه المعاينة (${captionLimit} حرف)`,
  ].filter(Boolean);
  const image = `${API}/content-items/${it.id}/design/image?platform=${current.platform}&s=${it.status}&v=${it.design?.rendered_at || ""}`;
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box preview-modal">
    <div class="preview-head"><div><h2>معاينة قبل النشر</h2><p class="muted">تبديل النسبة يكشف القص المتوقع قبل الاعتماد أو الجدولة.</p></div><button onClick=${onClose}>إغلاق</button></div>
    <div class="preview-tabs">${PREVIEW_MODES.map((m) => html`<button class=${m.key === mode ? "primary" : ""} onClick=${() => setMode(m.key)}>${m.label}</button>`)}</div>
    <div class="preview-stage"><div class="preview-frame" style=${{ aspectRatio: String(current.ratio) }}><img src=${image} alt="" /><span class="safe-zone"></span><span class="preview-ratio">${current.source}</span></div></div>
    ${warnings.length ? html`<div class="preview-warnings"><strong>تنبيهات هذه النسبة</strong><ul>${warnings.map((w) => html`<li>${w}</li>`)}</ul></div>` : html`<p class="preview-ok">لا توجد تحذيرات لهذه النسبة.</p>`}
    <div class="preview-meta"><span>القالب: ${TEMPLATE_LABELS[it.design?.template_key] || it.design?.template_key || "افتراضي"}</span><span>العنوان: ${it.headline.length} حرف</span><span>النص: ${it.caption.length} حرف</span></div>
  </div></div>`;
}

/* ---------- Campaign review ---------- */
function ItemCard({ it, pubs, reload, onEdit }) {
  const [busy, setBusy] = useState(false);
  const [platOpen, setPlatOpen] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const act = async (path, opts = { method: "POST" }) => { setBusy(true); try { await api(path, opts); reload(); } catch {} finally { setBusy(false); } };
  const hasImg = ["design_ready", "pending_approval", "approved", "rejected"].includes(it.status);
  const platforms = [it.platform, ...(it.variants || []).map((v) => v.platform)];
  const unscheduled = platforms.filter((pl) => !pubs.some((p) => p.platform === pl));
  const scheduleAllPlatforms = async () => { setBusy(true); try { for (const platform of unscheduled) await api(`/content-items/${it.id}/schedule`, { method: "POST", body: { platform } }); reload(); } catch {} finally { setBusy(false); } };
  return html`<div class="card item">
    ${hasImg && it.media_type === "video" && it.has_video ? html`<video src=${`${API}/content-items/${it.id}/video?s=${it.status}&v=${it.design?.rendered_at || ""}`} poster=${`${API}/content-items/${it.id}/design/image?platform=${it.platform}&s=${it.status}&v=${it.design?.rendered_at || ""}`} controls playsinline preload="none"></video>`
      : hasImg ? html`<img src=${`${API}/content-items/${it.id}/design/image?platform=${it.platform}&s=${it.status}&v=${it.design?.rendered_at || ""}`} alt="" loading="lazy" />`
      : html`<div class="ph">${it.status === "design_pending" ? html`<${Busy} text="جارٍ التصميم..." />` : "لا يوجد تصميم بعد"}</div>`}
    ${hasImg && it.media_type === "video" && !it.has_video && html`<p class="error" style="max-height:none">⚠️ هذا المنشور فيديو والفيديو لم يُولَّد بعد.
      <button disabled=${busy} onClick=${() => act(`/content-items/${it.id}/video`)}>🎬 توليد الفيديو</button></p>`}
    <h3>${it.headline}</h3>
    <p>${it.caption}</p>
    <p class="muted" style="max-height:none">${it.planned_date ? arDate(it.planned_date) : ""} · قالب: ${TEMPLATE_LABELS[it.design?.template_key] || it.design?.template_key || "افتراضي"}</p>
    ${hasImg && !["approved", "archived"].includes(it.status) && html`<${Quality} qa=${it.design?.qa} />`}
    <div class="actions" style="margin-bottom:8px">
      ${platforms.map((pl, i) => html`<span class="badge">${PLATFORMS[pl] || pl}${i === 0 ? " ●" : ""}</span>`)}
      ${!["archived"].includes(it.status) && html`<button disabled=${busy} onClick=${() => setPlatOpen(true)}>المنصات</button>`}
      ${!["approved", "archived"].includes(it.status) && html`<button disabled=${busy} title="بعد التغيير أعد توليد التصميم"
        onClick=${() => act(`/content-items/${it.id}`, { method: "PATCH", body: { media_type: it.media_type === "video" ? "image" : "video" } })}>${it.media_type === "video" ? "تحويل إلى صورة" : "🎬 تحويل إلى فيديو"}</button>`}
    </div>
    <div class="actions">
      <${Badge} status=${it.status} />
      ${hasImg && html`<button onClick=${() => setPreviewOpen(true)}>معاينة المنصات</button>`}
      ${["ai_generated", "draft"].includes(it.status) && html`<button disabled=${busy} onClick=${() => act(`/content-items/${it.id}/design`)}>توليد التصميم</button>`}
      ${it.status === "design_ready" && html`<button class="primary" disabled=${busy} onClick=${() => act(`/content-items/${it.id}/submit`)}>إرسال للموافقة</button>
        <button disabled=${busy} onClick=${() => act(`/content-items/${it.id}/design`)}>إعادة التصميم</button>`}
      ${it.status === "pending_approval" && can("approve") && html`<button class="primary" disabled=${busy} onClick=${() => { const p = approvePath(it.id, it.design?.qa); if (p) act(p); }}>اعتماد</button>
        <button class="danger" disabled=${busy} onClick=${() => act(`/content-items/${it.id}/reject`, { method: "POST", body: { reason: "" } })}>رفض</button>`}
      ${it.status === "rejected" && html`<button disabled=${busy} onClick=${() => act(`/content-items/${it.id}/transition?to=draft`)}>إعادة لمسودة</button>`}
      ${it.status === "approved" && unscheduled.length > 0 && can("approve") && html`<button class="primary" disabled=${busy} onClick=${scheduleAllPlatforms}>جدولة${unscheduled.length > 1 ? ` (${unscheduled.length} منصات)` : ""}</button>`}
      ${!["approved", "archived"].includes(it.status) && html`<button disabled=${busy} onClick=${() => onEdit(it)}>تعديل</button>`}
    </div>
    ${pubs.map((pub) => html`<div style="margin-top:8px"><span class=${"badge p-" + pub.status}>${PLATFORMS[pub.platform]}: ${PSTATUS[pub.status]} · ${fmtTime(pub.scheduled_at)}</span>
      ${can("approve") && ["scheduled", "failed"].includes(pub.status) && html`<${ScheduleEditor} pub=${pub} onDone=${reload} />`}</div>`)}
    ${platOpen && html`<${PlatformsModal} it=${it} locked=${pubs} onClose=${() => setPlatOpen(false)} onChanged=${reload} />`}
    ${previewOpen && html`<${MultiPlatformPreview} it=${it} onClose=${() => setPreviewOpen(false)} />`}
  </div>`;
}

function PlatformsModal({ it, locked, onClose, onChanged }) {
  const [pick, setPick] = useState([]);
  const [ai, setAi] = useState(true);
  const [busy, setBusy] = useState(false);
  const variants = it.variants || [];
  const taken = [it.platform, ...variants.map((v) => v.platform)];
  const available = Object.keys(PLATFORMS).filter((p) => !taken.includes(p));
  const isLocked = (pl) => locked.some((p) => p.platform === pl);
  const add = async () => { setBusy(true); try { await api(`/content-items/${it.id}/variants`, { method: "POST", body: { platforms: pick, use_ai: ai } }); setPick([]); onChanged(); } catch {} finally { setBusy(false); } };
  const saveVar = async (v, caption) => { await api(`/variants/${v.id}`, { method: "PATCH", body: { caption } }); onChanged(); };
  const delVar = async (v) => { await api(`/variants/${v.id}`, { method: "DELETE" }); onChanged(); };
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box">
    <h2>منصات هذا المنشور</h2>
    <p class="muted">التصميم والموافقة واحدان لكل المنصات، والنص يُكيَّف لكل منصة.</p>
    <p><strong>${PLATFORMS[it.platform]}</strong> <span class="muted">(الأصل)</span></p>
    ${variants.map((v) => html`<${VariantRow} key=${v.id} v=${v} locked=${isLocked(v.platform)} onSave=${saveVar} onDelete=${delVar} />`)}
    ${available.length > 0 && html`<hr style="border:0;border-top:1px solid var(--line);margin:14px 0" />
      <label>إضافة منصات</label>
      <div class="row">${available.map((pl) => html`<label style="display:inline-flex;gap:6px;color:var(--ink)"><input type="checkbox" style="width:auto" checked=${pick.includes(pl)} onChange=${() => setPick(pick.includes(pl) ? pick.filter((x) => x !== pl) : [...pick, pl])} />${PLATFORMS[pl]}</label>`)}</div>
      <p><label style="display:inline-flex;gap:6px;color:var(--ink)"><input type="checkbox" style="width:auto" checked=${ai} onChange=${() => setAi(!ai)} />كيّف النص بالذكاء الاصطناعي (وإلا يُنسخ كما هو)</label></p>
      <button class="primary" disabled=${busy || !pick.length} onClick=${add}>${busy ? "جارٍ التكييف..." : "إضافة"}</button>`}
    <p style="margin-top:14px"><button onClick=${onClose}>إغلاق</button></p>
  </div></div>`;
}

function VariantRow({ v, locked, onSave, onDelete }) {
  const [text, setText] = useState(v.caption);
  useEffect(() => setText(v.caption), [v.caption]);
  return html`<div style="margin:10px 0"><strong>${PLATFORMS[v.platform]}</strong>
    <textarea value=${text} disabled=${locked} onInput=${(e) => setText(e.target.value)}></textarea>
    ${locked ? html`<span class="muted">مجدولة أو منشورة، ألغِ النشر أولًا لتعديلها.</span>` : html`<div class="actions"><button disabled=${text === v.caption} onClick=${() => onSave(v, text)}>حفظ النص</button><button class="danger" onClick=${() => onDelete(v)}>حذف</button></div>`}</div>`;
}

function EditModal({ it, pid, onClose, onSaved }) {
  const isVideo = it.media_type === "video";
  const lines = (k) => ((it.design || {})[k] || []).join("\n");
  const [f, setF] = useState({ headline: it.headline, caption: it.caption, cta: it.cta, planned_date: it.planned_date || "", image_media_id: it.design?.fields?.image_media_id || "",
    video_scenes: lines("video_scenes"), video_broll: lines("video_broll"), video_media: [...((it.design || {}).video_media || [])],
    video_stats: [...((it.design || {}).video_stats || [])], video_compare: [...((it.design || {}).video_compare || [])] });
  const [media] = useFetch(mediaPath(pid));
  const save = async (e) => {
    e.preventDefault();
    const split = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 6);
    const body = { ...f, planned_date: f.planned_date || null, image_media_id: f.image_media_id || null, video_scenes: split(f.video_scenes), video_broll: split(f.video_broll) };
    body.video_media = body.video_scenes.map((_, i) => f.video_media[i] || "");
    body.video_stats = body.video_scenes.map((_, i) => f.video_stats[i] || "");
    body.video_compare = body.video_scenes.map((_, i) => f.video_compare[i] || "");
    if (!isVideo) { delete body.video_scenes; delete body.video_broll; delete body.video_media; delete body.video_stats; delete body.video_compare; }
    await api(`/content-items/${it.id}`, { method: "PATCH", body });
    onSaved();
  };
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><form class="box" onSubmit=${save}>
    <h2>تعديل المنشور</h2>
    <p><label>العنوان (حتى 60 حرفًا)</label><input maxlength="60" required value=${f.headline} onInput=${(e) => setF({ ...f, headline: e.target.value })} /></p>
    <p><label>النص</label><textarea value=${f.caption} onInput=${(e) => setF({ ...f, caption: e.target.value })}></textarea></p>
    <p><label>زر الدعوة</label><input maxlength="100" value=${f.cta} onInput=${(e) => setF({ ...f, cta: e.target.value })} /></p>
    <p><label>تاريخ النشر</label><input type="date" value=${f.planned_date} onInput=${(e) => setF({ ...f, planned_date: e.target.value })} /></p>
    ${!isVideo && html`<p><label>الصورة داخل القالب</label><select value=${f.image_media_id} onChange=${(e) => setF({ ...f, image_media_id: e.target.value })}><option value="">بدون صورة</option>${(media || []).filter((m) => m.kind === "image").map((m) => html`<option value=${m.id}>${(m.description || m.filename).slice(0, 60)} · ${m.width}×${m.height}</option>`)}</select><span class="muted">تُستخدم نقطة التركيز المسجلة للصورة عند القص. بعد الحفظ أعد توليد التصميم.</span></p>`}
    ${isVideo && html`<p><label>مشاهد الفيديو (سطر لكل مشهد، حتى 6). ضع *نجمتين* حول الكلمة المهمة</label><textarea rows="4" value=${f.video_scenes} onInput=${(e) => setF({ ...f, video_scenes: e.target.value })}></textarea></p>
      <p><label>لكل مشهد (اختياري): رقم متحرك مثل 5|ساعات توفرها، ومقارنة مثل يدوي|تلقائي${media && media.length ? " ولقطة تطبيق داخل هاتف" : ""}</label>
        ${f.video_scenes.split("\n").filter((x) => x.trim()).slice(0, 6).map((sc, i) => html`<div class="row" style="align-items:center;margin-bottom:6px">
          <span class="muted" style="flex:1;min-width:120px">${i + 1}. ${sc.slice(0, 40)}</span>
          <input style="flex:0 0 170px" value=${f.video_stats[i] || ""} placeholder="رقم|وصف" onInput=${(e) => { const vs = [...f.video_stats]; vs[i] = e.target.value; setF({ ...f, video_stats: vs }); }} />
          <input style="flex:0 0 190px" value=${f.video_compare[i] || ""} placeholder="قبل|بعد" onInput=${(e) => { const vc = [...f.video_compare]; vc[i] = e.target.value; setF({ ...f, video_compare: vc }); }} />
          <${MediaPicker} value=${f.video_media[i]} media=${media} onChange=${(v) => { const vm = [...f.video_media]; vm[i] = v; setF({ ...f, video_media: vm }); }} /></div>`)}</p>
      <p><label>لقطات الخلفية: كلمات بحث إنجليزية (سطر لكل مشهد، مثل: woman typing laptop office)</label><textarea rows="4" dir="ltr" value=${f.video_broll} onInput=${(e) => setF({ ...f, video_broll: e.target.value })}></textarea></p>`}
    <p class="muted">بعد التعديل أعد توليد التصميم ليظهر النص الجديد عليه.</p>
    <div class="actions"><button class="primary">حفظ</button><button type="button" onClick=${onClose}>إلغاء</button></div>
  </form></div>`;
}

function CampaignPage({ pid, cid }) {
  const [c, reloadC] = useFetch(`/projects/${pid}/campaigns/${cid}`);
  const [pubs, reloadP] = useFetch(`/projects/${pid}/publications`);
  const reload = () => { reloadC(); reloadP(); };
  const [time, setTime] = useState("19:00");
  const [edit, setEdit] = useState(null);
  const [busy, setBusy] = useState(false);
  const pending = c && c.items.some((i) => i.status === "design_pending");
  useEffect(() => { if (!pending) return; const t = setInterval(reload, 2500); return () => clearInterval(t); }, [pending]);
  if (!c) return html`<${Busy} text="تحميل..." />`;
  const counts = c.items.reduce((m, i) => ((m[i.status] = (m[i.status] || 0) + 1), m), {});
  const run = async (path) => { setBusy(true); try { await api(path, { method: "POST" }); reload(); } catch {} finally { setBusy(false); } };
  const approveAll = async () => { setBusy(true); try { const r = await api(`/projects/${pid}/campaigns/${cid}/approve-all`, { method: "POST" }); const held = (r.skipped || []).filter((x) => x.reason === "quality").length; toastSetter(`تم اعتماد ${r.approved} وجدولة ${r.auto_scheduled || 0} منشور تلقائيًا${held ? ` · ${held} فيه مشكلة جودة: اعتمده وحده بعد المراجعة` : ""}`, true); reload(); } catch {} finally { setBusy(false); } };
  const needDesign = c.items.filter((i) => ["ai_generated", "draft"].includes(i.status)).length;
  const redesignable = c.items.filter((i) => ["ai_generated", "draft", "design_ready"].includes(i.status)).length;
  const pubsOf = (id) => (pubs || []).filter((p) => p.content_item_id === id && p.status !== "cancelled");
  const toSchedule = c.items.filter((i) => i.status === "approved" && [i.platform, ...(i.variants || []).map((v) => v.platform)].some((pl) => !pubsOf(i.id).some((p) => p.platform === pl))).length;
  const scheduleAll = async () => { setBusy(true); try { const r = await api(`/projects/${pid}/campaigns/${cid}/schedule-all`, { method: "POST", body: { time } }); if (r.skipped.length) toastSetter(`تعذّرت جدولة ${r.skipped.length} منشور`); reload(); } catch {} finally { setBusy(false); } };
  const redesignAll = async () => { setBusy(true); try { const r = await api(`/projects/${pid}/campaigns/${cid}/redesigns`, { method: "POST" }); if (r.skipped?.length) toastSetter(`تم تجاوز ${r.skipped.length} منشور معتمد أو منشور`, false); toastSetter(`تمت جدولة إعادة توليد ${r.queued} تصميم`, true); reload(); } catch {} finally { setBusy(false); } };
  const reviewable = c.items.filter((i) => ["design_ready", "pending_approval"].includes(i.status)).length;
  return html`<p><a href=${`#/p/${pid}/campaigns`}>← الحملات</a></p>
    <h1>${c.name}</h1>
    <div class="card"><p>${c.strategy}</p>
      <p class="muted">${Object.entries(counts).map(([k, v]) => `${STATUS[k]}: ${v}`).join(" · ")}</p>
      <${DesignEngine} tick=${pending} />
      <div class="actions">
        <button disabled=${busy || !needDesign} onClick=${() => run(`/projects/${pid}/campaigns/${cid}/designs`)}>توليد كل التصاميم (${needDesign})</button>
        <button disabled=${busy || !redesignable} onClick=${redesignAll}>إعادة توليد كل المنصات (${redesignable})</button>
        ${can("approve") && html`<button class="primary" disabled=${busy || !reviewable} onClick=${approveAll}>اعتماد وجدولة الكل (${reviewable})</button>`}
        <span class="row" style="gap:6px;align-items:center"><input type="time" style="width:auto" value=${time} onInput=${(e) => setTime(e.target.value)} />
          <button class="primary" disabled=${busy || !toSchedule} onClick=${scheduleAll}>جدولة المعتمد (${toSchedule})</button></span>
        <button onClick=${() => (location.hash = `#/p/${pid}/calendar`)}>عرض في التقويم</button>
      </div></div>
    <div class="grid">${c.items.map((it) => html`<${ItemCard} key=${it.id} it=${it} pubs=${pubsOf(it.id)} reload=${reload} onEdit=${setEdit} />`)}</div>
    ${edit && html`<${EditModal} it=${edit} pid=${pid} onClose=${() => setEdit(null)} onSaved=${() => { setEdit(null); reload(); }} />`}`;
}

/* ---------- Calendar ---------- */
function Calendar({ pid }) {
  const [mode, setMode] = useState("month");
  const [anchor, setAnchor] = useState(() => { const d = new Date(); return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); });
  // weeks start on Saturday (Gulf convention)
  const weekStart = (d) => addDays(d, -((d.getUTCDay() + 1) % 7));
  let first, last;
  if (mode === "month") {
    const m1 = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), 1));
    const m2 = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() + 1, 0));
    first = weekStart(m1); last = addDays(weekStart(m2), 6);
  } else { first = weekStart(anchor); last = addDays(first, 6); }
  const [items, reload] = useFetch(`/projects/${pid}/calendar?start=${iso(first)}&end=${iso(last)}`);
  const [pubs] = useFetch(`/projects/${pid}/publications`);
  const pubOf = (id) => { const l = (pubs || []).filter((p) => p.content_item_id === id && p.status !== "cancelled"); return l.find((p) => p.status === "published") || l[0]; };
  const [sel, setSel] = useState(null);
  const days = []; for (let d = first; d <= last; d = addDays(d, 1)) days.push(d);
  const byDay = {}; (items || []).forEach((i) => (byDay[i.planned_date] = [...(byDay[i.planned_date] || []), i]));
  const nav = (n) => setAnchor(mode === "month" ? new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() + n, 1)) : addDays(anchor, 7 * n));
  const title = anchor.toLocaleDateString(LOC, { month: "long", year: "numeric", timeZone: "UTC" });
  const names = days.slice(0, 7).map((d) => d.toLocaleDateString(LOC, { weekday: "short", timeZone: "UTC" }));
  const today = iso(new Date());
  return html`<div class="card row" style="align-items:center">
      <button onClick=${() => nav(1)}>→</button><strong style="min-width:150px;text-align:center">${title}</strong><button onClick=${() => nav(-1)}>←</button>
      <span class="sp" style="flex:1"></span>
      <button class=${mode === "month" ? "primary" : ""} onClick=${() => setMode("month")}>شهري</button>
      <button class=${mode === "week" ? "primary" : ""} onClick=${() => setMode("week")}>أسبوعي</button>
    </div>
    <div class="cal">${names.map((n) => html`<div class="h">${n}</div>`)}
      ${days.map((d) => { const k = iso(d); const out = mode === "month" && d.getUTCMonth() !== anchor.getUTCMonth();
        return html`<div class=${"day" + (out ? " out" : "") + (k === today ? " today" : "")} style=${mode === "week" ? "min-height:220px" : ""}>
          <div class="n">${d.getUTCDate()}</div>
          ${(byDay[k] || []).map((i) => { const pb = pubOf(i.id); return html`<button class=${"chip " + (pb ? "p-" + pb.status : "s-" + i.status)} title=${i.campaign_name} onClick=${() => setSel(i)}>${pb && pb.status === "published" ? "✓ " : pb ? "⏰ " : ""}${i.headline}</button>`; })}</div>`; })}
    </div>
    ${items && items.length === 0 && html`<p class="muted">لا يوجد محتوى مجدول في هذه الفترة.</p>`}
    ${sel && html`<${CalendarDetail} it=${sel} onClose=${() => setSel(null)} onChanged=${() => { setSel(null); reload(); }} />`}`;
}

function CalendarDetail({ it, onClose, onChanged }) {
  const [hist] = useFetch(`/content-items/${it.id}/history`);
  const hasImg = ["design_ready", "pending_approval", "approved", "rejected"].includes(it.status);
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box item">
    ${hasImg && html`<img src=${`${API}/content-items/${it.id}/design/image?platform=${it.platform}&s=${it.status}&v=${it.design?.rendered_at || ""}`} alt="" />`}
    <h3>${it.headline}</h3><p style="max-height:none">${it.caption}</p>
    <p class="muted" style="max-height:none">${it.campaign_name} · ${PLATFORMS[it.platform]} · ${arDate(it.planned_date)}</p>
    <${Badge} status=${it.status} />
    ${hist && html`<ul class="list muted">${hist.map((x) => html`<li><span>${STATUS[x.from]} ← ${STATUS[x.to]}</span><span>${new Date(x.at).toLocaleString(LOC)}</span></li>`)}</ul>`}
    <div class="actions" style="margin-top:12px">
      <button onClick=${onClose}>إغلاق</button></div>
  </div></div>`;
}


/* ---------- Publishing ---------- */
function Connections({ pid, query }) {
  const [conns, reload] = useFetch(`/projects/${pid}/social-connections`);
  const [status] = useFetch("/meta/status");
  const [li] = useFetch("/linkedin/status");
  const [pages, setPages] = useState(null);
  const [orgs, setOrgs] = useState(null);
  useEffect(() => {
    if (query.meta_error) toastSetter("تعذّر الربط: " + query.meta_error);
    if (query.li_error) toastSetter("تعذّر ربط لينكدإن: " + query.li_error);
    if (query.pick_li) api(`/linkedin/pending/${query.pick_li}`).then(setOrgs).catch(() => {});
    if (query.connected) { toastSetter("تم ربط الحساب", true); reload(); }
    if (query.pick) api(`/meta/pending/${query.pick}`).then(setPages).catch(() => {});
  }, [query.meta_error, query.li_error, query.pick_li, query.connected, query.pick]);
  const choose = async (page_id) => { await api("/meta/select", { method: "POST", body: { pending_id: query.pick, page_id } }); setPages(null); location.hash = `#/p/${pid}/publish`; reload(); };
  const chooseOrg = async (org_id) => { await api("/linkedin/select", { method: "POST", body: { pending_id: query.pick_li, org_id } }); setOrgs(null); location.hash = `#/p/${pid}/publish`; reload(); };
  const label = { facebook: "فيسبوك (صفحة)", instagram: "إنستغرام", linkedin: "لينكدإن (صفحة شركة)" };
  const byPlat = Object.fromEntries((conns || []).map((c) => [c.platform, c]));
  return html`<div class="card"><h2>ربط الحسابات</h2>
    ${status && !status.configured && html`<p class="muted">لم يُضبط تطبيق Meta بعد. أضف META_APP_ID و META_APP_SECRET في ملف .env (الدليل: docs/meta-setup-ar.md) ثم أعد تشغيل الخادم.</p>`}
    <ul class="list">${["facebook", "instagram", "linkedin"].map((pl) => { const c = byPlat[pl]; return html`<li><span>${label[pl]}: ${c ? html`<strong>${c.account_name}</strong> ${c.status === "expired" ? html`<span class="badge s-rejected">يحتاج إعادة ربط</span> <span class="muted" style="font-size:13px">${c.last_error || ""}</span>` : html`<span class="badge s-approved">متصل</span>${c.platform === "linkedin" && c.expires_at ? html` <span class="muted" style="font-size:13px">ينتهي ${new Date(c.expires_at).toLocaleDateString(LOC)}</span>` : ""}`}` : html`<span class="muted">غير متصل (النشر يدوي)</span>`}</span>
      ${c && html`<button class="danger" onClick=${async () => { await api(`/projects/${pid}/social-connections/${c.id}`, { method: "DELETE" }); reload(); }}>فصل</button>`}</li>`; })}</ul>
    ${byPlat.facebook && !byPlat.instagram && html`<p class="muted">إنستغرام غير متصل: تأكد أن لحساب إنستغرام (احترافي) ربطًا بصفحة فيسبوك، وأن صلاحيات إنستغرام مضافة في META_SCOPES، ثم أعد الربط.</p>`}
    ${status && status.configured && html`<p><a href=${`${API}/meta/connect?project_id=${pid}`}><button class="primary" type="button">${conns && conns.length ? "إعادة الربط بحساب Meta" : "ربط فيسبوك وإنستغرام"}</button></a></p>
      ${!status.public_base_url_set ? html`<p class="muted">إنستغرام ينشر تلقائيًا عبر صفحة فيسبوك المرتبطة (تُرفع الصورة مؤقتًا كصورة غير منشورة ثم تُحذف).</p>`
        : html`<p><button type="button" onClick=${async () => { const r = await api("/meta/check-public-url"); toastSetter(r.ok ? "الرابط العام يعمل" : "الرابط العام غير متاح: " + r.detail, r.ok); }}>فحص الرابط العام</button></p>`}`}
    ${li && !li.configured && html`<p class="muted">لينكدإن: أضف LINKEDIN_CLIENT_ID و LINKEDIN_CLIENT_SECRET في .env (الدليل: docs/linkedin-setup-ar.md).</p>`}
    ${li && li.configured && html`<p><a href=${`${API}/linkedin/connect?project_id=${pid}`}><button class="primary" type="button">${byPlat.linkedin ? "إعادة ربط لينكدإن" : "ربط صفحة لينكدإن"}</button></a></p>`}
    ${orgs && html`<div class="modal"><div class="box"><h2>اختر صفحة الشركة</h2>
      ${orgs.map((o) => html`<p><button style="width:100%;text-align:start" onClick=${() => chooseOrg(o.id)}>${o.name}</button></p>`)}</div></div>`}
    ${pages && html`<div class="modal"><div class="box"><h2>اختر الصفحة</h2>
      ${pages.map((p) => html`<p><button style="width:100%;text-align:start" onClick=${() => choose(p.id)}>${p.name}${p.instagram ? ` — إنستغرام: @${p.instagram}` : " — لا يوجد إنستغرام مرتبط"}</button></p>`)}</div></div>`}
  </div>`;
}


function PubCard({ p, reload }) {
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");
  const act = async (path, body) => { setBusy(true); try { await api(path, { method: "POST", body: body || {} }); reload(); } catch {} finally { setBusy(false); } };
  const copy = async () => { try { await navigator.clipboard.writeText(p.caption); toastSetter("تم نسخ النص", true); } catch { toastSetter("تعذّر النسخ، انسخ النص يدويًا"); } };
  return html`<div class="card item">
    <div class="actions" style="justify-content:space-between"><strong>${PLATFORMS[p.platform] || p.platform}</strong><span class=${"badge p-" + p.status}>${PSTATUS[p.status]}</span></div>
    <p class="muted" style="max-height:none">${fmtTime(p.scheduled_at)} · ${p.campaign_name}</p>
    ${p.media_type === "video" && !p.has_video && p.status !== "published" && html`<p class="error" style="max-height:none">⚠️ الفيديو لم يُولَّد بعد.
      <button disabled=${busy} onClick=${() => act(`/content-items/${p.content_item_id}/video`)}>🎬 توليد الفيديو</button> ثم «إعادة المحاولة».</p>`}
    ${["awaiting_manual", "scheduled", "needs_check", "published", "failed"].includes(p.status) && (p.media_type === "video" && p.has_video
      ? html`<video src=${`${API}/content-items/${p.content_item_id}/video`} poster=${`${API}/content-items/${p.content_item_id}/design/image?platform=${p.platform}`} controls playsinline preload="none"></video>`
      : html`<img src=${`${API}/content-items/${p.content_item_id}/design/image?platform=${p.platform}`} alt="" loading="lazy" onError=${(e) => (e.target.style.display = "none")} />`)}
    <h3>${p.headline}</h3><p style="max-height:none;color:var(--ink)">${p.caption}</p>
    ${p.last_error && html`<p style="color:var(--bad);max-height:none">${p.last_error}</p>`}
    ${p.checks && html`<${Checks} c=${p.checks} />`}
    ${p.attempts > 0 && html`<${Attempts} pid=${p.id} />`}
    <div class="actions">
      ${p.status === "needs_check" && can("approve") && html`<button class="primary" disabled=${busy} onClick=${() => act(`/publications/${p.id}/confirm-retry`)}>تحققت: أعد النشر</button>
        <button class="danger" disabled=${busy} onClick=${() => act(`/publications/${p.id}/cancel`)}>إلغاء آمن</button>`}
      ${p.status === "awaiting_manual" && html`<button onClick=${copy}>نسخ النص</button>
        ${p.media_type === "video" ? html`<a href=${`${API}/content-items/${p.content_item_id}/video`} download=${`reel-${p.id.slice(0, 8)}.mp4`}><button type="button">تنزيل الفيديو</button></a>`
          : html`<a href=${`${API}/content-items/${p.content_item_id}/design/image`} download=${`post-${p.id.slice(0, 8)}.png`}><button type="button">تنزيل الصورة</button></a>`}
        <input style="flex:1;min-width:140px" placeholder="رابط المنشور (اختياري)" value=${url} onInput=${(e) => setUrl(e.target.value)} />
        ${can("approve") && html`<button class="primary" disabled=${busy} onClick=${() => act(`/publications/${p.id}/mark-published`, { url: url || null })}>تم النشر</button>`}`}
      ${p.status === "needs_check" && html`<button onClick=${copy}>نسخ النص</button>`}
      ${p.status === "published" && p.external_url && html`<a href=${p.external_url} target="_blank" rel="noopener">فتح المنشور</a>`}
      ${can("approve") && ["scheduled", "failed"].includes(p.status) && html`<${ScheduleEditor} pub=${p} onDone=${reload} />`}
      ${p.status === "failed" && can("approve") && html`<button disabled=${busy} onClick=${() => act(`/publications/${p.id}/retry`)}>إعادة المحاولة</button>`}
      ${["scheduled", "awaiting_manual", "failed"].includes(p.status) && can("approve") && html`<button class="danger" disabled=${busy} onClick=${() => act(`/publications/${p.id}/cancel`)}>إلغاء</button>`}
    </div></div>`;
}

function Publishing({ pid, query }) {
  const [list, reload] = useFetch(`/projects/${pid}/publications`);
  useEffect(() => { const t = setInterval(reload, 10000); return () => clearInterval(t); }, []);
  if (!list) return html`<${Busy} text="تحميل..." />`;
  const groups = [["needs_check", "يحتاج تحققًا قبل الإعادة"], ["awaiting_manual", "بانتظار النشر اليدوي"], ["failed", "فشل"], ["scheduled", "مجدول"], ["published", "تم النشر"]];
  return html`${can("admin") ? html`<${Connections} pid=${pid} query=${query || {}} />` : html`<p class="muted">ربط حسابات المنصات وفصلها من صلاحيات المدير.</p>`}
    <p class="muted">المنصات المتصلة تُنشر تلقائيًا في الموعد. غيرها يُجهَّز لتنشره يدويًا بنسخ النص وتنزيل الصورة.</p>
    ${list.filter((p) => p.status !== "cancelled").length === 0 && html`<p class="muted">لا توجد منشورات مجدولة. اعتمد المنشورات في صفحة الحملة ثم اضغط "جدولة المعتمد".</p>`}
    ${groups.map(([st, label]) => { const rows = list.filter((p) => p.status === st); return rows.length ? html`<h2>${label} (${rows.length})</h2><div class="grid">${rows.map((p) => html`<${PubCard} key=${p.id} p=${p} reload=${reload} />`)}</div>` : null; })}`;
}

/* Pre-flight result of one platform: will it publish? */
function Checks({ c }) {
  if (!c.errors.length && !c.warnings.length) return html`<p class="check ok">✓ جاهز للنشر ${c.mode === "auto" ? "تلقائيًا" : ""}</p>`;
  return html`<div class="check">${c.errors.map((e) => html`<p class="bad">✗ ${e}</p>`)}${c.warnings.map((w) => html`<p class="warn">⚠ ${w}</p>`)}</div>`;
}

function Attempts({ pid }) {
  const [open, setOpen] = useState(false);
  const [rows] = useFetch(open ? `/publications/${pid}/attempts` : null);
  return html`<div><button type="button" class="linkish" onClick=${() => setOpen(!open)}>${open ? "إخفاء" : "سجل المحاولات"}</button>
    ${open && rows && html`<ul class="list" style="font-size:13px">${rows.map((a) => html`<li><span>#${a.attempt} · ${fmtTime(a.started_at)} · ${{ published: "نُشر", failed: "فشل", awaiting_manual: "للنشر اليدوي", started: "بدأ" }[a.status] || a.status}</span><span class="muted" style="max-width:60%">${a.error || ""}</span></li>`)}</ul>`}</div>`;
}

/* ---------- Brand Brain ---------- */
function BrandBrain({ pid }) {
  const [bb, reload] = useFetch(`/projects/${pid}/brand-brain`);
  const [brand, setBrand] = useState(null);
  const [aud, setAud] = useState(null);
  const [prod, setProd] = useState({ name: "", price: "", description: "", features: "" });
  const [rule, setRule] = useState({ kind: "forbidden_word", text: "" });
  const [media] = useFetch(mediaPath(pid));
  useEffect(() => { if (bb) { setBrand(bb.brand || { name: "", description: "", mission: "", tone: "", language: "ar", dialect: "", primary_color: "#0F766E", secondary_color: "#F59E0B", logo_position: "top_right" }); setAud(bb.audience || { demographics: "", interests: [], pain_points: [], goals: [] }); } }, [bb && bb.products.length, bb && bb.rules.length, bb === null]);
  if (!bb || !brand || !aud) return html`<${Busy} text="تحميل..." />`;
  const split = (s) => s.split(/[،,\n]/).map((x) => x.trim()).filter(Boolean);
  const saveBrand = async (e) => { e.preventDefault(); await api(`/projects/${pid}/brand`, { method: "PUT", body: brand }); await api(`/projects/${pid}/audience`, { method: "PUT", body: aud }); reload(); };
  const addProd = async (e) => { e.preventDefault(); await api(`/projects/${pid}/products`, { method: "POST", body: { ...prod, features: split(prod.features) } }); setProd({ name: "", price: "", description: "", features: "" }); reload(); };
  const addRule = async (e) => { e.preventDefault(); await api(`/projects/${pid}/rules`, { method: "POST", body: rule }); setRule({ ...rule, text: "" }); reload(); };
  const B = (k, v) => setBrand({ ...brand, [k]: v });
  const A = (k, v) => setAud({ ...aud, [k]: v });
  return html`<form class="card" onSubmit=${saveBrand}>
      <h2>العلامة والجمهور</h2>
      <div class="row">
        <div class="field"><label>اسم العلامة</label><input required value=${brand.name} onInput=${(e) => B("name", e.target.value)} /></div>
        <div class="field"><label>النبرة</label><input value=${brand.tone} onInput=${(e) => B("tone", e.target.value)} placeholder="ودية، رسمية..." /></div>
        <div class="field"><label>اللهجة</label><input value=${brand.dialect} onInput=${(e) => B("dialect", e.target.value)} placeholder="خليجي، فصحى مبسطة" /></div>
        <div class="field" style="max-width:120px"><label>اللون الأساسي</label><input type="color" value=${brand.primary_color} onInput=${(e) => B("primary_color", e.target.value)} /></div>
        <div class="field" style="max-width:120px"><label>اللون الثانوي</label><input type="color" value=${brand.secondary_color} onInput=${(e) => B("secondary_color", e.target.value)} /></div>
        <${LogoPicker} pid=${pid} value=${brand.logo_media_id} media=${media} onChange=${(v) => B("logo_media_id", v)} />
        <${LogoPicker} pid=${pid} light label="الشعار الأبيض (للخلفيات الداكنة)" value=${brand.logo_light_media_id} media=${media} onChange=${(v) => B("logo_light_media_id", v)} />
        <div class="field" style="flex:0 0 180px"><label>موضع الشعار في المنشور</label><select value=${brand.logo_position || "top_right"} onChange=${(e) => B("logo_position", e.target.value)}>
          <option value="top_right">أعلى اليمين</option><option value="top_left">أعلى اليسار</option><option value="bottom_right">أسفل اليمين</option><option value="bottom_left">أسفل اليسار</option></select></div>
        <div class="field" style="flex:0 0 180px"><label>الموقع (للبطاقة الختامية)</label><input dir="ltr" value=${brand.website || ""} onInput=${(e) => B("website", e.target.value)} placeholder="maeen.app" /></div>
        <div class="field" style="flex:0 0 200px"><label>العرض (اختياري)</label><input value=${brand.offer || ""} onInput=${(e) => B("offer", e.target.value)} placeholder="جرّب مجانًا 7 أيام" /></div>
        <div class="field" style="flex:0 0 200px"><label>شكل الفيديو</label><select value=${brand.video_style || "auto"} onChange=${(e) => B("video_style", e.target.value)}>
          <option value="auto">متنوّع فاتح (موصى به)</option><option value="clean">أبيض نظيف</option><option value="cream">كريمي دافئ</option>
          <option value="tint">لون العلامة الفاتح</option><option value="sun">اللون الثانوي</option><option value="corporate">رسمي</option>
          <option value="modern">داكن متدرّج (القديم)</option><option value="calm">داكن هادئ</option><option value="energetic">داكن حماسي</option></select></div>
        <div class="field" style="flex:0 0 200px"><label>صوت الفيديو</label><select value=${brand.video_voice || "auto"} onChange=${(e) => B("video_voice", e.target.value)}>
          <option value="auto">تعليق صوتي آلي + موسيقى</option><option value="mine">صوتي أنا (أسجّل السطور من «صوتي»)</option><option value="clone">صوتي (توليد تلقائي من غير تسجيل)</option><option value="off">موسيقى + نص فقط (بدون تعليق)</option></select></div>
      </div>
      <p><label>وصف النشاط</label><textarea value=${brand.description} onInput=${(e) => B("description", e.target.value)}></textarea></p>
      <p><label>الرسالة</label><input value=${brand.mission} onInput=${(e) => B("mission", e.target.value)} /></p>
      <p><label>الجمهور المستهدف</label><input value=${aud.demographics} onInput=${(e) => A("demographics", e.target.value)} placeholder="عائلات في الرياض" /></p>
      <div class="row">
        <div class="field"><label>الاهتمامات (افصل بفاصلة)</label><input value=${aud.interests.join("، ")} onInput=${(e) => A("interests", split(e.target.value))} /></div>
        <div class="field"><label>نقاط الألم</label><input value=${aud.pain_points.join("، ")} onInput=${(e) => A("pain_points", split(e.target.value))} /></div>
        <div class="field"><label>الأهداف</label><input value=${aud.goals.join("، ")} onInput=${(e) => A("goals", split(e.target.value))} /></div>
      </div>
      <p><button class="primary">حفظ</button></p>
    </form>
    <div class="card"><h2>المنتجات والخدمات</h2>
      <ul class="list">${bb.products.map((p) => html`<li><span>${p.name} <span class="muted">${p.price}</span></span><button class="danger" onClick=${async () => { await api(`/projects/${pid}/products/${p.id}`, { method: "DELETE" }); reload(); }}>حذف</button></li>`)}</ul>
      <form class="row" style="margin-top:12px" onSubmit=${addProd}>
        <div class="field"><label>الاسم</label><input required value=${prod.name} onInput=${(e) => setProd({ ...prod, name: e.target.value })} /></div>
        <div class="field"><label>السعر</label><input value=${prod.price} onInput=${(e) => setProd({ ...prod, price: e.target.value })} placeholder="49 ريال" /></div>
        <div class="field"><label>الوصف</label><input value=${prod.description} onInput=${(e) => setProd({ ...prod, description: e.target.value })} /></div>
        <button class="primary">إضافة</button>
      </form></div>
    <div class="card"><h2>قواعد العلامة</h2>
      <ul class="list">${bb.rules.map((r) => html`<li><span>${{ forbidden_word: "كلمة ممنوعة", must_do: "يجب", must_not: "يمنع" }[r.kind]}: ${r.text}</span><button class="danger" onClick=${async () => { await api(`/projects/${pid}/rules/${r.id}`, { method: "DELETE" }); reload(); }}>حذف</button></li>`)}</ul>
      <form class="row" style="margin-top:12px" onSubmit=${addRule}>
        <div class="field" style="max-width:180px"><label>النوع</label><select value=${rule.kind} onChange=${(e) => setRule({ ...rule, kind: e.target.value })}><option value="forbidden_word">كلمة ممنوعة</option><option value="must_do">يجب</option><option value="must_not">يمنع</option></select></div>
        <div class="field"><label>النص</label><input required value=${rule.text} onInput=${(e) => setRule({ ...rule, text: e.target.value })} /></div>
        <button class="primary">إضافة</button>
      </form></div>`;
}

/* ---------- Media library: screenshots & screen recordings of your own app, shown inside a phone in videos ---------- */
function MediaPicker({ value, onChange, media: all }) {
  const media = (all || []).filter((m) => m.kind !== "audio");
  if (!media.length) return null;
  const cur = media.find((m) => m.id === value);
  return html`<div class="field" style="flex:0 0 220px"><div class="row" style="gap:6px;align-items:center;flex-wrap:nowrap">
    ${cur && html`<img src=${`${API}/media/${cur.id}/poster`} alt="" style="width:34px;height:52px;object-fit:cover;border-radius:6px;border:1px solid var(--line)" />`}
    <select value=${value || ""} onChange=${(e) => onChange(e.target.value)} title="لقطة من التطبيق تظهر داخل هاتف في هذا المشهد">
      <option value="">📱 بدون لقطة تطبيق</option>
      ${media.map((m) => html`<option value=${m.id}>${m.kind === "video" ? "🎬" : "🖼️"} ${(m.description || m.filename).slice(0, 40)}</option>`)}
    </select></div></div>`;
}

function LogoPicker({ value, onChange, media, pid, label, light }) {
  const images = (media || []).filter((m) => m.kind === "image");
  return html`<div class="field" style="flex:0 0 240px"><label>${label || "الشعار"} (من <a href=${pid ? `#/media?p=${pid}` : "#/media"}>وسائط المشروع</a>)</label>
    <div class="row" style="gap:6px;align-items:center;flex-wrap:nowrap">
      ${value && html`<img src=${`${API}/media/${value}/poster`} alt="" style=${`height:38px;max-width:90px;object-fit:contain;border-radius:6px;background:${light ? "#0F2E2A" : "#0002"}`} />`}
      <select value=${value || ""} onChange=${(e) => onChange(e.target.value || null)}>
        <option value="">${light ? "تلقائي (يُكتشف من الوسائط)" : "بدون شعار"}</option>
        ${images.map((m) => html`<option value=${m.id}>${(m.description || m.filename).slice(0, 40)}</option>`)}
      </select></div></div>`;
}

function MediaLibraryPage({ fromUrl }) {
  const [projects] = useFetch("/projects");
  const [pid, setPid] = useMediaProject(projects, fromUrl);
  const unassignedView = pid === "unassigned";
  const [loose, reloadLoose] = useFetch("/media?unassigned=true");
  const [items, reloadItems] = useFetch(unassignedView ? "/media?unassigned=true" : mediaPath(projects && pid ? pid : null));
  const reload = () => { reloadItems(); reloadLoose(); };
  useEffect(() => { if (unassignedView && loose && loose.length === 0 && projects?.length) setPid(rememberedProject() || projects[0].id); }, [loose]);
  const moveTo = async (m, target) => {
    if (!target) return;
    await api(`/media/${m.id}`, { method: "PATCH", body: { project_id: target, move_project: true } });
    toastSetter("نُقلت إلى المشروع", true); reload();
  };
  const [desc, setDesc] = useState("");
  const [busy, setBusy] = useState(false);
  const [focusSaving, setFocusSaving] = useState("");
  const upload = async (e) => {
    e.preventDefault();
    const files = [...e.target.files.files];
    if (!files.length) return;
    setBusy(true);
    try {
      for (const f of files) {
        const fd = new FormData();
        fd.append("file", f);
        fd.append("description", desc);
        if (!unassignedView) fd.append("project_id", pid);
        const res = await fetch(`${API}/media`, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrfToken } });
        if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(`${f.name}: ${d}`); }
      }
      setDesc(""); e.target.reset(); reload();
    } finally { setBusy(false); }
  };
  const setFocus = async (m, e) => {
    const r = e.currentTarget.getBoundingClientRect();
    const focus = [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))];
    setFocusSaving(m.id);
    try { await api(`/media/${m.id}`, { method: "PATCH", body: { focus } }); reload(); } finally { setFocusSaving(""); }
  };
  const clearFocus = async (m) => { await api(`/media/${m.id}`, { method: "PATCH", body: { clear_focus: true } }); reload(); };
  const save = async (m, description) => { if (description !== m.description) { await api(`/media/${m.id}`, { method: "PATCH", body: { description } }); reload(); } };
  const del = async (m) => { if (confirm("حذف هذه اللقطة من المكتبة؟")) { await api(`/media/${m.id}`, { method: "DELETE" }); reload(); } };
  const projectName = (projects || []).find((p) => p.id === pid)?.name || "";
  if (projects && projects.length === 0) return html`<h1>مكتبة الوسائط</h1><p class="muted">أنشئ مشروعًا أولًا من <a href="#/">المشاريع</a>؛ لكل مشروع مكتبة وسائط خاصة به.</p>`;
  return html`<h1>مكتبة الوسائط</h1>
    <div class="card"><div class="row" style="align-items:end">
      <${ProjectPicker} projects=${projects} value=${pid} onChange=${setPid}
        extra=${loose && loose.length ? html`<option value="unassigned">⚠️ غير مُسنَدة لمشروع (${loose.length})</option>` : null} />
      <p class="muted" style="flex:1;margin:0">لكل مشروع مكتبته الخاصة: الحملات والتصاميم والفيديوهات لا ترى إلا وسائط مشروعها، فلا تظهر لقطات أو شعار علامة في منشورات علامة أخرى.</p>
    </div>
    ${loose && loose.length > 0 && !unassignedView && html`<p class="error" style="margin:10px 0 0">يوجد ${loose.length} ملف غير مُسنَد لأي مشروع، ولن يُستخدم في أي حملة حتى تنقله.
      <a href="#" onClick=${(e) => { e.preventDefault(); setPid("unassigned"); }}>عرضها وتوزيعها</a></p>`}
    </div>
    ${unassignedView ? html`<p class="muted">هذه الملفات رُفعت قبل فصل المكتبات ولم يُعرف مشروعها بيقين. اختر لكل ملف مشروعه من القائمة أسفله.</p>` : html`
    <form class="card" onSubmit=${upload}>
      <h2>أضف لقطات من تطبيقك</h2>
      <p class="muted">ارفع صور شاشات (PNG/JPG) أو تسجيلات شاشة (MP4/MOV) من تطبيقك أو منتجك. تظهر داخل إطار هاتف متحرك في الفيديوهات،
        ويختار Claude لكل مشهد اللقطة المناسبة حسب <strong>الوصف</strong>، فاكتب ما يظهر في كل شاشة بوضوح وبوصف مختلف لكل لقطة
        (مثل: «شاشة رفع التسجيل»، «جدول المستندات المكتملة»، «لوحة الإحصاءات»). اللقطات العريضة (من الكمبيوتر) تظهر في نافذة متصفح،
        والطولية (من الجوال) داخل هاتف. ويمكنك رفع <strong>موسيقى</strong> (MP3/M4A/WAV) لتُستخدم خلفية للفيديوهات، مثلًا من Pixabay Music.</p>
      <div class="row">
        <div class="field"><label>الملفات (يمكن اختيار أكثر من ملف)</label><input name="files" type="file" multiple accept="image/png,image/jpeg,image/webp,video/mp4,video/quicktime,video/webm,audio/mpeg,audio/mp4,audio/wav,audio/ogg,.mp3,.m4a,.wav,.ogg" required /></div>
        <div class="field"><label>الوصف (ما يظهر في الشاشة)</label><input value=${desc} maxlength="300" onInput=${(e) => setDesc(e.target.value)} placeholder="مثال: شاشة رفع الفيديو وتحويله إلى مستند Word" /></div>
        <button class="primary" disabled=${busy || !pid}>${busy ? html`<${Busy} text="جارٍ الرفع..." />` : `رفع إلى ${projectName || "المشروع"}`}</button>
      </div>
    </form>`}
    <p class="muted">لتثبيت نقطة التركيز: اضغط مباشرة على وجه الشخص أو المنتج أو الجزء الذي يجب الحفاظ عليه عند القص. تظهر العلامة البرتقالية بعد الحفظ، وتُستخدم تلقائيًا في كل المنصات.</p>
    ${items === null ? html`<${Busy} text="تحميل..." />` : items.length === 0 ? html`<p class="muted">${unassignedView ? "لا توجد ملفات غير مُسنَدة." : "مكتبة هذا المشروع فارغة."}</p>` : html`
      <div class="grid">${items.map((m) => html`<div class="card item" key=${m.id}>
        ${m.kind === "audio" ? html`<div class="ph" style="aspect-ratio:auto;padding:22px 8px;flex-direction:column;gap:10px">🎵<audio controls preload="none" src=${`${API}/media/${m.id}/file`} style="width:100%"></audio></div>`
          : m.kind === "video" ? html`<video controls preload="none" poster=${`${API}/media/${m.id}/poster`} src=${`${API}/media/${m.id}/file`}></video>`
          : html`<div class="focus-wrap"><img src=${`${API}/media/${m.id}/poster`} alt="" title="اضغط على الصورة لتحديد نقطة التركيز"
              onClick=${(e) => setFocus(m, e)} />
              ${m.focus && html`<span class="focus-dot" style=${{ left: `${m.focus[0] * 100}%`, top: `${m.focus[1] * 100}%` }}></span>`}</div>`}
        <p class="muted" style="max-height:none">${m.kind === "audio" ? `🎵 موسيقى · ${((m.duration_ms || 0) / 1000).toFixed(0)} ث · تُستخدم خلفية للفيديوهات`
          : html`${m.kind === "video" ? "🎬 تسجيل" : "🖼️ صورة"} · ${m.width}×${m.height}${m.duration_ms ? ` · ${(m.duration_ms / 1000).toFixed(0)} ث` : ""}
          · ${m.width >= m.height * 1.05 ? "🖥️ تظهر في نافذة متصفح" : "📱 تظهر في هاتف"}`}</p>
        ${m.kind === "image" && html`<p class="muted" style="max-height:none;font-size:13px">${focusSaving === m.id ? "جارٍ حفظ نقطة التركيز..." : m.focus
          ? html`🎯 نقطة التركيز محددة: يتحرك المؤشر إليها وينقر ثم يقرّب. <a href="#" onClick=${(e) => { e.preventDefault(); clearFocus(m); }}>إزالة</a>`
          : "🎯 اضغط على الصورة على الزر أو الجزء المهم ليشير إليه الفيديو ويقرّب عليه"}</p>`}
        <textarea rows="2" maxlength="300" placeholder="اكتب ما يظهر في الشاشة" value=${m.description} onBlur=${(e) => save(m, e.target.value)}></textarea>
        <div class="actions" style="justify-content:space-between">
          <select value="" onChange=${(e) => moveTo(m, e.target.value)} title="نقل الملف إلى مشروع آخر">
            <option value="">${unassignedView ? "اختر المشروع…" : "نقل إلى مشروع…"}</option>
            ${(projects || []).filter((p) => p.id !== pid).map((p) => html`<option value=${p.id}>${p.name}</option>`)}
          </select>
          <button class="danger" onClick=${() => del(m)}>حذف</button></div>
      </div>`)}</div>`}`;
}

/* ---------- Video studio: prompt -> script -> video -> export ---------- */
const EMPTY_SCRIPT = { title: "", brand_name: "", scenes: [""], broll: [""], media: [""], stats: [""], compare: [""], cta: "" };

function Studio() {
  const [projects] = useFetch("/projects");
  const [pidRaw, setPid] = useMediaProject(projects, "");
  const pid = pidRaw === "unassigned" ? "" : pidRaw;
  const [opt] = useFetch(projects ? `/studio/options${pid ? `?project_id=${pid}` : ""}` : null);
  const [media] = useFetch(mediaPath(pid));
  const [videos, reload] = useFetch("/studio/videos");
  const [prompt, setPrompt] = useState("");
  const [aspect, setAspect] = useState("9:16");
  const [length, setLength] = useState("medium");
  const [script, setScript] = useState(null);
  const [voice, setVoice] = useState(null);
  const [captions, setCaptions] = useState(true);
  const [footage, setFootage] = useState(true);
  const [colors, setColors] = useState({ primary_color: "#0F766E", secondary_color: "#F59E0B" });
  const [logo, setLogo] = useState(null);
  const [style, setStyle] = useState("auto");
  const [music, setMusic] = useState("auto");
  const [varyBg, setVaryBg] = useState(true);
  const [abTest, setAbTest] = useState(true);
  const remembered = (() => { try { return JSON.parse(localStorage.getItem("studio-end") || "{}"); } catch { return {}; } })();
  const [endUrl, setEndUrl] = useState(remembered.url || "");
  const [endOffer, setEndOffer] = useState(remembered.offer || "");
  const [busy, setBusy] = useState("");

  const working = (videos || []).some((v) => v.status === "queued" || v.status === "rendering");
  useEffect(() => { if (!working) return; const t = setInterval(reload, 2000); return () => clearInterval(t); }, [working]);
  if (!opt) return html`<${Busy} text="تحميل..." />`;
  const curVoice = voice ?? (opt.voice_engine ? opt.default_voice : "");

  const write = async (e) => {
    e.preventDefault();
    setBusy("script");
    try { setScript(await api("/studio/script", { method: "POST", body: { prompt, aspect, length, project_id: pid } })); } catch {} finally { setBusy(""); }
  };
  const setScene = (i, k, v) => setScript((s) => { const n = { ...s, [k]: [...(s[k] || [])] }; n[k][i] = v; return n; });
  const addScene = () => setScript((s) => ({ ...s, scenes: [...s.scenes, ""], broll: [...s.broll, ""], media: [...(s.media || []), ""], stats: [...(s.stats || []), ""], compare: [...(s.compare || []), ""] }));
  const delScene = (i) => setScript((s) => ({ ...s, scenes: s.scenes.filter((_, j) => j !== i), broll: s.broll.filter((_, j) => j !== i),
    media: (s.media || []).filter((_, j) => j !== i), stats: (s.stats || []).filter((_, j) => j !== i),
    compare: (s.compare || []).filter((_, j) => j !== i) }));
  const make = async () => {
    setBusy("video");
    try {
      await api("/studio/videos", { method: "POST", body: { ...script, title: script.title || prompt.slice(0, 50) || "فيديو", aspect, voice: curVoice, captions, footage, ...colors, logo: logo || "", style, end_url: endUrl, end_offer: endOffer, music,
        vary_backgrounds: varyBg, hooks: abTest ? (script.hooks || []).filter((x) => x.trim()) : [], project_id: pid } });
      try { localStorage.setItem("studio-end", JSON.stringify({ url: endUrl, offer: endOffer })); } catch {}
      toastSetter("بدأ إنشاء الفيديو — يظهر التقدم بالأسفل", true);
      reload();
    } catch {} finally { setBusy(""); }
  };

  return html`<h1>استوديو الفيديو</h1>
    <div class="card"><div class="row" style="align-items:end">
      <${ProjectPicker} projects=${projects} value=${pid} onChange=${(v) => { setPid(v); setLogo(null); setMusic("auto"); setScript((s) => s && { ...s, media: (s.media || []).map(() => "") }); }} />
      <p class="muted" style="flex:1;margin:0">الاستوديو يستخدم لقطات وشعار وموسيقى هذا المشروع فقط.</p>
    </div></div>
    <form class="card" onSubmit=${write}>
      <h2>١. اوصف الفيديو</h2>
      <div class="field"><label>اكتب فكرتك بالعربي أو بالإنجليزي</label>
        <textarea required value=${prompt} onInput=${(e) => setPrompt(e.target.value)} placeholder="مثال: فيديو إعلاني لمحل قهوة اسمه المذاق، بنقدم قهوة مختصة محمصة طازة يوميًا، العرض: كوب مجاني مع أول طلب"></textarea></div>
      <div class="row" style="margin-top:12px">
        <div class="field"><label>المقاس</label><select value=${aspect} onChange=${(e) => setAspect(e.target.value)}>${Object.entries(opt.aspects).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>
        <div class="field"><label>المدة</label><select value=${length} onChange=${(e) => setLength(e.target.value)}>${Object.entries(opt.lengths).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>
        <button class="primary" disabled=${busy || !opt.ai_ready}>${busy === "script" ? html`<${Busy} text="Claude يكتب السيناريو..." />` : "اكتب السيناريو بالذكاء الاصطناعي"}</button>
        <button type="button" onClick=${() => setScript(script || EMPTY_SCRIPT)}>سأكتب المشاهد بنفسي</button>
      </div>
      ${!opt.ai_ready && html`<p class="muted">مفتاح Anthropic غير مضبوط، فاكتب المشاهد بنفسك.</p>`}
      ${media && media.length === 0 && html`<p class="muted">💡 ارفع لقطات من تطبيقك في <a href=${`#/media?p=${pid}`}>مكتبة وسائط المشروع</a> ليعرضها الفيديو داخل هاتف متحرك.</p>`}
    </form>

    ${script && html`<div class="card">
      <h2>٢. راجع السيناريو</h2>
      <div class="row">
        <div class="field"><label>اسم الفيديو</label><input value=${script.title} onInput=${(e) => setScript({ ...script, title: e.target.value })} /></div>
        <div class="field"><label>اسم العلامة (يظهر أعلى الفيديو)</label><input value=${script.brand_name} onInput=${(e) => setScript({ ...script, brand_name: e.target.value })} /></div>
      </div>
      <ol class="scenes">${script.scenes.map((sc, i) => html`<li>
        <textarea class="scene" value=${sc} maxlength="200" onInput=${(e) => setScene(i, "scenes", e.target.value)} placeholder="نص المشهد (يُقال بالصوت ويظهر على الشاشة). ضع *نجمتين* حول الكلمة المهمة لتظهر بلون التمييز"></textarea>
        <div class="row">
          <div class="field"><input dir="ltr" value=${script.broll[i] || ""} onInput=${(e) => setScene(i, "broll", e.target.value)} placeholder="stock footage search (English)" title="كلمات البحث عن لقطة الخلفية" /></div>
          <${MediaPicker} value=${(script.media || [])[i]} onChange=${(v) => setScene(i, "media", v)} media=${media} />
          <div class="field" style="flex:0 0 200px"><input value=${(script.stats || [])[i] || ""} onInput=${(e) => setScene(i, "stats", e.target.value)} placeholder="رقم متحرك: 5|ساعات توفرها" title="اختياري: رقم يعدّ تصاعديًا مع وصف، مثل 5|ساعات توفرها أسبوعيًا أو +80%|أسرع" /></div>
          <div class="field" style="flex:0 0 220px"><input value=${(script.compare || [])[i] || ""} onInput=${(e) => setScene(i, "compare", e.target.value)} placeholder="قبل|بعد (اختياري)" title="مقارنة قبل وبعد في بطاقتين، مثل: تفريغ يدوي لساعات|مستند جاهز في دقيقة" /></div>
          ${script.scenes.length > 1 && html`<button type="button" class="danger" onClick=${() => delScene(i)}>حذف</button>`}
        </div></li>`)}</ol>
      ${script.scenes.length < 12 && html`<button type="button" onClick=${addScene}>+ مشهد</button>`}
      <div class="card" style="margin-top:12px;background:var(--bg)">
        <label class="check"><input type="checkbox" checked=${abTest} onChange=${(e) => setAbTest(e.target.checked)} />
          <strong>اختبار A/B:</strong> أنشئ نسخة إضافية لكل افتتاحية بديلة (نفس الفيديو، أول مشهد مختلف) لتعرف أيها يجذب أكثر</label>
        ${abTest && [0, 1].map((k) => html`<div class="field" style="margin-top:6px"><input value=${(script.hooks || [])[k] || ""}
          onInput=${(e) => setScript((s) => { const hk = [...(s.hooks || ["", ""])]; hk[k] = e.target.value; return { ...s, hooks: hk }; })}
          placeholder=${`افتتاحية بديلة ${k === 0 ? "B" : "C"} (اختياري): سؤال حاد، رقم، أو ألم`} /></div>`)}
      </div>
      <div class="row" style="margin-top:12px">
        <div class="field"><label>الدعوة لاتخاذ إجراء (آخر مشهد)</label><input value=${script.cta} onInput=${(e) => setScript({ ...script, cta: e.target.value })} placeholder="اطلب الآن" /></div>
        <div class="field"><label>التعليق الصوتي</label><select value=${curVoice} onChange=${(e) => setVoice(e.target.value)}>
          <option value="">بدون صوت</option>
          ${opt.voice_engine && Object.entries(opt.voices).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>
        <div class="field" style="flex:0 0 auto"><label>لون أساسي</label><input type="color" value=${colors.primary_color} onInput=${(e) => setColors({ ...colors, primary_color: e.target.value })} /></div>
        <div class="field" style="flex:0 0 auto"><label>لون التمييز</label><input type="color" value=${colors.secondary_color} onInput=${(e) => setColors({ ...colors, secondary_color: e.target.value })} /></div>
        <${LogoPicker} pid=${pid} value=${logo} media=${media} onChange=${setLogo} />
        <div class="field" style="flex:0 0 200px"><label>الرابط في البطاقة الختامية</label><input dir="ltr" value=${endUrl} onInput=${(e) => setEndUrl(e.target.value)} placeholder="maeen.app" /></div>
        <div class="field" style="flex:0 0 220px"><label>العرض (اختياري)</label><input value=${endOffer} onInput=${(e) => setEndOffer(e.target.value)} placeholder="جرّب مجانًا 7 أيام" /></div>
        ${opt.music && html`<div class="field" style="flex:0 0 230px"><label>الموسيقى</label><select value=${music} onChange=${(e) => setMusic(e.target.value)}>
          ${Object.entries(opt.music).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>`}
        ${opt.styles && html`<div class="field" style="flex:0 0 180px"><label>القالب</label><select value=${style} onChange=${(e) => setStyle(e.target.value)}>
          ${Object.entries(opt.styles).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>`}
      </div>
      <div class="row" style="margin-top:8px">
        <label class="check"><input type="checkbox" checked=${captions} onChange=${(e) => setCaptions(e.target.checked)} /> ترجمة متزامنة مع الصوت (الكلمة المنطوقة مميزة)</label>
        <label class="check"><input type="checkbox" checked=${varyBg} onChange=${(e) => setVaryBg(e.target.checked)} /> خلفية مختلفة لكل مشهد</label>
        <label class="check"><input type="checkbox" checked=${footage} disabled=${!opt.footage} onChange=${(e) => setFootage(e.target.checked)} /> لقطات خلفية ${opt.footage ? `من ${opt.footage}` : "(غير مفعّلة — شغّل set-pixabay.bat)"}</label>
      </div>
      ${!opt.voice_engine && html`<p class="muted">الصوت غير متاح: شغّل start.bat لتثبيت edge-tts.</p>`}
      <div class="actions" style="margin-top:12px"><button class="primary" disabled=${busy || !script.scenes.some((s) => s.trim())} onClick=${make}>${busy === "video" ? html`<${Busy} text="جارٍ البدء..." />` : "٣. أنشئ الفيديو"}</button></div>
    </div>`}

    <${UgcBox} opt=${opt} media=${media} reload=${reload} pid=${pid} key=${pid} />
    <${StudioLessons} />

    <h2>فيديوهاتي</h2>
    ${videos === null ? html`<${Busy} text="تحميل..." />` : videos.length === 0 ? html`<p class="muted">لا توجد فيديوهات بعد.</p>` : html`
      <div class="grid">${videos.map((v) => html`<${StudioCard} key=${v.id} v=${v} opt=${opt} reload=${reload} />`)}</div>`}`;
}

function StudioCard({ v, opt, reload }) {
  const [fmt, setFmt] = useState("mp4");
  const [quality, setQuality] = useState("1080p");
  const [exporting, setExporting] = useState(false);
  const del = async () => { if (confirm("حذف هذا الفيديو وكل صيغه المصدّرة؟")) { await api(`/studio/videos/${v.id}`, { method: "DELETE" }); reload(); } };
  const download = async () => {
    setExporting(true);
    try {
      const res = await fetch(`${API}/studio/videos/${v.id}/export?format=${fmt}&quality=${quality}`);
      if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(d); return; }
      const name = decodeURIComponent((res.headers.get("content-disposition") || "").match(/filename\*=utf-8''([^;]+)/i)?.[1] || `video.${fmt}`);
      const url = URL.createObjectURL(await res.blob());
      const a = Object.assign(document.createElement("a"), { href: url, download: name });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } finally { setExporting(false); }
  };
  const ratio = v.width && v.height ? `${v.width}/${v.height}` : "9/16";
  return html`<div class="card item">
    ${v.status === "ready" ? html`<video controls preload="metadata" style=${{ aspectRatio: ratio }} src=${`${API}/studio/videos/${v.id}/preview`}></video>`
      : v.status === "failed" ? html`<div class="ph error">${v.error || "فشل الإنشاء"}</div>`
      : html`<div class="ph"><div style="width:100%"><${Busy} text=${v.status === "queued" ? "في الانتظار..." : `${v.stage || "جارٍ الإنشاء"} ${Math.round((v.progress || 0) * 100)}%`} />
          <div class="bar"><span style=${{ width: `${Math.round((v.progress || 0) * 100)}%` }}></span></div></div></div>`}
    <h3>${v.title}</h3>
    ${v.variant && html`<p class="muted" style="max-height:none;font-size:13px">🧪 نسخة ${v.variant} من اختبار A/B: انشر النسخ في أيام متقاربة وقارن المشاهدات ونسبة الإكمال.</p>`}
    ${v.duration_ms > 35000 && html`<p class="error" style="max-height:none;font-size:13px">⏱️ ${(v.duration_ms / 1000).toFixed(0)} ثانية: أطول من المناسب للريلز (15–30 ث). قلّل المشاهد أو اختصر الجمل.</p>`}
    ${v.warning && html`<p class="muted" style="max-height:none;font-size:13px">⚠️ ${v.warning}</p>`}
    <p>${v.kind === "ugc" ? "🎥 بوجهك · " : ""}${v.spec.aspect}${v.duration_ms ? ` · ${(v.duration_ms / 1000).toFixed(1)} ث` : ""}${v.kind === "ugc" ? (v.source_seconds ? ` (من ${v.source_seconds} ث)` : "") : v.spec.voice ? ` · ${opt.voices[v.spec.voice] || v.spec.voice}` : " · بدون صوت"}</p>
    ${v.status === "ready" && html`<${VideoResults} v=${v} reload=${reload} />`}
    ${v.status === "ready" && html`<div class="row" style="margin-bottom:10px">
      <div class="field"><label>الصيغة</label><select value=${fmt} onChange=${(e) => setFmt(e.target.value)}>${Object.entries(opt.formats).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>
      ${fmt !== "srt" && html`<div class="field"><label>الجودة</label><select value=${quality} onChange=${(e) => setQuality(e.target.value)}>${Object.entries(opt.qualities).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>`}
    </div>`}
    <div class="actions">
      ${v.status === "ready" && html`<button class="primary" disabled=${exporting} onClick=${download}>${exporting ? html`<${Busy} text="جارٍ التصدير..." />` : "تنزيل"}</button>`}
      ${v.status !== "queued" && v.status !== "rendering" && html`<button class="danger" onClick=${del}>حذف</button>`}
    </div>
  </div>`;
}

/* ---------- "Your face" videos ---------- */
function UgcBox({ opt, media, reload, pid }) {
  const [open, setOpen] = useState(false);
  const [topic, setTopic] = useState("");
  const [seconds, setSeconds] = useState(30);
  const [talk, setTalk] = useState(null);
  const [file, setFile] = useState(null);
  const remembered = (() => { try { return JSON.parse(localStorage.getItem("studio-end") || "{}"); } catch { return {}; } })();
  const [o, setO] = useState({ notes: "", cta: "", brand_name: "", style: "auto", music: "auto", logo: "", end_url: remembered.url || "",
    end_offer: remembered.offer || "", captions: true, jump_cuts: true, punch_zoom: true, smart_edit: true, aspect: "9:16", language: "ar",
    primary_color: "#0F766E", secondary_color: "#F59E0B" });
  const [busy, setBusy] = useState("");
  const set = (k) => (e) => setO({ ...o, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const writeTalk = async () => {
    setBusy("talk");
    try { setTalk(await api("/studio/ugc/script", { method: "POST", body: { prompt: topic, seconds: Number(seconds) } })); } catch {} finally { setBusy(""); }
  };
  const upload = async (e) => {
    e.preventDefault();
    if (!file) return;
    setBusy("upload");
    try {
      const fd = new FormData();
      fd.append("file", file);
      fd.append("options", JSON.stringify({ ...o, notes: o.notes || topic, project_id: pid }));
      const res = await fetch(`${API}/studio/ugc`, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrfToken } });
      if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(typeof d === "string" ? d : JSON.stringify(d)); return; }
      toastSetter("تم الرفع — يجري تفريغ الكلام والمونتاج، يظهر التقدم بالأسفل", true);
      setFile(null);
      reload();
    } finally { setBusy(""); }
  };
  if (!open) return html`<div class="card"><h2>🎥 فيديو بوجهك</h2>
    <p class="muted">صوّر نفسك تتكلم بالجوال، وارفع الفيديو: يقصّ السكتات، ويضيف ترجمة متزامنة وعنوانًا افتتاحيًا، ويعرض لقطات تطبيقك وأرقامك أثناء كلامك، ثم بطاقة الختام. الوجه الحقيقي يبني ثقة أكثر من أي قالب.</p>
    <button class="primary" onClick=${() => setOpen(true)}>ابدأ فيديو بوجهك</button></div>`;
  return html`<div class="card"><h2>🎥 فيديو بوجهك</h2>
    <h3 style="margin:0 0 6px">أ. (اختياري) نص تقرأه أمام الكاميرا</h3>
    <div class="row">
      <div class="field"><input value=${topic} onInput=${(e) => setTopic(e.target.value)} placeholder="عن ماذا ستتكلم؟ مثال: معين يفرّغ اجتماعاتك ويطلع لك ملخص ومهام" /></div>
      <div class="field" style="flex:0 0 140px"><select value=${seconds} onChange=${(e) => setSeconds(e.target.value)}>
        <option value="20">~20 ثانية</option><option value="30">~30 ثانية</option><option value="45">~45 ثانية</option><option value="60">~60 ثانية</option></select></div>
      <button type="button" disabled=${busy || topic.trim().length < 3 || !opt.ai_ready} onClick=${writeTalk}>${busy === "talk" ? html`<${Busy} text="Claude يكتب..." />` : "اكتب لي النص"}</button>
    </div>
    ${talk && html`<div class="card" style="background:var(--bg);margin-top:8px">
      <ol style="font-size:20px;line-height:1.8;margin:0;padding-inline-start:24px">${talk.lines.map((l) => html`<li>${l}</li>`)}</ol>
      ${talk.tips.length > 0 && html`<p class="muted" style="max-height:none">💡 ${talk.tips.join(" · ")}</p>`}
      <button type="button" onClick=${() => navigator.clipboard?.writeText(talk.lines.join("\n"))}>نسخ النص</button></div>`}
    <p class="muted" style="max-height:none">نصائح التصوير: الجوال رأسيًا في مستوى العين، وجهك للضوء (نافذة أمامك)، مكان هادئ، وابدأ مباشرة بالجملة الأولى. السكتات والأخطاء تُقصّ تلقائيًا، فأعد الجملة إن تلعثمت.</p>

    <form onSubmit=${upload}>
      <h3 style="margin:12px 0 6px">ب. ارفع الفيديو</h3>
      <div class="field"><input type="file" accept="video/*" required onChange=${(e) => setFile(e.target.files[0] || null)} /></div>
      ${!opt.transcribe && html`<p class="error">أداة تفريغ الكلام (faster-whisper) غير مثبتة: شغّل start.bat مرة واحدة. أول فيديو يحمّل نموذج Whisper (~460 ميجابايت) مرة واحدة.</p>`}
      <div class="row" style="margin-top:8px">
        <div class="field"><label>عن ماذا الفيديو؟ (يساعد Claude في اختيار اللقطات)</label><input value=${o.notes} onInput=${set("notes")} placeholder=${topic || "مثال: ميزة الملخص التلقائي في معين"} /></div>
        <div class="field" style="flex:0 0 200px"><label>الدعوة لإجراء</label><input value=${o.cta} onInput=${set("cta")} placeholder="جرّب مجانًا" /></div>
        <div class="field" style="flex:0 0 180px"><label>اسم العلامة</label><input value=${o.brand_name} onInput=${set("brand_name")} /></div>
      </div>
      <div class="row" style="margin-top:8px">
        <${LogoPicker} pid=${pid} value=${o.logo} media=${media} onChange=${(v) => setO({ ...o, logo: v || "" })} />
        <div class="field" style="flex:0 0 180px"><label>الرابط في الختام</label><input dir="ltr" value=${o.end_url} onInput=${set("end_url")} placeholder="maeen.app" /></div>
        <div class="field" style="flex:0 0 200px"><label>العرض (اختياري)</label><input value=${o.end_offer} onInput=${set("end_offer")} /></div>
        ${opt.styles && html`<div class="field" style="flex:0 0 160px"><label>القالب</label><select value=${o.style} onChange=${set("style")}>${Object.entries(opt.styles).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>`}
        ${opt.music && html`<div class="field" style="flex:0 0 220px"><label>الموسيقى</label><select value=${o.music} onChange=${set("music")}>${Object.entries(opt.music).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></div>`}
        <div class="field" style="flex:0 0 150px"><label>المقاس</label><select value=${o.aspect} onChange=${set("aspect")}>${Object.entries(opt.aspects).map(([k, l]) => html`<option value=${k}>${l.split(" — ")[0]}</option>`)}</select></div>
        <div class="field" style="flex:0 0 130px"><label>لغة الكلام</label><select value=${o.language} onChange=${set("language")}><option value="ar">العربية</option><option value="en">English</option><option value="">تلقائي</option></select></div>
        <div class="field" style="flex:0 0 auto"><label>لون أساسي</label><input type="color" value=${o.primary_color} onInput=${set("primary_color")} /></div>
        <div class="field" style="flex:0 0 auto"><label>لون التمييز</label><input type="color" value=${o.secondary_color} onInput=${set("secondary_color")} /></div>
      </div>
      <div class="row" style="margin-top:8px">
        <label class="check"><input type="checkbox" checked=${o.jump_cuts} onChange=${set("jump_cuts")} /> قص السكتات</label>
        <label class="check"><input type="checkbox" checked=${o.punch_zoom} onChange=${set("punch_zoom")} /> تقريب خفيف مع كل قطع</label>
        <label class="check"><input type="checkbox" checked=${o.captions} onChange=${set("captions")} /> ترجمة متزامنة</label>
        <label class="check"><input type="checkbox" checked=${o.smart_edit} disabled=${!opt.ai_ready} onChange=${set("smart_edit")} /> مونتاج ذكي بـClaude (عنوان افتتاحي + لقطات التطبيق + أرقام)</label>
      </div>
      <div class="actions" style="margin-top:12px"><button class="primary" disabled=${busy || !file}>${busy === "upload" ? html`<${Busy} text="جارٍ الرفع..." />` : "ارفع وأنشئ الفيديو"}</button>
        <button type="button" onClick=${() => setOpen(false)}>إغلاق</button></div>
    </form></div>`;
}

/* ---------- Results + lessons (the learning loop) ---------- */
const METRIC_FIELDS = [["views", "المشاهدات"], ["reach", "الوصول"], ["likes", "الإعجابات"], ["comments", "التعليقات"], ["shares", "المشاركات"], ["saves", "الحفظ"]];

function MetricsForm({ initial, video, onSave, onCancel }) {
  const [m, setM] = useState(() => ({ ...(initial || {}), completion: initial?.completion != null ? Math.round(initial.completion * 100) : "" }));
  const fields = [...METRIC_FIELDS, ...(video ? [["avg_watch_s", "متوسط المشاهدة (ث)"], ["completion", "أكملوه %"]] : [["clicks", "النقرات"]])];
  const save = (e) => {
    e.preventDefault();
    const body = {};
    for (const [k] of fields) if (m[k] !== "" && m[k] != null) body[k] = k === "completion" ? Number(m[k]) / 100 : Number(m[k]);
    onSave(body);
  };
  return html`<form onSubmit=${save} style="margin-top:8px"><div class="row" style="gap:6px">
    ${fields.map(([k, l]) => html`<div class="field" style="flex:0 0 105px"><label style="font-size:12px">${l}</label>
      <input type="number" min="0" step=${k === "avg_watch_s" ? "0.1" : "1"} max=${k === "completion" ? 100 : undefined} value=${m[k] ?? ""} onInput=${(e) => setM({ ...m, [k]: e.target.value })} /></div>`)}
    </div><div class="actions" style="margin-top:6px"><button class="primary">حفظ</button>${onCancel && html`<button type="button" onClick=${onCancel}>إلغاء</button>`}</div></form>`;
}

function MetricsLine({ m }) {
  if (!m) return null;
  const parts = METRIC_FIELDS.filter(([k]) => m[k] != null).map(([k, l]) => `${l} ${Number(m[k]).toLocaleString("en")}`);
  if (m.avg_watch_s != null) parts.push(`متوسط ${m.avg_watch_s} ث`);
  if (m.completion != null) parts.push(`أكملوه ${Math.round(m.completion * 100)}%`);
  return html`<p style="max-height:none;font-size:13px">${m.score != null ? html`<strong>التفاعل ${m.score}%</strong> · ` : ""}${parts.join(" · ")}</p>`;
}

function LessonsBox({ lessons, onMake, busy, hint }) {
  return html`<div class="card" style="background:var(--bg)">
    <h3 style="margin-top:0">🧠 ما تعلّمناه من النتائج</h3>
    ${lessons ? html`<p style="max-height:none">${lessons.summary}</p>
      ${lessons.do.length > 0 && html`<p style="max-height:none"><strong>افعل:</strong></p><ul>${lessons.do.map((x) => html`<li>${x}</li>`)}</ul>`}
      ${lessons.avoid.length > 0 && html`<p style="max-height:none"><strong>تجنّب:</strong></p><ul>${lessons.avoid.map((x) => html`<li>${x}</li>`)}</ul>`}
      ${lessons.winning_hooks.length > 0 && html`<p style="max-height:none"><strong>افتتاحيات ناجحة:</strong> ${lessons.winning_hooks.map((x) => `«${x}»`).join(" · ")}</p>`}
      <p class="muted" style="max-height:none;font-size:13px">من ${lessons.based_on} نتيجة · ${fmtTime(lessons.created_at)} · تُرسل تلقائيًا لـClaude مع ${hint}</p>`
      : html`<p class="muted" style="max-height:none">سجّل نتائج منشورين أو أكثر، ثم اطلب من Claude استخلاص الدروس: ستُستخدم تلقائيًا في ${hint}.</p>`}
    <button disabled=${busy} onClick=${onMake}>${busy ? html`<${Busy} text="Claude يحلل..." />` : lessons ? "حدّث الدروس" : "استخلص الدروس"}</button></div>`;
}

function VideoResults({ v, reload }) {
  const [edit, setEdit] = useState(false);
  const save = async (body) => { await api(`/studio/videos/${v.id}/metrics`, { method: "PUT", body }); setEdit(false); reload(); };
  return html`<div>
    <${MetricsLine} m=${v.metrics} />
    ${edit ? html`<${MetricsForm} initial=${v.metrics} video=${true} onSave=${save} onCancel=${() => setEdit(false)} />`
      : html`<button style="margin-bottom:8px" onClick=${() => setEdit(true)}>📈 ${v.metrics ? "عدّل النتائج" : "سجّل النتائج بعد النشر"}</button>`}</div>`;
}

function StudioLessons() {
  const [data, reload] = useFetch("/studio/lessons");
  const [busy, setBusy] = useState(false);
  const make = async () => { setBusy(true); try { await api("/studio/lessons", { method: "POST" }); reload(); } catch {} finally { setBusy(false); } };
  return html`<${LessonsBox} lessons=${data?.lessons} onMake=${make} busy=${busy} hint="كل سيناريو وفيديو جديد في الاستوديو" />`;
}

function AlertsBox({ alerts }) {
  if (!alerts?.length) return null;
  return html`<div class="card smart-alerts"><h2>تنبيهات ذكية</h2>${alerts.map((a) => html`<div class=${"smart-alert severity-" + a.severity}><strong>${a.title}</strong><p>${a.reason}</p><span>${a.action}</span></div>`)}</div>`;
}

function PerformanceSummary({ s, onExecute }) {
  if (!s) return null;
  const pct = (v) => v == null ? "—" : `${(v * 100).toFixed(1)}%`;
  const num = (v) => v == null ? "—" : Number(v).toLocaleString("ar-SA");
  return html`<div class="card performance-summary">
    <h2>ملخص الأداء</h2>
    <div class="kpi-grid">
      <div><strong>${num(s.published)}</strong><span>منشورات منشورة</span></div>
      <div><strong>${num(s.measured)}</strong><span>تم قياسه</span></div>
      <div><strong>${pct(s.coverage)}</strong><span>تغطية النتائج</span></div>
      <div><strong>${num(s.reach || s.views)}</strong><span>${s.reach ? "إجمالي الوصول" : "إجمالي المشاهدات"}</span></div>
      <div><strong>${num(s.engagement)}</strong><span>إجمالي التفاعل</span></div>
      <div><strong>${pct(s.engagement_rate)}</strong><span>معدل التفاعل</span></div>
    </div>
    ${s.by_platform?.length ? html`<div class="performance-platforms"><h3>حسب المنصة</h3>${s.by_platform.map((p) => html`<div class="platform-row"><span>${PLATFORMS[p.key] || p.key}</span><span>${num(p.measured)}/${num(p.posts)} مقاسة · ${pct(p.engagement_rate)}</span></div>`)}</div>` : null}
    ${s.top_posts?.length ? html`<div><h3>أفضل المنشورات</h3><ol class="performance-top">${s.top_posts.map((p) => html`<li><span>${p.headline}</span><strong>${pct(p.engagement_rate)}</strong></li>`)}</ol></div>` : null}
    ${s.recommendations?.length ? html`<div class="performance-recommendations"><h3>توصيات التحسين</h3>${s.recommendations.map((r) => html`<div class=${"recommendation priority-" + r.priority}><strong>${r.title}</strong><p>${r.reason}</p><span>${r.action}</span>${r.execution && html`<button class="primary" onClick=${() => onExecute(r)}>أنشئ حملة محسنة الآن</button>`}</div>`)}</div>` : null}
  </div>`;
}

function Results({ pid }) {
  const [filters, setFilters] = useState({ campaign_id: "", platform: "", start: "", end: "" });
  const query = Object.entries(filters).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join("&");
  const [data, reload] = useFetch(`/projects/${pid}/results${query ? `?${query}` : ""}`);
  const [campaigns] = useFetch(`/projects/${pid}/campaigns`);
  const [editing, setEditing] = useState(null);
  const [busy, setBusy] = useState("");
  if (!data) return html`<${Busy} text="تحميل..." />`;
  const refresh = async () => {
    setBusy("refresh");
    try { const r = await api(`/projects/${pid}/results/refresh`, { method: "POST" }); toastSetter(`حُدّثت نتائج ${r.updated} منشور${r.failed ? ` (تعذّر ${r.failed})` : ""}`, !r.failed); reload(); } catch {} finally { setBusy(""); }
  };
  const lessons = async () => { setBusy("lessons"); try { await api(`/projects/${pid}/lessons`, { method: "POST" }); reload(); } catch {} finally { setBusy(""); } };
  const executeRecommendation = async (recommendation) => { setBusy("execute"); try { const job = await api(`/projects/${pid}/campaigns`, { method: "POST", headers: { "X-Async": "true", "Idempotency-Key": crypto.randomUUID() }, body: { ...recommendation.execution, start_date: iso(new Date()) } }); let state = job; for (let i = 0; i < 180 && state.status !== "completed" && state.status !== "failed"; i++) { await new Promise((resolve) => setTimeout(resolve, 1000)); state = await api(`/projects/${pid}/campaign-jobs/${job.job_id}`); } if (state.status !== "completed") throw new Error(state.error || "انتهت مهلة إنشاء الحملة"); toastSetter("تم إنشاء حملة محسنة للمراجعة، ولم يتم نشرها تلقائيًا", true); location.hash = `#/p/${pid}/c/${state.campaign_id}`; } catch (err) { toastSetter(err.message || "تعذر تنفيذ التوصية", false); } finally { setBusy(""); } };
  const save = async (id, body) => { await api(`/publications/${id}/metrics`, { method: "PUT", body }); setEditing(null); reload(); };
  const setFilter = (k, v) => setFilters((old) => ({ ...old, [k]: v }));
  return html`<div class="card"><h2>نتائج المنشورات</h2>
      <p class="muted" style="max-height:none">نتائج فيسبوك وإنستغرام تُجلب تلقائيًا كل بضع ساعات. للمنصات الأخرى (أو إن لم تظهر الأرقام) سجّلها من إحصاءات المنصة.</p>
      <div class="results-filters"><div class="field"><label>الحملة</label><select value=${filters.campaign_id} onChange=${(e) => setFilter("campaign_id", e.target.value)}><option value="">كل الحملات</option>${(campaigns || []).map((c) => html`<option value=${c.id}>${c.name}</option>`)}</select></div>
        <div class="field"><label>المنصة</label><select value=${filters.platform} onChange=${(e) => setFilter("platform", e.target.value)}><option value="">كل المنصات</option>${Object.entries(PLATFORMS).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select></div>
        <div class="field"><label>من تاريخ</label><input type="date" value=${filters.start} onInput=${(e) => setFilter("start", e.target.value)} /></div>
        <div class="field"><label>إلى تاريخ</label><input type="date" value=${filters.end} onInput=${(e) => setFilter("end", e.target.value)} /></div>
        <button type="button" onClick=${() => setFilters({ campaign_id: "", platform: "", start: "", end: "" })}>مسح الفلاتر</button></div>
      <button disabled=${busy} onClick=${refresh}>${busy === "refresh" ? html`<${Busy} text="جارٍ الجلب..." />` : "↻ اجلب النتائج الآن"}</button></div>
    <${AlertsBox} alerts=${data.alerts} />
    <${PerformanceSummary} s=${data.summary} onExecute=${executeRecommendation} />
    <${LessonsBox} lessons=${data.lessons} onMake=${lessons} busy=${busy === "lessons"} hint="كل حملة جديدة لهذا المشروع" />
    ${data.results.length === 0 ? html`<p class="muted">لا توجد منشورات منشورة بعد.</p>` : html`<div class="grid" style="margin-top:16px">
      ${data.results.map((r) => html`<div class="card item" key=${r.publication_id}>
        <h3>${r.headline || "منشور"}</h3>
        <p>${PLATFORMS[r.platform] || r.platform} · ${r.media_type === "video" ? "🎬 فيديو" : "🖼️ صورة"}${r.published_at ? ` · ${fmtTime(r.published_at)}` : ""}${r.url ? html` · <a href=${r.url} target="_blank" rel="noopener">فتح</a>` : ""}</p>
        <${MetricsLine} m=${r.metrics} />
        ${r.metrics?.note && html`<p class="muted" style="max-height:none;font-size:13px">⚠️ ${r.metrics.note}</p>`}
        ${editing === r.publication_id ? html`<${MetricsForm} initial=${r.metrics} video=${r.media_type === "video"} onSave=${(b) => save(r.publication_id, b)} onCancel=${() => setEditing(null)} />`
          : html`<button onClick=${() => setEditing(r.publication_id)}>📈 ${r.metrics ? "عدّل" : "سجّل النتائج"}</button>`}
      </div>`)}</div>`}`;
}

/* ---------- App ---------- */
function App() {
  const parts = useHash();
  const [toast, setToast] = useState(null);
  const [auth, setAuth] = useState(null);  // /auth/me
  const timer = useRef();
  toastSetter = (m, ok = false) => { setToast({ m, ok }); clearTimeout(timer.current); timer.current = setTimeout(() => setToast(null), 6000); };
  const loadMe = () => fetch(API + "/auth/me").then((r) => r.json()).then((m) => { csrfToken = m.csrf || ""; currentUser = m.user; setAuth(m); }).catch(() => setAuth({ auth: false }));
  useEffect(() => { loadMe(); }, []);
  onUnauthorized = () => setAuth((a) => (a && a.mode === "users" ? { ...a, user: null } : a));
  if (!auth) return html`<main><${Busy} text="تحميل..." /></main>`;
  if (auth.mode === "users" && !auth.user) return html`<main><${Login} onDone=${(r) => { csrfToken = r.csrf; currentUser = r.user; setAuth({ ...auth, user: r.user, csrf: r.csrf }); }} /></main>`;
  const ui = { api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), PLATFORMS, arDate };
  const logout = async () => { try { await api("/auth/logout", { method: "POST" }); } catch {} csrfToken = ""; currentUser = null; location.hash = "#/"; loadMe(); };
  const me = auth.user;
  let view;
  if (parts[0] === "p" && parts[1]) view = parts[2] === "c" && parts[3] ? html`<${CampaignPage} pid=${parts[1]} cid=${parts[3]} />` : html`<${Project} id=${parts[1]} tab=${parts[2]} key=${parts[1]} />`;
  else if (parts[0] === "studio") view = html`<${Studio} />`;
  else if (parts[0] === "users" && can("admin")) view = html`<${Users} ui=${ui} />`;
  else if (parts[0] === "audit" && can("admin")) view = html`<${Audit} ui=${ui} />`;
  else if (parts[0] === "system" && can("admin")) view = html`<${SystemStatus} ui=${ui} />`;
  else if (parts[0] === "account" && me) view = html`<${Account} ui=${ui} me=${me} />`;
  else if ((parts[0] || "").split("?")[0] === "media") {
    const q = Object.fromEntries(new URLSearchParams((parts[0] || "").split("?")[1] || ""));
    view = html`<${MediaLibraryPage} fromUrl=${q.p || ""} />`;
  }
  else view = html`<${Projects} />`;
  return html`<header><a href="#/">Marketing OS</a><a href="#/studio">استوديو الفيديو</a><a href="#/media">مكتبة الوسائط</a><span class="sp"></span>
    ${me && can("admin") && html`<a href="#/system">حالة النظام</a><a href="#/users">المستخدمون</a><a href="#/audit">السجل</a>`}
    ${me ? html`<a href="#/account" class="muted" style="font-weight:400">${me.name || me.username} · ${{ admin: "مدير", reviewer: "مراجع", editor: "كاتب" }[me.role]}</a><button onClick=${logout}>خروج</button>` : html`<a href="/docs" class="muted" style="font-weight:400">API</a>`}</header>
    <main>${view}</main>${toast && html`<div class=${"toast" + (toast.ok ? " ok" : "")} onClick=${() => setToast(null)}>${toast.m}</div>`}`;
}

render(html`<${App} />`, document.getElementById("app"));
