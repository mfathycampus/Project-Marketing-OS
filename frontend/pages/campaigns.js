/* Campaigns: the list and new-campaign form, a campaign's posts (review, edit, platforms, schedule), approvals. */
import { useState, useEffect, useRef } from "preact/hooks";
import { html, API, STATUS, PSTATUS, PLATFORMS, OBJECTIVES, TEMPLATE_LABELS, toastSetter, can, api, postBlob, upload,
  DesignEngine, useFetch, mediaPath, fmtTime, iso, arDate, Badge, Busy, MediaPicker, FocusEditor, session } from "../lib.js";
import { Quality, approvePath } from "./quality.js";

/* ---------- Campaigns ---------- */
export function Campaigns({ pid }) {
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

export function ScheduleEditor({ pub, onDone }) {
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
  const [mode, setMode] = useState(PREVIEW_MODES.some((m) => m.key === it.platform) ? it.platform : "instagram_feed");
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
    <div class="preview-stage"><div class="preview-frame" style=${{ aspectRatio: String(current.ratio), "--r": String(current.ratio) }}><img src=${image} alt="" /><span class="safe-zone"></span><span class="preview-ratio">${current.source}</span></div></div>
    ${warnings.length ? html`<div class="preview-warnings"><strong>تنبيهات هذه النسبة</strong><ul>${warnings.map((w) => html`<li>${w}</li>`)}</ul></div>` : html`<p class="preview-ok">لا توجد تحذيرات لهذه النسبة.</p>`}
    <div class="preview-meta"><span>القالب: ${TEMPLATE_LABELS[it.design?.template_key] || it.design?.template_key || "افتراضي"}</span><span>العنوان: ${it.headline.length} حرف</span><span>النص: ${it.caption.length} حرف</span></div>
  </div></div>`;
}

/* ---------- Campaign review ---------- */
const VOICEOVER_OK = ["ai_generated", "draft", "design_pending", "design_ready", "pending_approval"];

/* his own audio file (mp3, m4a, wav...) as the voice of the whole video: uploading it makes the video again */
function VoiceoverRow({ it, busy, setBusy, reload }) {
  const input = useRef(null);
  const vo = it.design?.voiceover;
  const send = async (file) => {
    if (!file) return;
    setBusy(true);
    try {
      const fd = new FormData(); fd.append("file", file);
      await upload(`/content-items/${it.id}/voiceover`, fd);
      toastSetter("اتحفظ الصوت ✓ الفيديو بيتعمل من جديد بيه، وهيرجع للموافقة لوحده", true); reload();
    } catch {} finally { setBusy(false); if (input.current) input.current.value = ""; }
  };
  const remove = async () => {
    setBusy(true);
    try { await api(`/content-items/${it.id}/voiceover`, { method: "DELETE" }); toastSetter("اتشال الصوت المرفوع ✓ الفيديو بيتعمل بالصوت المعتاد", true); reload(); }
    catch {} finally { setBusy(false); }
  };
  return html`<div class="actions" style="margin-bottom:8px">
    <input ref=${input} type="file" accept="audio/*,.mp3,.m4a,.wav,.ogg,.aac,.opus,.webm" style="display:none" onChange=${(e) => send(e.target.files[0])} />
    <button disabled=${busy} title="ملف صوت واحد للفيديو كله (حتى 3 دقائق) بدل الصوت الحالي، ويتعاد توليد الفيديو بيه"
      onClick=${() => input.current && input.current.click()}>🔊 ${vo ? "تغيير الصوت المرفوع" : "رفع صوت للفيديو"}</button>
    ${vo && html`<span class="badge">صوت مرفوع${vo.name ? `: ${vo.name}` : ""} · ${Math.round((vo.ms || 0) / 1000)} ث</span>
      <audio src=${`${API}/content-items/${it.id}/voiceover?k=${encodeURIComponent(vo.key || "")}`} controls preload="none" style="height:32px;max-width:220px"></audio>
      <button disabled=${busy} onClick=${remove}>إزالته والرجوع للصوت المعتاد</button>`}
  </div>`;
}
function ItemCard({ it, pubs, reload, onEdit, pid }) {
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
      ${it.media_type === "video" && it.status === "pending_approval" && html`<a class="btn" href=${`#/p/${pid}/voice`}
        title="لو كلمة مش واضحة: سجّل سطرها بصوتك من «صوتي» وأعد إنتاج الفيديو">🎙 سجّل سطوره بصوتي</a>`}
    </div>
    ${it.media_type === "video" && VOICEOVER_OK.includes(it.status) && html`<${VoiceoverRow} it=${it} busy=${busy} setBusy=${setBusy} reload=${reload} />`}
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
      ${it.status === "approved" && can("approve") && !pubs.some((p) => ["published", "publishing", "needs_check"].includes(p.status)) && html`<button disabled=${busy} title="يسحب المنشور من الاعتماد، يلغي جدولته، يعيد إنتاجه بقالب وصوت المشروع الحاليين، ويرجّعه للاعتماد"
        onClick=${() => act(`/content-items/${it.id}/rerender`)}>إعادة إنتاج ويرجع للاعتماد</button>`}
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
    look: d.look || "", template_key: d.template_key || "offer_square", fields: { ...(d.fields || {}) }, video_template: d.video_template || "",
    video_scenes: lines("video_scenes"), video_broll: lines("video_broll"), video_media: [...(d.video_media || [])],
    video_stats: [...(d.video_stats || [])], video_compare: [...(d.video_compare || [])] });
  const [media] = useFetch(mediaPath(pid));
  const [bb] = useFetch(isVideo ? `/projects/${pid}/brand-brain` : null);
  const projectVt = (bb?.video_templates || []).find((t) => t.key === (bb?.brand?.video_template || "classic"));
  const [size, setSize] = useState("instagram_feed");
  const [shot, setShot] = useState("");
  const [busy, setBusy] = useState("");
  const split = (t) => t.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 6);
  const body = () => {
    const b = { headline: f.headline, caption: f.caption, cta: f.cta, planned_date: f.planned_date || null, image_media_id: f.image_media_id || null,
      template_key: f.template_key, fields: Object.fromEntries((TEXTS_OF[f.template_key] || []).map((k) => [k, f.fields[k] || ""])) };
    if (f.look) b.look = f.look;
    if (isVideo) {
      Object.assign(b, { video_scenes: split(f.video_scenes), video_broll: split(f.video_broll), video_template: f.video_template });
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
      if (redesign && isVideo) {  // minutes of work: made in the background, back for approval by itself
        const r = await api(`/content-items/${it.id}/rerender`, { method: "POST" });
        toastSetter(r.resubmit ? "اتحفظ ✓ الفيديو بيتعمل من جديد وهيرجع للموافقة لوحده لما يخلص" : "اتحفظ ✓ الفيديو بيتعمل من جديد", true);
      } else if (redesign && it.status === "pending_approval") {  // withdrawn for the new design, then back to approval
        await api(`/content-items/${it.id}/rerender`, { method: "POST" }); toastSetter("اتحفظ ✓ التصميم الجديد بيتعمل وهيرجع للموافقة لوحده", true);
      } else if (redesign) { await api(`/content-items/${it.id}/design`, { method: "POST" }); toastSetter("اتحفظ واتعمل التصميم الجديد ✓", true); }
      else toastSetter("اتحفظ ✓", true);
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
        ${isVideo && html`<p><label>قالب الفيديو</label><select value=${f.video_template} onChange=${(e) => setF({ ...f, video_template: e.target.value })}>
          <option value="">زي إعدادات المشروع${projectVt ? ` (${projectVt.label})` : ""}</option>
          ${(bb?.video_templates || []).map((t) => html`<option value=${t.key} title=${t.description}>${t.label}</option>`)}</select>
          <span class="muted" style="font-size:13px">بيتطبق لما تضغط «حفظ وإعادة توليد الفيديو».</span></p>`}
        <p><label>${isVideo ? "قالب التصميم (الغلاف والمعاينة)" : "القالب"}</label><select value=${f.template_key} onChange=${(e) => setF({ ...f, template_key: e.target.value })}>
          ${Object.entries(TEMPLATE_LABELS).map(([k, l]) => html`<option value=${k}>${l}</option>`)}</select></p>
        <p><label>العنوان (حتى 60 حرفًا)</label><input maxlength="60" required value=${f.headline} onInput=${(e) => setF({ ...f, headline: e.target.value })} /></p>
        ${(TEXTS_OF[f.template_key] || []).map((k) => html`<p><label>${TEXTS[k]}</label><input maxlength="140" value=${f.fields[k] || ""} onInput=${(e) => setText(k, e.target.value)} /></p>`)}
        <p><label>زر الدعوة</label><input maxlength="100" value=${f.cta} onInput=${(e) => setF({ ...f, cta: e.target.value })} /></p>
        ${!isVideo && html`<p><label>الصورة داخل التصميم</label><select value=${f.image_media_id} onChange=${(e) => setF({ ...f, image_media_id: e.target.value })}><option value="">بدون صورة</option>${(media || []).filter((m) => m.kind === "image").map((m) => html`<option value=${m.id}>${(m.description || m.filename).slice(0, 60)} · ${m.width}×${m.height}</option>`)}</select></p>`}
        ${!isVideo && f.image_media_id && html`<${FocusEditor} media=${(media || []).find((m) => m.id === f.image_media_id)} onSaved=${() => preview()} />`}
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
      <button class="primary" disabled=${!!busy}>${busy === "save" ? html`<${Busy} text="بيحفظ ويصمم..." />` : isVideo ? "حفظ وإعادة توليد الفيديو" : "حفظ وإعادة التصميم"}</button>
      <button type="button" disabled=${!!busy} onClick=${(e) => save(e, false)}>حفظ بس</button>
      <button type="button" onClick=${onClose}>إلغاء</button></div>
  </form></div>`;
}

export function CampaignPage({ pid, cid }) {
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
    <div class="grid">${c.items.map((it) => html`<${ItemCard} key=${it.id} it=${it} pubs=${pubsOf(it.id)} reload=${reload} onEdit=${setEdit} pid=${pid} />`)}</div>
    ${edit && html`<${EditModal} it=${edit} pid=${pid} onClose=${() => setEdit(null)} onSaved=${() => { setEdit(null); reload(); }} />`}`;
}

/* ---------- Approvals: everything waiting for a decision, from any campaign ---------- */
export function Approvals({ pid }) {
  const [items, reloadI] = useFetch(`/projects/${pid}/approvals`);
  const [pubs, reloadP] = useFetch(`/projects/${pid}/publications`);
  const [edit, setEdit] = useState(null);
  const reload = () => { reloadI(); reloadP(); };
  const making = (items || []).some((i) => i.status === "design_pending");  // made again from here: refresh until back
  useEffect(() => { if (!making) return; const t = setInterval(reloadI, 4000); return () => clearInterval(t); }, [making]);
  if (!items) return html`<${Busy} text="تحميل..." />`;
  if (!items.length) return html`<div class="card"><p class="check ok">✓ مفيش حاجة مستنية اعتمادك في المشروع ده.</p></div>`;
  const pubsOf = (id) => (pubs || []).filter((p) => p.content_item_id === id && p.status !== "cancelled");
  return html`<p class="muted">${items.length} منشور مستني قرارك، الأقرب موعدًا الأول. بعد الاعتماد بيتجدول تلقائيًا.</p>
    <div class="grid">${items.map((it) => html`<div key=${it.id}><p class="muted" style="margin:0 0 4px;font-size:13px">${it.campaign_name}</p>
      <${ItemCard} it=${it} pubs=${pubsOf(it.id)} reload=${reload} onEdit=${setEdit} pid=${pid} /></div>`)}</div>
    ${edit && html`<${EditModal} it=${edit} pid=${pid} onClose=${() => setEdit(null)} onSaved=${() => { setEdit(null); reload(); }} />`}`;
}
