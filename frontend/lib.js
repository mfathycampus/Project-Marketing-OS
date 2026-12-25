/* Shared by every page: API calls (session + CSRF), small hooks, labels, formatting and common widgets. */
import { h } from "preact";
import { useState, useEffect, useRef } from "preact/hooks";
import htm from "htm";

export const html = htm.bind(h);
export const API = "/api/v1";

export const STATUS = {
  draft: "مسودة", ai_generated: "بدون تصميم", design_pending: "جارٍ التصميم", design_ready: "التصميم جاهز",
  pending_approval: "بانتظار الموافقة", approved: "معتمد", rejected: "مرفوض", archived: "مؤرشف",
};
export const PSTATUS = { scheduled: "مجدول", publishing: "جارٍ النشر", needs_check: "يحتاج تحققًا قبل الإعادة", awaiting_manual: "بانتظار النشر اليدوي", published: "تم النشر", failed: "فشل", cancelled: "ملغى" };
export const PLATFORMS = { instagram: "إنستغرام", facebook: "فيسبوك", tiktok: "تيك توك", linkedin: "لينكدإن", youtube: "يوتيوب", x: "إكس" };
export const OBJECTIVES = { increase_orders: "زيادة الطلبات", brand_awareness: "الوعي بالعلامة", new_product: "إطلاق منتج جديد", engagement: "رفع التفاعل" };
export const TEMPLATE_LABELS = { offer_square: "عرض", quote_square: "معرفة", announcement_story: "ستوري", problem_solution_square: "مشكلة وحل", steps_square: "خطوات" };

