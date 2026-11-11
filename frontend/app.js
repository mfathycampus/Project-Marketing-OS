import { render } from "preact";
import { useState, useEffect, useRef } from "preact/hooks";
import { html, API, STATUS, PSTATUS, PLATFORMS, OBJECTIVES, TEMPLATE_LABELS, toastSetter, currentUser, can, api,
  upload, postBlob, DesignEngine, useFetch, LoadErrors, mediaPath, useHash, LOC, fmtTime, iso, addDays, arDate, Badge, Busy, MediaPicker,
  LogoPicker, session } from "./lib.js";
import { Studio } from "./pages/studio.js";
import { MediaLibraryPage } from "./pages/media.js";
import { Results } from "./pages/results.js";
import { Home } from "./pages/home.js";
import { Autopilot } from "./pages/autopilot.js";
import { Login, Users, Audit, Account } from "./pages/account.js";
import { SystemStatus } from "./pages/system.js";
import { Quality, approvePath } from "./pages/quality.js";
import { VoiceStudio } from "./pages/voice.js";
import { Comments } from "./pages/comments.js";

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
  const tabs = [["autopilot", "الطيار الآلي"], ["approvals", "للاعتماد"], ["comments", "التعليقات"], ["voice", "صوتي"], ["campaigns", "الحملات"], ["calendar", "التقويم"], ["publish", "النشر"], ["results", "النتائج"], ["brand", "هوية العلامة"]];
  const cur = tab || "autopilot";
  const readAlert = async (alert) => { await api(`/projects/${id}/alerts/${alert.id}/read`, { method: "POST" }); reloadAlerts(); };
  return html`<h1>${project ? project.name : "..."}</h1>
    ${currentUser && currentUser.role !== "admin" && html`<${RoleNotice} role=${currentUser.role} />`}
    ${project && project.status === "archived" && html`<p class="role-note" style="border-inline-start-color:var(--warn)">هذا المشروع مؤرشف: لا يُنشر له شيء والطيار الآلي متوقف. استعده من قائمة المشاريع ← «عرض المشاريع المؤرشفة».</p>`}
    ${alerts?.length ? html`<div class="global-alert-strip">${alerts.slice(0, 3).map((a) => html`<div><strong>${a.title}</strong><span>${a.reason}</span><button onClick=${() => readAlert(a)}>تمت القراءة</button></div>`)}</div>` : null}
    <div class="tabs">${tabs.map(([k, l]) => html`<button class=${cur === k ? "on" : ""} onClick=${() => (location.hash = `#/p/${id}/${k}`)}>${l}</button>`)}</div>
    ${cur === "autopilot" && html`<${Autopilot} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), PLATFORMS, arDate, can }} />`}
    ${cur === "voice" && html`<${VoiceStudio} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), upload, postBlob, can }} />`}
    ${cur === "approvals" && html`<${Approvals} pid=${id} />`}
    ${cur === "comments" && html`<${Comments} pid=${id} />`}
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
  /* A campaign job keeps running on the server even if the browser stops waiting, so the page never calls it a
     failure on its own clock: it follows the job, survives a reload (job id kept per project), and after a long
     wait says "still running" instead of inviting a second, paid, submission. */
  const pendingKey = `mos.pendingCampaign.${pid}`;
  const remember = (id) => { try { id ? localStorage.setItem(pendingKey, id) : localStorage.removeItem(pendingKey); } catch {} };
  const [waitNote, setWaitNote] = useState("");
  const mounted = useRef(true);
  useEffect(() => () => { mounted.current = false; }, []);  // leaving the page stops waiting; the id stays for later
  const follow = async (jobId, resumed = false) => {
    setBusy(true);
    const started = Date.now();
    try {
      while (mounted.current && Date.now() - started < 15 * 60 * 1000) {
        let state = null;
        try { state = await api(`/projects/${pid}/campaign-jobs/${jobId}`); } catch (err) {
          if (/not found|غير موجود/i.test(err.message || "")) { remember(null); return; }  // stale id from an old session
        }
        if (!mounted.current) return;
        if (state && state.status === "completed" && state.campaign_id) {
          remember(null);
          if (resumed) toastSetter("اكتملت الحملة التي كانت قيد الإنشاء، وهي الآن في «الحملات السابقة».", true);
          else location.hash = `#/p/${pid}/c/${state.campaign_id}`;
          return;
        }
        if (state && state.status === "failed") { remember(null); toastSetter(state.error || "تعذر إنشاء الحملة", false); return; }
        if (Date.now() - started > 90 * 1000) setWaitNote("ما زالت الحملة قيد الإنشاء على الخادم. يمكنك مغادرة الصفحة؛ ستظهر في «الحملات السابقة» عند اكتمالها.");
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
      if (mounted.current) toastSetter("ما زالت الحملة قيد الإنشاء؛ ستظهر في «الحملات السابقة» عند اكتمالها. لا داعي لإعادة الإرسال.", true);
    } finally { if (mounted.current) { setBusy(false); setWaitNote(""); reload(); } }
  };
  useEffect(() => { let id = null; try { id = localStorage.getItem(pendingKey); } catch {} if (id) follow(id, true); }, [pid]);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    let job;
    try {
      const body = { ...f, duration_days: +f.duration_days, post_count: +f.post_count, video_count: Math.min(+f.video_count || 0, +f.post_count), tone: f.tone || null };
      job = await api(`/projects/${pid}/campaigns`, { method: "POST", headers: { "X-Async": "true", "Idempotency-Key": crypto.randomUUID() }, body });
    } catch (err) { toastSetter(err.message || "تعذر إنشاء الحملة", false); setBusy(false); return; }
    remember(job.job_id);
    await follow(job.job_id);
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
      ${waitNote && html`<p class="muted">${waitNote}</p>`}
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

