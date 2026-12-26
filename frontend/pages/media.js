/* Media library page: each project's screenshots, recordings, logos and music. */
import { useState, useEffect } from "preact/hooks";
import { html, API, api, apiResponse, FocusEditor, csrfToken, toastSetter, Busy, PLATFORMS, ProjectPicker, mediaPath, rememberedProject, useFetch, useMediaProject } from "../lib.js";

/* Manual post from a finished library file: caption + platforms + planned time,
   no AI generation and no re-processing; lands pending approval like any post. */
function ManualPostForm({ pid, media, onDone }) {
  const [caption, setCaption] = useState("");
  const [headline, setHeadline] = useState(media.description || "");
  const [platforms, setPlatforms] = useState(["instagram", "facebook"]);
  const [plannedDate, setPlannedDate] = useState("");
  const [plannedTime, setPlannedTime] = useState("19:00");
  const [busy, setBusy] = useState(false);
  const toggle = (p) => setPlatforms(platforms.includes(p) ? platforms.filter((x) => x !== p) : [...platforms, p]);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const r = await api(`/projects/${pid}/manual-content`, { method: "POST", body: {
        media_id: media.id, caption, headline, platforms,
        planned_date: plannedDate || null, planned_time: plannedDate ? plannedTime : null } });
      const warns = (r.checks || []).flatMap((c) => [...(c.errors || []), ...(c.warnings || [])]);
      toastSetter(`أُنشئ المنشور بانتظار الاعتماد${warns.length ? " · تنبيه: " + warns.join("؛ ") : ""}`, true);
      location.hash = `#/p/${pid}/c/${r.campaign_id}`;
      onDone();
    } catch (err) { toastSetter(err.message || String(err)); } finally { setBusy(false); }
  };
  return html`<form onSubmit=${submit} style="margin-top:8px">
    <p class="muted" style="max-height:none">منشور يدوي من هذا الملف كما هو: بلا توليد ذكاء اصطناعي وبلا إعادة معالجة. يُنشأ بانتظار الاعتماد، ثم تعتمده وتجدوله كأي منشور.</p>
    <input maxlength="300" placeholder="العنوان" value=${headline} onInput=${(e) => setHeadline(e.target.value)} />
    <textarea rows="4" maxlength="5000" required placeholder="الكابشن" value=${caption} onInput=${(e) => setCaption(e.target.value)}></textarea>
    <div class="row" style="flex-wrap:wrap;gap:8px">${Object.entries(PLATFORMS).map(([p, label]) => html`
      <label key=${p}><input type="checkbox" checked=${platforms.includes(p)} onChange=${() => toggle(p)} /> ${label}</label>`)}</div>
    <div class="row">
      <div class="field"><label>تاريخ النشر المخطط</label><input type="date" value=${plannedDate} onInput=${(e) => setPlannedDate(e.target.value)} /></div>
      <div class="field"><label>الوقت</label><input type="time" value=${plannedTime} onInput=${(e) => setPlannedTime(e.target.value)} /></div>
    </div>
    <div class="actions"><button class="primary" disabled=${busy || !platforms.length || !caption.trim()}>${busy ? html`<${Busy} text="جارٍ الإنشاء..." />` : "إنشاء منشور للاعتماد"}</button>
    <button type="button" onClick=${onDone}>إلغاء</button></div>
  </form>`;
}