export let toastSetter = () => {};
export let csrfToken = "";  // sent with every change; the server refuses changes without it (CSRF protection)
export let onUnauthorized = () => {};
export let currentUser = null;  // {username, role, ...} or null when the app runs without users
export const can = (level) => !currentUser || ({ editor: 1, reviewer: 2, admin: 3 }[currentUser.role] || 0) >= { edit: 1, approve: 2, admin: 3 }[level];
export async function api(path, opts = {}) {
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

/* like api() (headers, CSRF, an expired session goes to the login page) but the caller reads the response:
   for flows that answer some statuses themselves (e.g. 409 "in use, delete anyway?") */
export async function apiResponse(path, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const res = await fetch(API + path, {
    ...opts,
    headers: { ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(method !== "GET" && csrfToken ? { "X-CSRF-Token": csrfToken } : {}), ...(opts.headers || {}) },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  return res;
}

/* multipart upload (recordings, files) with the session's CSRF token; same error handling as api() */
export async function upload(path, formData) {
  const res = await fetch(API + path, { method: "POST", body: formData, headers: csrfToken ? { "X-CSRF-Token": csrfToken } : {} });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  if (!res.ok) { let d = res.statusText; try { const j = await res.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} toastSetter(d); throw new Error(d); }
  return res.json();
}

/* POST JSON, get a file back (generated audio): same headers and errors as api() */
export async function postBlob(path, body) {
  const res = await fetch(API + path, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", ...(csrfToken ? { "X-CSRF-Token": csrfToken } : {}) } });
  if (res.status === 401) { onUnauthorized(); throw new Error("سجّل الدخول أولًا"); }
  if (!res.ok) { let d = res.statusText; try { const j = await res.json(); d = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} toastSetter(d); throw new Error(d); }
  return res.blob();
}

export function DesignEngine({ tick }) {
  const [h] = useFetch("/designs/health", [tick]);
  if (!h || h.provider === "canva") return null;
  if (!h.pillow_ready && h.chromium_ok === false)
    return html`<p class="error">محرك التصميم غير جاهز على هذا الجهاز: ${h.arabic_shaping === "missing" ? "حزم العربية ناقصة (شغّل start.bat مرة واحدة)" : "لا يوجد خط عربي"}.</p>`;
  const engine = h.provider === "pillow" || h.chromium_ok === false ? "المحرك المدمج (بدون متصفح)" : h.chromium_ok ? "Chromium" : "تلقائي (Chromium أو المحرك المدمج)";
  return html`<p class="muted">محرك التصميم: ${engine} · محرك الصوت الآلي العام: ${h.voice ? ({ edge: "مجاني (edge-tts)", azure: "Azure", elevenlabs: "ElevenLabs" }[h.voice.split(":")[0]] || "") + " · " + h.voice.split(":")[1] : "غير مفعّل"} (لا يصف صوت فيديو بعينه؛ صوت المشروع من إعدادات العلامة) · لقطات الخلفية: ${h.footage || "غير مفعّلة (شغّل set-pixabay.bat)"}</p>`;
}

/* Loads that failed (network down, 5xx). Pages keep their spinner, so LoadErrors shows one banner with a retry
   button for all of them instead of an endless "loading" with no explanation. */
const failedLoads = new Set();
const loadsChanged = () => window.dispatchEvent(new Event("mos:loads-changed"));

export function useFetch(path, deps = []) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [tick, setTick] = useState(0);
  const token = useRef({});
  useEffect(() => {
    const me = token.current;
    if (!path) { setData(null); setError(null); return; }
    let live = true;
    api(path).then((d) => { if (!live) return; setData(d); setError(null); if (failedLoads.delete(me)) loadsChanged(); })
      .catch((err) => {
        if (!live || (err && err.message === "سجّل الدخول أولًا")) return;  // the login screen takes over
        setError(err); failedLoads.add(me); loadsChanged();
      });
    return () => { live = false; if (failedLoads.delete(me)) loadsChanged(); };
  }, [path, tick, ...deps]);
  useEffect(() => {
    const retry = () => { if (failedLoads.has(token.current)) setTick((t) => t + 1); };
    window.addEventListener("mos:retry-loads", retry);
    return () => window.removeEventListener("mos:retry-loads", retry);
  }, []);
  return [data, () => setTick((t) => t + 1), setData, error];
}

export function LoadErrors() {
  const [count, setCount] = useState(0);
  useEffect(() => {
    const update = () => setCount(failedLoads.size);
    window.addEventListener("mos:loads-changed", update);
    return () => window.removeEventListener("mos:loads-changed", update);
  }, []);
  if (!count) return null;
  return html`<div class="load-errors" role="alert">تعذّر تحميل بعض البيانات (انقطاع في الشبكة أو خطأ في الخادم).
    <button onClick=${() => window.dispatchEvent(new Event("mos:retry-loads"))}>إعادة المحاولة</button></div>`;
}

/* The project whose media library is open (media page + studio); remembered per browser. */
export const MEDIA_PROJECT_KEY = "media-project";
export const rememberedProject = () => { try { return localStorage.getItem(MEDIA_PROJECT_KEY) || ""; } catch { return ""; } };
export const rememberProject = (id) => { try { localStorage.setItem(MEDIA_PROJECT_KEY, id); } catch {} };
export const mediaPath = (pid) => (pid ? `/media?project_id=${pid}` : null);

export function ProjectPicker({ projects, value, onChange, extra }) {
  return html`<div class="field" style="flex:0 0 260px"><label>المشروع</label>
    <select value=${value} onChange=${(e) => onChange(e.target.value)}>
      ${(projects || []).map((p) => html`<option value=${p.id}>${p.name}</option>`)}
      ${extra}
    </select></div>`;
}

export function useMediaProject(projects, fromUrl) {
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

export function useHash() {
  const [hash, setHash] = useState(location.hash || "#/");
  useEffect(() => { const f = () => setHash(location.hash || "#/"); addEventListener("hashchange", f); return () => removeEventListener("hashchange", f); }, []);
  return hash.slice(1).split("/").filter(Boolean);
}

export const LOC = "ar-SA-u-ca-gregory-nu-latn";
export const fmtTime = (s) => new Date(s).toLocaleString(LOC, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
export const iso = (d) => d.toISOString().slice(0, 10);
export const addDays = (d, n) => new Date(d.getTime() + n * 864e5);
export const arDate = (s) => new Date(s + "T00:00:00Z").toLocaleDateString(LOC, { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

export function Badge({ status }) { return html`<span class=${"badge s-" + status}>${STATUS[status] || status}</span>`; }
export function Busy({ text }) { return html`<span class="muted"><span class="spin"></span>${text}</span>`; }

/* Where the picture must never be cut: click or drag the dot (or move it with the arrow keys), see right away how
   each post shape will crop it, and it is saved for every design and video that uses this picture. The crops use
   the same rule as both renderers (object-position / ImageOps.fit centring), so what you see is what is drawn. */
const FOCUS_CROPS = [["مربع 1:1", 1], ["فيد 4:5", 4 / 5], ["ستوري 9:16", 9 / 16], ["عريض 1.91:1", 1.91]];
const clamp01 = (v) => Math.min(1, Math.max(0, v));
export function FocusEditor({ media: m, onSaved }) {
  const [pt, setPt] = useState(m?.focus || null);
  const [state, setState] = useState("");
  const dragging = useRef(false);
  const timer = useRef(null);
  useEffect(() => { setPt(m?.focus || null); setState(""); }, [m?.id, (m?.focus || []).join(",")]);
  useEffect(() => () => clearTimeout(timer.current), []);
  if (!m || m.kind !== "image") return null;
  const at = (e) => { const r = e.currentTarget.getBoundingClientRect(); return [clamp01((e.clientX - r.left) / r.width), clamp01((e.clientY - r.top) / r.height)]; };
  const save = async (p) => {
    setState("saving");
    try { await api(`/media/${m.id}`, { method: "PATCH", body: { focus: p.map((v) => Math.round(v * 1000) / 1000) } }); setState("saved"); onSaved && onSaved(p); }
    catch { setState(""); }
  };
  const clear = async () => {
    setState("saving");
    try { await api(`/media/${m.id}`, { method: "PATCH", body: { clear_focus: true } }); setPt(null); setState(""); onSaved && onSaved(null); } catch { setState(""); }
  };
  const down = (e) => { e.currentTarget.setPointerCapture?.(e.pointerId); dragging.current = true; setPt(at(e)); };
  const move = (e) => { if (dragging.current) setPt(at(e)); };
  const up = (e) => { if (!dragging.current) return; dragging.current = false; const p = at(e); setPt(p); save(p); };
  const STEP = { ArrowLeft: [-0.02, 0], ArrowRight: [0.02, 0], ArrowUp: [0, -0.02], ArrowDown: [0, 0.02] };
  const key = (e) => { const d = STEP[e.key]; if (!d) return; e.preventDefault(); const c = pt || [0.5, 0.5]; setPt([clamp01(c[0] + d[0]), clamp01(c[1] + d[1])]); };
  // arrow presses move the dot at once; it is saved (and the post preview redrawn) once they stop
  const keyUp = (e) => { if (!STEP[e.key] || !pt) return; clearTimeout(timer.current); const p = pt; timer.current = setTimeout(() => save(p), 600); };
  const pos = pt ? `${(pt[0] * 100).toFixed(1)}% ${(pt[1] * 100).toFixed(1)}%` : "50% 50%";
  const src = `${API}/media/${m.id}/poster`;
  const where = pt ? `${Math.round(pt[0] * 100)}% أفقيًا، ${Math.round(pt[1] * 100)}% رأسيًا` : "غير محددة";
  return html`<div class="focus-editor">
    <div class="focus-wrap" tabIndex="0" role="slider" aria-label="نقطة التركيز في الصورة" aria-valuetext=${where}
      onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onKeyDown=${key} onKeyUp=${keyUp}>
      <img src=${src} alt="" draggable="false" />
      ${pt && html`<span class="focus-dot" style=${{ left: `${pt[0] * 100}%`, top: `${pt[1] * 100}%` }}></span>`}
    </div>
    <div class="focus-crops">${FOCUS_CROPS.map(([label, r]) => html`<figure><div style=${{ aspectRatio: String(r) }}><img src=${src} alt="" style=${{ objectPosition: pos }} /></div><figcaption>${label}</figcaption></figure>`)}</div>
    <p class="muted" style="max-height:none;font-size:13px">${state === "saving" ? "جارٍ الحفظ..." : state === "saved" ? "✓ اتحفظت: كل التصاميم والفيديوهات بتستخدمها"
      : pt ? "🎯 اسحب النقطة (أو استخدم الأسهم) لحد ما المعاينات الصغيرة تبيّن الجزء المهم كامل." : "🎯 اضغط أو اسحب على الجزء اللي لازم يفضل ظاهر (وجه، منتج، زر)."}
      ${pt && state !== "saving" && html` <a href="#" onClick=${(e) => { e.preventDefault(); clear(); }}>إزالة</a>`}</p>
  </div>`;
}

export function MediaPicker({ value, onChange, media: all }) {
  const media = (all || []).filter((m) => m.kind !== "audio" && (m.status !== "hold" || m.id === value));  // hold: never offered for a new pick
  if (!media.length) return null;
  const cur = media.find((m) => m.id === value);
  return html`<div class="field" style="flex:0 0 220px"><div class="row" style="gap:6px;align-items:center;flex-wrap:nowrap">
    ${cur && html`<img src=${`${API}/media/${cur.id}/poster`} alt="" style="width:34px;height:52px;object-fit:cover;border-radius:6px;border:1px solid var(--line)" />`}
    <select value=${value || ""} onChange=${(e) => onChange(e.target.value)} title="لقطة من التطبيق تظهر داخل هاتف في هذا المشهد">
      <option value="">📱 بدون لقطة تطبيق</option>
      ${media.map((m) => html`<option value=${m.id}>${m.kind === "video" ? "🎬" : "🖼️"} ${(m.description || m.filename).slice(0, 40)}</option>`)}
    </select></div></div>`;
}

export function LogoPicker({ value, onChange, media, pid, label, light }) {
  const images = (media || []).filter((m) => m.kind === "image" && (m.status !== "hold" || m.id === value));  // hold: never offered for a new pick
  return html`<div class="field" style="flex:0 0 240px"><label>${label || "الشعار"} (من <a href=${pid ? `#/media?p=${pid}` : "#/media"}>وسائط المشروع</a>)</label>
    <div class="row" style="gap:6px;align-items:center;flex-wrap:nowrap">
      ${value && html`<img src=${`${API}/media/${value}/poster`} alt="" style=${`height:38px;max-width:90px;object-fit:contain;border-radius:6px;background:${light ? "#0F2E2A" : "#0002"}`} />`}
      <select value=${value || ""} onChange=${(e) => onChange(e.target.value || null)}>
        <option value="">${light ? "تلقائي (يُكتشف من الوسائط)" : "بدون شعار"}</option>
        ${images.map((m) => html`<option value=${m.id}>${(m.description || m.filename).slice(0, 40)}</option>`)}
      </select></div></div>`;
}

export const METRIC_FIELDS = [["views", "المشاهدات"], ["reach", "الوصول"], ["likes", "الإعجابات"], ["comments", "التعليقات"], ["shares", "المشاركات"], ["saves", "الحفظ"]];

export function MetricsForm({ initial, video, onSave, onCancel }) {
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

export function MetricsLine({ m }) {
  if (!m) return null;
  const parts = METRIC_FIELDS.filter(([k]) => m[k] != null).map(([k, l]) => `${l} ${Number(m[k]).toLocaleString("en")}`);
  if (m.avg_watch_s != null) parts.push(`متوسط ${m.avg_watch_s} ث`);
  if (m.completion != null) parts.push(`أكملوه ${Math.round(m.completion * 100)}%`);
  return html`<p style="max-height:none;font-size:13px">${m.score != null ? html`<strong>التفاعل ${m.score}%</strong> · ` : ""}${parts.join(" · ")}</p>`;
}

export function LessonsBox({ lessons, onMake, busy, hint }) {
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

/* app.js owns these: the session (csrf token, user), the toast and what to do on 401 */
export const session = {
  setCsrf: (t) => { csrfToken = t || ""; },
  setUser: (u) => { currentUser = u || null; },
  setToast: (f) => { toastSetter = f; },
  setOnUnauthorized: (f) => { onUnauthorized = f; },
};
export const toast = (m, ok = false) => toastSetter(m, ok);