const LOOKS = [["paper", "أبيض", "#ffffff"], ["cream", "كريمي", "#fbf5ea"], ["tint", "فاتح بلون العلامة", "#e7f1ef"],
  ["sun", "اللون الثانوي", "#f2b84b"], ["frame", "إطار", "#ffffff"], ["classic", "داكن (القديم)", "#0b3b36"]];
const SIZES = [["instagram_feed", "إنستغرام 4:5"], ["instagram", "مربع"], ["instagram_story", "ستوري 9:16"], ["linkedin", "لينكدإن"]];
const TEXTS = { description: "وصف قصير", eyebrow: "كلمة فوق العنوان", price: "السعر", label: "شارة صغيرة", before: "قبل", after: "بعد",
  step_1: "الخطوة 1", step_2: "الخطوة 2", step_3: "الخطوة 3" };
const TEXTS_OF = { offer_square: ["eyebrow", "description", "price", "label"], quote_square: ["eyebrow", "description", "label"],
  announcement_story: ["eyebrow", "description", "label"], problem_solution_square: ["eyebrow", "before", "after"],
  steps_square: ["eyebrow", "description", "step_1", "step_2", "step_3"] };

/* Why the post looks the way it does: what was picked automatically and what the reviewer chose. */
function whyText(d) {
  const look = LOOKS.find((l) => l[0] === d.look);
  const why = [`القالب: ${TEMPLATE_LABELS[d.template_key] || d.template_key || "—"}`];
  if (look) why.push(`الشكل: ${look[1]}${d.look_chosen ? "" : " (اتختار تلقائيًا علشان ما يتكررش مع المنشورات اللي قبله)"}`);
  if (d.fields?.image_media_id) why.push(d.image_selection === "automatic" ? "الصورة اتختارت تلقائيًا من مكتبتك لأنها أقرب لكلام المنشور" : "الصورة: اختيارك");
  return why.join(" · ");
}