export function MediaLibraryPage({ fromUrl }) {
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
  const [upFeature, setUpFeature] = useState("");
  const [featureFilter, setFeatureFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [manualFor, setManualFor] = useState(null);
  const [busy, setBusy] = useState(false);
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
        fd.append("feature", upFeature.trim());
        if (!unassignedView) fd.append("project_id", pid);
        const res = await fetch(`${API}/media`, { method: "POST", body: fd, headers: { "X-CSRF-Token": csrfToken } });
        if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(`${f.name}: ${d}`); }
      }
      setDesc(""); setUpFeature(""); e.target.reset(); reload();
    } finally { setBusy(false); }
  };
  const save = async (m, description) => { if (description !== m.description) { await api(`/media/${m.id}`, { method: "PATCH", body: { description } }); reload(); } };
  const saveFeature = async (m, feature) => { feature = feature.trim(); if (feature !== (m.feature || "")) { await api(`/media/${m.id}`, { method: "PATCH", body: { feature } }); reload(); } };
  const toggleHold = async (m) => {
    const status = m.status === "hold" ? "active" : "hold";
    await api(`/media/${m.id}`, { method: "PATCH", body: { status } });
    toastSetter(status === "hold" ? "وُضعت على الانتظار: لن تُختار تلقائيًا في أي منشور أو فيديو" : "فُعّلت: صارت متاحة للاختيار التلقائي", true);
    reload();
  };
  const del = async (m) => {
    if (!confirm("حذف هذه اللقطة من المكتبة؟")) return;
    const res = await apiResponse(`/media/${m.id}`, { method: "DELETE" });
    if (res.status === 409) {
      const body = await res.json().catch(() => ({}));
      const refs = body?.detail?.references || [];
      const msg = refs.length ? `هذه اللقطة مستخدمة في ${refs.length} موضع (شعار مشروع أو منشور). حذفها سيزيلها من هناك أيضًا. تأكيد الحذف؟`
                               : "هذه اللقطة مستخدمة في مكان آخر. حذفها سيزيلها من هناك أيضًا. تأكيد الحذف؟";
      if (!confirm(msg)) return;
      const res2 = await apiResponse(`/media/${m.id}?force=true`, { method: "DELETE" });
      if (!res2.ok) { let d = res2.statusText; try { d = (await res2.json()).detail; } catch {} toastSetter(typeof d === "string" ? d : JSON.stringify(d)); return; }
    } else if (!res.ok) {
      let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(typeof d === "string" ? d : JSON.stringify(d)); return;
    }
    reload();
  };
  const projectName = (projects || []).find((p) => p.id === pid)?.name || "";
  const features = [...new Set((items || []).map((m) => m.feature).filter(Boolean))].sort();
  const shown = (items || []).filter((m) =>
    (statusFilter === "all" || (m.status || "active") === statusFilter) &&
    (!featureFilter || (featureFilter === "__none__" ? !m.feature : m.feature === featureFilter)));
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
        <div class="field"><label>الخاصية (feature)</label><input value=${upFeature} maxlength="80" onInput=${(e) => setUpFeature(e.target.value)} placeholder="مثال: guide أو record-me" /></div>
        <button class="primary" disabled=${busy || !pid}>${busy ? html`<${Busy} text="جارٍ الرفع..." />` : `رفع إلى ${projectName || "المشروع"}`}</button>
      </div>
    </form>`}
    <div class="card"><div class="row" style="align-items:end">
      <div class="field"><label>فلتر الخاصية</label>
        <select value=${featureFilter} onChange=${(e) => setFeatureFilter(e.target.value)}>
          <option value="">كل الخصائص</option>
          ${features.map((f) => html`<option value=${f}>${f}</option>`)}
          <option value="__none__">بدون خاصية</option>
        </select></div>
      <div class="field"><label>فلتر الحالة</label>
        <select value=${statusFilter} onChange=${(e) => setStatusFilter(e.target.value)}>
          <option value="all">الكل</option>
          <option value="active">مفعّلة فقط</option>
          <option value="hold">على الانتظار (hold) فقط</option>
        </select></div>
      <p class="muted" style="flex:1;margin:0">المعروض ${shown.length} من ${(items || []).length}. العنصر على الانتظار (hold) يبقى في المكتبة لكنه لا يُعرض على Claude ولا يُختار تلقائيًا في أي منشور أو فيديو حتى تفعّله.</p>
    </div></div>
    <p class="muted">لتثبيت نقطة التركيز: اضغط مباشرة على وجه الشخص أو المنتج أو الجزء الذي يجب الحفاظ عليه عند القص. تظهر العلامة البرتقالية بعد الحفظ، وتُستخدم تلقائيًا في كل المنصات.</p>
    ${items === null ? html`<${Busy} text="تحميل..." />` : items.length === 0 ? html`<p class="muted">${unassignedView ? "لا توجد ملفات غير مُسنَدة." : "مكتبة هذا المشروع فارغة."}</p>` : shown.length === 0 ? html`<p class="muted">لا عناصر مطابقة للفلتر الحالي.</p>` : html`
      <div class="grid">${shown.map((m) => html`<div class="card item" key=${m.id} style=${m.status === "hold" ? "opacity:.65" : ""}>
        ${m.kind === "audio" ? html`<div class="ph" style="aspect-ratio:auto;padding:22px 8px;flex-direction:column;gap:10px">🎵<audio controls preload="none" src=${`${API}/media/${m.id}/file`} style="width:100%"></audio></div>`
          : m.kind === "video" ? html`<video controls preload="none" poster=${`${API}/media/${m.id}/poster`} src=${`${API}/media/${m.id}/file`}></video>`
          : html`<${FocusEditor} media=${m} onSaved=${() => reload()} />`}
        <p class="muted" style="max-height:none">${m.kind === "audio" ? `🎵 موسيقى · ${((m.duration_ms || 0) / 1000).toFixed(0)} ث · تُستخدم خلفية للفيديوهات`
          : html`${m.kind === "video" ? "🎬 تسجيل" : "🖼️ صورة"} · ${m.width}×${m.height}${m.duration_ms ? ` · ${(m.duration_ms / 1000).toFixed(0)} ث` : ""}
          · ${m.width >= m.height * 1.05 ? "🖥️ تظهر في نافذة متصفح" : "📱 تظهر في هاتف"}`}</p>
        <p class="muted" style="max-height:none">${m.feature ? html`🏷️ الخاصية: <strong>${m.feature}</strong>` : "🏷️ بدون خاصية"} · ${m.status === "hold" ? "⏸️ على الانتظار (hold): لا تُختار تلقائيًا" : "✅ مفعّلة"}</p>
        <input maxlength="80" placeholder="الخاصية (feature) — مثال: guide" value=${m.feature || ""} onBlur=${(e) => saveFeature(m, e.target.value)} />
        <textarea rows="2" maxlength="300" placeholder="اكتب ما يظهر في الشاشة" value=${m.description} onBlur=${(e) => save(m, e.target.value)}></textarea>
        <div class="actions" style="justify-content:space-between">
          <select value="" onChange=${(e) => moveTo(m, e.target.value)} title="نقل الملف إلى مشروع آخر">
            <option value="">${unassignedView ? "اختر المشروع…" : "نقل إلى مشروع…"}</option>
            ${(projects || []).filter((p) => p.id !== pid).map((p) => html`<option value=${p.id}>${p.name}</option>`)}
          </select>
          <button onClick=${() => toggleHold(m)} title=${m.status === "hold" ? "إعادة العنصر للاختيار التلقائي" : "إيقاف العنصر عن الاختيار التلقائي دون حذفه"}>${m.status === "hold" ? "▶️ تفعيل" : "⏸️ وضع على الانتظار"}</button>
          <button class="danger" onClick=${() => del(m)}>حذف</button></div>
        ${!unassignedView && m.kind !== "audio" && (manualFor === m.id
          ? html`<${ManualPostForm} pid=${pid} media=${m} onDone=${() => setManualFor(null)} />`
          : html`<div class="actions"><button onClick=${() => setManualFor(m.id)} title="إنشاء منشور من هذا الملف كما هو، بكابشن ومنصات ووقت، بلا توليد">📝 إنشاء منشور يدوي</button></div>`)}
      </div>`)}</div>`}`;
}

/* ---------- Video studio: prompt -> script -> video -> export ---------- */
