/* Video studio: idea -> script -> video, UGC ("your face") videos, and what the results taught. */
import { useState, useEffect } from "preact/hooks";
import { html, API, api, csrfToken, toastSetter, Busy, ProjectPicker, mediaPath, useFetch, useMediaProject, LessonsBox, LogoPicker, MediaPicker, MetricsForm, MetricsLine } from "../lib.js";

const EMPTY_SCRIPT = { title: "", brand_name: "", scenes: [""], broll: [""], media: [""], stats: [""], compare: [""], cta: "" };

export function Studio() {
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