function EditModal({ it, pid, onClose, onSaved }) {
  const isVideo = it.media_type === "video";
  const d = it.design || {};
  const lines = (k) => (d[k] || []).join("\n");
  const [f, setF] = useState({ headline: it.headline, caption: it.caption, cta: it.cta, planned_date: it.planned_date || "", image_media_id: d.fields?.image_media_id || "",
    look: d.look || "", template_key: d.template_key || "offer_square", fields: { ...(d.fields || {}) },
    video_scenes: lines("video_scenes"), video_broll: lines("video_broll"), video_media: [...(d.video_media || [])],
    video_stats: [...(d.video_stats || [])], video_compare: [...(d.video_compare || [])] });
  const [media] = useFetch(mediaPath(pid));
  const [size, setSize] = useState("instagram_feed");
  const [shot, setShot] = useState("");
  const [busy, setBusy] = useState("");
  const split = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 6);
  const body = () => {
    const b = { headline: f.headline, caption: f.caption, cta: f.cta, planned_date: f.planned_date || null, image_media_id: f.image_media_id || null,
      template_key: f.template_key, fields: Object.fromEntries((TEXTS_OF[f.template_key] || []).map((k) => [k, f.fields[k] || ""])) };
    if (f.look) b.look = f.look;
    if (isVideo) {
      Object.assign(b, { video_scenes: split(f.video_scenes), video_broll: split(f.video_broll) });
      b.video_media = b.video_scenes.map((_, i) => f.video_media[i] || "");
      b.video_stats = b.video_scenes.map((_, i) => f.video_stats[i] || "");
      b.video_compare = b.video_scenes.map((_, i) => f.video_compare[i] || "");
    }
    return b;
  };
  const preview = async (next = f, sz = size) => {
    setBusy("preview");
    try { const blob = await postBlob(`/content-items/${it.id}/preview`, { ...body(), ...(next.look ? { look: next.look } : {}), platform: sz }); setShot(URL.createObjectURL(blob)); }
    catch {} finally { setBusy(""); }
  };
  useEffect(() => { preview(); }, []);
  const pickLook = (k) => { const n = { ...f, look: k }; setF(n); preview(n); };
  const save = async (e, redesign) => {
    e && e.preventDefault();
    setBusy("save");
    try {
      await api(`/content-items/${it.id}`, { method: "PATCH", body: body() });
      if (redesign && !isVideo) { await api(`/content-items/${it.id}/design`, { method: "POST" }); toastSetter("اتحفظ واتعمل التصميم الجديد ✓", true); }
      else toastSetter(isVideo && redesign ? "اتحفظ ✓ اضغط «إعادة التصميم» على البطاقة علشان الفيديو يتعمل من جديد" : "اتحفظ ✓", true);
      onSaved();
    } catch {} finally { setBusy(""); }
  };
  const setText = (k, v) => setF({ ...f, fields: { ...f.fields, [k]: v } });
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><form class="box editor" onSubmit=${(e) => save(e, true)}>
    <div class="ap-row"><h2>تعديل المنشور</h2><button type="button" onClick=${onClose}>✕</button></div>
    <p class="muted why">${whyText(d)}</p>
    <div class="editor-grid">
      <div class="editor-preview">
        <div class="actions" style="margin-bottom:6px">${SIZES.map(([k, l]) => html`<button type="button" class=${size === k ? "on chip-btn" : "chip-btn"} onClick=${() => { setSize(k); preview(f, k); }}>${l}</button>`)}</div>
        <div class="shot">${shot ? html`<img src=${shot} alt="معاينة" />` : ""}${busy === "preview" && html`<div class="shot-busy"><${Busy} text="بيرسم المعاينة..." /></div>`}</div>
        <button type="button" disabled=${!!busy} onClick=${() => preview()}>↻ حدّث المعاينة</button>
        <span class="muted" style="font-size:13px"> المعاينة ما بتحفظش حاجة.</span>
      </div>
      <div>
        <label>الشكل</label>
        <div class="looks">${LOOKS.map(([k, l, c]) => html`<button type="button" class=${"look" + ((f.look || d.look) === k ? " on" : "")} onClick=${() => pickLook(k)}>
          <i style=${`background:${c}${k === "frame" ? ";outline:3px solid var(--brand);outline-offset:-6px" : ""}`}></i>${l}</button>`)}</div>
        <p><label>القالب</label><select value=${f.template_key} onChange=${(e) => setF({ ...f, template_key: e.target.value })}>
          ${Object.entries(TEMPLATE_LABELS).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></p>
        <p><label>العنوان (حتى 60 حرفًا)</label><input maxlength="60" required value=${f.headline} onInput=${(e) => setF({ ...f, headline: e.target.value })} /></p>
        ${(TEXTS_OF[f.template_key] || []).map((k) => html`<p><label>${TEXTS[k]}</label><input maxlength="140" value=${f.fields[k] || ""} onInput=${(e) => setText(k, e.target.value)} /></p>`)}
        <p><label>زر الدعوة</label><input maxlength="100" value=${f.cta} onInput=${(e) => setF({ ...f, cta: e.target.value })} /></p>
        ${!isVideo && html`<p><label>الصورة داخل التصميم</label><select value=${f.image_media_id} onChange=${(e) => setF({ ...f, image_media_id: e.target.value })}><option value="">بدون صورة</option>${(media || []).filter((m) => m.kind === "image").map((m) => html`<option value=${m.id}>${(m.description || m.filename).slice(0, 60)} · ${m.width}×${m.height}</option>`)}</select></p>`}
        <p><label>نص المنشور</label><textarea value=${f.caption} onInput=${(e) => setF({ ...f, caption: e.target.value })}></textarea></p>
        <p><label>تاريخ النشر</label><input type="date" value=${f.planned_date} onInput=${(e) => setF({ ...f, planned_date: e.target.value })} /></p>
      </div>
    </div>
    ${isVideo && html`<details class="card" open><summary><b>مشاهد الفيديو</b></summary>
      <p><label>مشهد في كل سطر (حتى 6). حط *نجمتين* حوالين الكلمة المهمة</label><textarea rows="4" value=${f.video_scenes} onInput=${(e) => setF({ ...f, video_scenes: e.target.value })}></textarea></p>
      <p><label>لكل مشهد (اختياري): رقم متحرك زي 5|ساعات توفرها، ومقارنة زي يدوي|تلقائي، وتسجيل من مكتبتك</label>
        ${f.video_scenes.split("\n").filter((x) => x.trim()).slice(0, 6).map((sc, i) => html`<div class="row" style="align-items:center;margin-bottom:6px">
          <span class="muted" style="flex:1;min-width:120px">${i + 1}. ${sc.slice(0, 40)}</span>
          <input style="flex:0 0 170px" value=${f.video_stats[i] || ""} placeholder="رقم|وصف" onInput=${(e) => { const vs = [...f.video_stats]; vs[i] = e.target.value; setF({ ...f, video_stats: vs }); }} />
          <input style="flex:0 0 190px" value=${f.video_compare[i] || ""} placeholder="قبل|بعد" onInput=${(e) => { const vc = [...f.video_compare]; vc[i] = e.target.value; setF({ ...f, video_compare: vc }); }} />
          <${MediaPicker} value=${f.video_media[i]} media=${media} onChange=${(v) => { const vm = [...f.video_media]; vm[i] = v; setF({ ...f, video_media: vm }); }} /></div>`)}</p>
      <p><label>لقطات خلفية (للأشكال الداكنة): كلمات بحث إنجليزية، سطر لكل مشهد</label><textarea rows="3" dir="ltr" value=${f.video_broll} onInput=${(e) => setF({ ...f, video_broll: e.target.value })}></textarea></p>
    </details>`}
    <div class="actions sticky-actions">
      <button class="primary" disabled=${!!busy}>${busy === "save" ? html`<${Busy} text="بيحفظ ويصمم..." />` : isVideo ? "حفظ" : "حفظ وإعادة التصميم"}</button>
      <button type="button" disabled=${!!busy} onClick=${(e) => save(e, false)}>حفظ بس</button>
      <button type="button" onClick=${onClose}>إلغاء</button></div>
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

/* ---------- Approvals: everything waiting for a decision, from any campaign ---------- */
function Approvals({ pid }) {
  const [items, reloadI] = useFetch(`/projects/${pid}/approvals`);
  const [pubs, reloadP] = useFetch(`/projects/${pid}/publications`);
  const [edit, setEdit] = useState(null);
  const reload = () => { reloadI(); reloadP(); };
  if (!items) return html`<${Busy} text="تحميل..." />`;
  if (!items.length) return html`<div class="card"><p class="check ok">✓ مفيش حاجة مستنية اعتمادك في المشروع ده.</p></div>`;
  const pubsOf = (id) => (pubs || []).filter((p) => p.content_item_id === id && p.status !== "cancelled");
  return html`<p class="muted">${items.length} منشور مستني قرارك، الأقرب موعدًا الأول. بعد الاعتماد بيتجدول تلقائيًا.</p>
    <div class="grid">${items.map((it) => html`<div key=${it.id}><p class="muted" style="margin:0 0 4px;font-size:13px">${it.campaign_name}</p>
      <${ItemCard} it=${it} pubs=${pubsOf(it.id)} reload=${reload} onEdit=${setEdit} /></div>`)}</div>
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
          : html`<a href=${p.image ? p.image.url.replace("/api/v1", API) : `${API}/content-items/${p.content_item_id}/design/image`}
              download=${`${p.platform}-${p.id.slice(0, 8)}${p.image?.width ? `-${p.image.width}x${p.image.height}` : ""}.png`}>
              <button type="button">تنزيل الصورة${p.image?.width ? ` (${p.image.width}×${p.image.height})` : ""}</button></a>`}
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
    ["#/media", "مكتبة الوسائط", "🖼", here.startsWith("media")]];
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
