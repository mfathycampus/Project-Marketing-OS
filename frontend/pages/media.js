/* Media library page: each project's screenshots, recordings, logos and music. */
import { useState, useEffect } from "preact/hooks";
import { html, API, api, csrfToken, toastSetter, Busy, ProjectPicker, mediaPath, rememberedProject, useFetch, useMediaProject } from "../lib.js";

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
  const del = async (m) => {
    if (!confirm("حذف هذه اللقطة من المكتبة؟")) return;
    const res = await fetch(`${API}/media/${m.id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrfToken } });
    if (res.status === 409) {
      const body = await res.json().catch(() => ({}));
      const refs = body?.detail?.references || [];
      const msg = refs.length ? `هذه اللقطة مستخدمة في ${refs.length} موضع (شعار مشروع أو منشور). حذفها سيزيلها من هناك أيضًا. تأكيد الحذف؟`
                               : "هذه اللقطة مستخدمة في مكان آخر. حذفها سيزيلها من هناك أيضًا. تأكيد الحذف؟";
      if (!confirm(msg)) return;
      const res2 = await fetch(`${API}/media/${m.id}?force=true`, { method: "DELETE", headers: { "X-CSRF-Token": csrfToken } });
      if (!res2.ok) { let d = res2.statusText; try { d = (await res2.json()).detail; } catch {} toastSetter(typeof d === "string" ? d : JSON.stringify(d)); return; }
    } else if (!res.ok) {
      let d = res.statusText; try { d = (await res.json()).detail; } catch {} toastSetter(typeof d === "string" ? d : JSON.stringify(d)); return;
    }
    reload();
  };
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
