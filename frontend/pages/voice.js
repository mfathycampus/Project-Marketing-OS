/* Voice studio ("صوتي"): record the lines of your video posts in your own voice, and answer questions by voice. */
import { h } from "preact";
import { useState, useEffect, useRef } from "preact/hooks";
import htm from "htm";

const html = htm.bind(h);
const MIME = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => window.MediaRecorder?.isTypeSupported?.(m)) || "";

/* One record button: press to start, press again to stop; hands the recording (Blob) to onDone. */
function Recorder({ onDone, label = "سجّل", maxSec = 30, busy }) {
  const [rec, setRec] = useState(null);
  const [sec, setSec] = useState(0);
  const timer = useRef(null);
  const stop = () => rec && rec.state !== "inactive" && rec.stop();
  useEffect(() => () => { clearInterval(timer.current); stop(); }, []);
  useEffect(() => { if (rec && sec >= maxSec) stop(); }, [sec]);
  const start = async () => {
    if (!window.MediaRecorder) { alert("المتصفح ده ما بيدعمش التسجيل: افتح الصفحة من Chrome أو Safari حديث"); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
    catch { alert("اسمح للموقع باستخدام المايك من إعدادات المتصفح، وبعدين جرّب تاني"); return; }
    const r = new MediaRecorder(stream, MIME ? { mimeType: MIME } : undefined);
    const chunks = [];
    r.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    r.onstop = () => { stream.getTracks().forEach((t) => t.stop()); clearInterval(timer.current); setRec(null); setSec(0);
      onDone(new Blob(chunks, { type: r.mimeType || "audio/webm" })); };
    r.start();
    setRec(r); setSec(0);
    timer.current = setInterval(() => setSec((s) => s + 1), 1000);
  };
  return rec ? html`<button class="danger rec-on" onClick=${stop}>■ إيقاف (${sec} ث)</button>`
    : html`<button class="primary" disabled=${busy} onClick=${start}>🎙 ${label}</button>`;
}

export function VoiceStudio({ pid, ui }) {
  const { api, useFetch, Busy, toast, upload, can } = ui;
  const [d, reload] = useFetch(`/projects/${pid}/voice`);
  const [busy, setBusy] = useState("");
  const [tab, setTab] = useState("lines");
  if (!d) return html`<${Busy} text="تحميل..." />`;
  const send = async (path, blob, extra = {}) => {
    const fd = new FormData();
    fd.append("file", blob, "rec." + ((blob.type.split("/")[1] || "webm").split(";")[0]));
    Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
    return upload(path, fd);
  };
  const recordLine = (it, ln) => async (blob) => {
    setBusy(`${it.id}:${ln.index}`);
    try { const r = await send(`/content-items/${it.id}/voice-takes/${ln.index}`, blob);
      const shared = (r.shared_with || []).length ? ` — ونفس الجملة في ${r.shared_with.length} منشور تاني اتحط فيها تسجيلك كمان` : "";
      toast((r.remaining ? `اتسجّل ✓ — باقي ${r.remaining}` : r.designing ? "كل السطور اتسجّلت ✓ الفيديو بيتصمم دلوقتي بصوتك"
        : r.voice_changed ? "اتسجّل ✓ — لما تخلص السطور اللي عايزها اضغط «أعد إنتاج الفيديو بتسجيلاتك»" : "اتسجّل ✓") + shared, true);
      reload(); }
    catch {} finally { setBusy(""); }
  };
  const rerender = async (it) => {  // the video again with his new recordings, then back to approval
    setBusy(`${it.id}:render`);
    try { await api(`/content-items/${it.id}/voice/rerender`, { method: "POST" });
      toast("الفيديو بيتعمل من جديد بتسجيلاتك، وهيرجعلك للاعتماد لما يخلص ✓", true); reload(); }
    catch {} finally { setBusy(""); }
  };
  const answer = (q) => async (blob) => {
    setBusy(q.key);
    try { const n = await send(`/projects/${pid}/voice/notes`, blob, { question_key: q.key });
      toast(n.transcript ? "اتحفظت إجابتك ✓" : "اتحفظت إجابتك ✓ — اكتب نصها تحت علشان الحملات تستفيد منها", true); reload(); }
    catch {} finally { setBusy(""); }
  };
  const setMode = async () => {
    const b = await api(`/projects/${pid}/brand-brain`);
    if (!b.brand) { toast("املأ هوية العلامة الأول"); return; }
    await api(`/projects/${pid}/brand`, { method: "PUT", body: { ...b.brand, video_voice: "mine" } });
    toast("تمام: فيديوهات المشروع هتبقى بصوتك", true); reload();
  };
  const saveText = async (n, text) => { await api(`/projects/${pid}/voice/notes/${n.id}`, { method: "PATCH", body: { transcript: text } }); toast("اتحفظ", true); };
  const delNote = async (n) => { if (confirm("حذف الإجابة دي؟")) { await api(`/projects/${pid}/voice/notes/${n.id}`, { method: "DELETE" }); reload(); } };
  const waiting = d.queue.filter((q) => q.remaining > 0);
  return html`<h1>صوتي</h1>
    <div class="tabs"><button class=${tab === "lines" ? "on" : ""} onClick=${() => setTab("lines")}>سطور الفيديوهات${waiting.length ? ` (${waiting.length})` : ""}</button>
      <button class=${tab === "qa" ? "on" : ""} onClick=${() => setTab("qa")}>أسئلة عن مشروعك</button>
      <button class=${tab === "train" ? "on" : ""} onClick=${() => setTab("train")}>تدريب صوتي</button></div>
    ${tab === "train" && html`<${Training} pid=${pid} ui=${ui} clone=${d.clone} mode=${d.mode} reload=${reload} />`}
    ${tab === "lines" && can("admin") && html`<${Revoice} pid=${pid} ui=${ui} onDone=${reload} />`}
    ${tab === "lines" && (d.mode === "mine" || d.mode === "clone") && html`<${VoiceJobs} pid=${pid} ui=${ui} />`}
    ${tab === "lines" && html`
      ${d.mode === "clone" && html`<p class="check ok">🤖 الفيديوهات بتتولد بصوتك تلقائيًا. السطور اللي عليها «مولّد» اتعملت من غير تسجيل، وأي سطر تسجله بنفسك بياخد مكانه.</p>`}
      ${d.mode === "muse" ? html`<div class="card"><p class="check ok">🎙️ فيديوهات المشروع بصوت Muse: كل فيديو جديد يستنى صوت Muse ويركّب تلقائيًا، وبعدها يروح للاعتماد. مش مطلوب منك تسجيل أو رفع أي صوت.</p></div>`
      : d.mode !== "mine" && d.mode !== "clone" ? html`<div class="card"><p>فيديوهات المشروع دلوقتي ${d.mode === "off" ? "بموسيقى ونص من غير كلام" : "بصوت آلي"}.
          لو عايزها بصوتك: كل فيديو جديد هيستناك تسجّل سطوره (جمل قصيرة، 3–8 ثواني)، وبعدها يتصمم لوحده ويروح للاعتماد.</p>
          ${can("edit") && html`<button class="primary" onClick=${setMode}>استخدم صوتي في الفيديوهات</button>`}</div>`
      : d.queue.length === 0 ? html`<div class="card"><p class="muted">مفيش فيديوهات مستنية صوتك دلوقتي. أول ما تتولد حملة فيها فيديو هتلاقي سطوره هنا، ويوصلك تنبيه.</p></div>`
      : html`<p class="muted">اقرا كل سطر بصوتك الطبيعي، بهدوء وفي مكان هادي. تقدر تسمع التسجيل وتعيده. لما تخلص كل السطور الفيديو بيتصمم بصوتك تلقائيًا.</p>
        ${d.queue.map((it) => html`<div class="card voice-item" key=${it.id}>
          <div class="ap-row"><h2>${it.headline}</h2><span class=${"badge" + (it.remaining ? "" : " p-published")}>${it.remaining ? `باقي ${it.remaining} من ${it.lines.length}` : "اكتمل ✓"}</span></div>
          <ol class="voice-lines">${it.lines.map((ln) => html`<li class=${ln.recorded ? "done" : ""}>
            <p class="line">${ln.text}${ln.auto ? html` <span class="badge">🤖 مولّد</span>` : ln.reused ? html` <span class="badge" title="سجّلت الجملة دي قبل كده في منشور تاني أو في «تدريب صوتي»">🎙️ من تسجيلك السابق</span>` : ""}</p>
            <div class="actions">
              ${["ai_generated", "draft", "design_pending", "design_ready", "pending_approval"].includes(it.status) && html`<${Recorder} label=${ln.auto ? "سجّله بصوتي" : ln.recorded ? "أعد التسجيل" : "سجّل"} busy=${!!busy} onDone=${recordLine(it, ln)} />`}
              ${busy === `${it.id}:${ln.index}` && html`<${Busy} text="بيترفع..." />`}
              ${ln.recorded && html`<audio controls preload="none" src=${`/api/v1/content-items/${it.id}/voice-takes/${ln.index}?v=${ln.ms}`}></audio>`}
            </div></li>`)}</ol>
          ${it.voice_changed && ["design_ready", "pending_approval"].includes(it.status)
            ? html`<div class="actions"><button class="primary" disabled=${!!busy} onClick=${() => rerender(it)}>🎬 أعد إنتاج الفيديو بتسجيلاتك</button>
                ${busy === `${it.id}:render` && html`<${Busy} text="جارٍ..." />`}</div>`
            : it.remaining === 0 && html`<p class="muted">${it.status === "design_pending" ? "الفيديو بيتصمم بصوتك..." : it.status === "pending_approval" ? "الفيديو جاهز ومستني اعتمادك. لو كلمة مش واضحة: سجّل سطرها بصوتك وأعد إنتاج الفيديو." : "اتسجّل كله."}</p>`}
        </div>`)}`}`}
    ${tab === "qa" && html`
      <p class="muted">جاوب بصوتك زي ما بتكلم عميل قدامك. الإجابات بتتحفظ وبتدخل في توليد الحملات علشان المنشورات تبقى بقصصك وكلامك الحقيقي.</p>
      <div class="grid">${d.questions.slice(0, 4).map((q) => html`<div class="card" key=${q.key}>
        <p class="line">${q.text}</p>${q.answered ? html`<p class="muted" style="font-size:13px">جاوبت عليه ${q.answered} مرة</p>` : ""}
        <div class="actions"><${Recorder} label="جاوب بصوتك" maxSec=${240} busy=${!!busy} onDone=${answer(q)} />${busy === q.key && html`<${Busy} text="بيترفع..." />`}</div>
      </div>`)}</div>
      ${d.notes.length > 0 && html`<div class="card"><h2>إجاباتك (${d.notes.length})</h2>
        ${d.notes.map((n) => html`<div class="voice-note" key=${n.id}>
          <p class="muted" style="margin:0">${n.question} · ${Math.round(n.duration_ms / 1000)} ث</p>
          <audio controls preload="none" src=${`/api/v1/projects/${pid}/voice/notes/${n.id}/audio`}></audio>
          <textarea placeholder="نص الإجابة (اكتبه أو عدّله: ده اللي الحملات بتستخدمه)" value=${n.transcript} onBlur=${(e) => e.target.value !== n.transcript && saveText(n, e.target.value)}></textarea>
          <button class="danger" onClick=${() => delNote(n)}>حذف</button></div>`)}</div>`}`}`;
}

/* Videos already made with the automatic voice (or silent): redo the unpublished ones in his generated voice.
   Their open publications are cancelled, and each one comes back for approval once it is rendered again. */
const JOB_STATE = { pending: ["⏳", "في الطابور"], processing: ["⚙️", "بيتولد ويتصمم"], completed: ["✓", "جاهز"], failed: ["⚠️", "فشل"] };

/* Where each video in his voice is, without guessing: waiting, being generated, done, or failed with the reason and
   a retry. Refreshes itself while something is running. */
function VoiceJobs({ pid, ui }) {
  const { api, useFetch, toast, can } = ui;
  const [d, reload] = useFetch(`/projects/${pid}/voice/jobs`);
  const [busy, setBusy] = useState("");
  const running = (d?.jobs || []).some((j) => j.status === "pending" || j.status === "processing") || d?.sample?.status === "running";
  useEffect(() => { if (!running) return; const t = setInterval(reload, 15000); return () => clearInterval(t); }, [running]);
  if (!d || (!d.jobs.length && !d.sample)) return null;
  const retry = async (j) => {
    setBusy(j.item_id);
    try { await api(`/content-items/${j.item_id}/voice/retry`, { method: "POST" }); toast("رجع للطابور ✓", true); reload(); } catch {} finally { setBusy(""); }
  };
  const when = (iso) => iso ? new Date(iso + (iso.endsWith("Z") || iso.includes("+") ? "" : "Z")).toLocaleString("ar-EG", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  return html`<details class="card" open=${running || d.jobs.some((j) => j.status === "failed")}>
    <summary><strong>حالة فيديوهات صوتك</strong>${running ? " · شغّال دلوقتي" : ""}${d.jobs.some((j) => j.status === "failed") ? " · فيه فشل" : ""}</summary>
    ${d.sample && html`<p class="muted">🔊 تجربة الجملة: ${d.sample.status === "running" ? "بتتولد..." : d.sample.status === "done" ? "جاهزة" : `فشلت: ${d.sample.error || ""}`}</p>`}
    <table class="jobs"><thead><tr><th>الفيديو</th><th>الحالة</th><th>بصوتك / مولّد</th><th>آخر تحديث</th><th></th></tr></thead><tbody>
      ${d.jobs.map((j) => html`<tr key=${j.job_id}>
        <td>${j.headline}</td>
        <td title=${j.error || ""}>${(JOB_STATE[j.status] || ["", j.status]).join(" ")}${j.attempts > 1 ? ` (محاولة ${j.attempts})` : ""}
          ${j.error && html`<div class="muted" style="font-size:12px;max-width:320px">${j.error}</div>`}</td>
        <td>${j.own} / ${j.generated}</td>
        <td class="muted">${when(j.updated)}</td>
        <td>${j.retry && can("edit") && html`<button disabled=${!!busy} onClick=${() => retry(j)}>${busy === j.item_id ? "..." : "↻ حاول تاني"}</button>`}</td>
      </tr>`)}</tbody></table>
  </details>`;
}

function Revoice({ pid, ui, onDone }) {
  const { api, useFetch, Busy, toast } = ui;
  const [plan, reload] = useFetch(`/projects/${pid}/voice/revoice`);
  const [busy, setBusy] = useState(false);
  if (!plan || (!plan.redo.length && !plan.published.length)) return null;
  const run = async () => {
    if (!confirm(`هيتلغى نشر ${plan.redo.length} فيديو مش بصوتك (لو كان متجدول)، ويتعملوا من جديد بصوتك المولّد، ` +
                 "ويرجعوا لك للاعتماد تاني. نكمّل؟")) return;
    setBusy(true);
    try {
      const r = await api(`/projects/${pid}/voice/revoice`, { method: "POST" });
      toast(`تمام: ${r.queued} فيديو بيتعمل بصوتك دلوقتي` + (r.cancelled_publications ? `، واتلغى ${r.cancelled_publications} نشر متجدول` : "") +
            (r.failed.length ? ` (${r.failed.length} ما نفعش، شوف «حالة النظام»)` : "") + ". هيوصلوك للاعتماد لما يخلصوا.", true);
      reload(); onDone();
    } catch {} finally { setBusy(false); }
  };
  return html`<div class="card">
    <h2>فيديوهات اتعملت مش بصوتك</h2>
    ${plan.redo.length > 0 && html`<p>${plan.redo.length} فيديو لسه ما اتنشرش، اتعمل ${plan.mode === "off" ? "من غير صوت" : "بالصوت الآلي"} أو قبل ما صوتك يجهز.
      نقدر نعيد إنتاجهم بصوتك المولّد: النشر المتجدول ليهم هيتلغى، وكل فيديو يرجعلك للاعتماد بعد ما يخلص.
      الفيديوهات اللي حوّلتها صور (ولسه ما جاش يومها) بترجع فيديو.</p>
      <ul class="muted">${plan.redo.slice(0, 8).map((r) => html`<li key=${r.id}>${r.headline}${r.date ? ` · ${r.date}` : ""}${r.back_to_video ? " · (اتحوّل صورة: هيرجع فيديو)" : ""}</li>`)}${plan.redo.length > 8 ? html`<li>و${plan.redo.length - 8} غيرهم</li>` : ""}</ul>`}
    ${plan.published.length > 0 && html`<p class="muted">${plan.published.length} فيديو اتنشر فعلًا على المنصات، ودول مش هيتغيروا (المنصات ما بتسمحش باستبدال فيديو منشور).</p>`}
    ${plan.redo.length > 0 && (plan.ready
      ? html`<button class="primary" disabled=${busy} onClick=${run}>${busy ? "جارٍ..." : `أعد إنتاج ${plan.redo.length} فيديو بصوتي`}</button>`
      : html`<p class="check">قبل إعادة الإنتاج: ${plan.why}</p>`)}
  </div>`;
}

/* Training: read sentences aloud (the more minutes, the closer the generated voice), try the voice, upload the
   model trained in Google Colab, fix how words are pronounced. */
function Training({ pid, ui, clone, mode, reload }) {
  const { api, useFetch, Busy, toast, upload, can } = ui;
  const [t, reloadT] = useFetch(`/projects/${pid}/voice/training`);
  const [busy, setBusy] = useState("");
  const [sample, setSample] = useState("سجّل الشاشة مرة وحدة، ومعين يكتب لك الدليل كامل.");
  const [audio, setAudio] = useState("");
  const [waited, setWaited] = useState(0);  // seconds the sample has been generating
  const [pron, setPron] = useState(Object.entries(clone?.pronunciations || {}).map(([k, v]) => `${k} = ${v}`).join("\n"));
  if (!t) return html`<${Busy} text="تحميل..." />`;
  const pct = Math.min(100, Math.round((100 * t.minutes) / t.target_minutes));
  const next = t.sentences.filter((x) => !x.recorded).slice(0, 8);
  const rec = (x) => async (blob) => {
    setBusy(`s${x.index}`);
    try { const fd = new FormData(); fd.append("file", blob, "rec.webm"); await upload(`/projects/${pid}/voice/training/${x.index}`, fd); reloadT(); reload(); }
    catch {} finally { setBusy(""); }
  };
  const tryVoice = async () => {  // the server generates in the background (a few minutes); the page asks every 4 s
    setBusy("try"); setAudio(""); setWaited(0);
    try {
      let st = await api(`/projects/${pid}/voice/try`, { method: "POST", body: { text: sample } });
      while (st.status === "running") {
        await new Promise((r) => setTimeout(r, 4000));
        st = await api(`/projects/${pid}/voice/try/${st.id}`);
        setWaited(st.elapsed || 0);
      }
      if (st.status === "done") setAudio(`/api/v1/projects/${pid}/voice/try/${st.id}/audio`);
      else toast(st.error || "تعذّر توليد الجملة");
    } catch {} finally { setBusy(""); }
  };
  const useClone = async () => {
    const b = await api(`/projects/${pid}/brand-brain`);
    await api(`/projects/${pid}/brand`, { method: "PUT", body: { ...b.brand, video_voice: "clone" } });
    toast("تمام: الفيديوهات الجديدة هتتولد بصوتك تلقائيًا", true); reload();
  };
  const savePron = async () => {
    const map = Object.fromEntries(pron.split("\n").map((l) => l.split("=").map((x) => x.trim())).filter((p) => p.length === 2 && p[0] && p[1]));
    await api(`/projects/${pid}/voice/clone-settings`, { method: "PUT", body: { pronunciations: map } }); toast("اتحفظ", true); reload();
  };
  const uploadModel = async (e) => {
    const f = e.target.files[0]; if (!f) return;
    setBusy("model");
    try { const fd = new FormData(); fd.append("file", f); const r = await upload(`/projects/${pid}/voice/model`, fd); toast(`اترفع النموذج (${r.mb} ميجا) ✓ الفيديوهات الجاية هتستخدمه`, true); reloadT(); reload(); }
    catch {} finally { setBusy(""); e.target.value = ""; }
  };
  return html`
    <div class="card"><h2>1) سجّل جمل التدريب</h2>
      <p class="muted">اقرا كل جملة بطريقتك العادية في الكلام، في مكان هادي. من أول جملة النظام يقدر يقلّد صوتك، وكل ما تسجّل أكتر الصوت بيقرب منك أكتر.
        والهدف ${t.target_minutes} دقيقة علشان التدريب الكامل.</p>
      <div class="bar" style="height:10px"><span style=${`width:${pct}%;background:var(--brand)`}></span></div>
      <p><b>${t.minutes}</b> دقيقة من ${t.target_minutes} · ${t.recorded} جملة من ${t.sentences.length}</p>
      ${next.length === 0 ? html`<p class="check ok">✓ سجّلت كل الجمل المتاحة. كل حملة جديدة بتضيف جمل من منشوراتها هنا، فارجع سجّلها لحد ما توصل للهدف.</p>` : html`<ol class="voice-lines">${next.map((x) => html`<li key=${x.index}>
        <p class="line">${x.text}${x.own ? html` <span class="badge">من منشوراتك</span>` : ""}</p>
        <div class="actions"><${Recorder} busy=${!!busy} onDone=${rec(x)} />${busy === `s${x.index}` && html`<${Busy} text="بيترفع..." />`}</div></li>`)}</ol>`}
    </div>
    <div class="card"><h2>2) اسمع صوتك المولّد</h2>
      ${clone?.ready ? html`<p class="muted">اكتب أي جملة، والنظام يقولها بصوتك (بتاخد من 4 لـ 7 دقايق).${clone.has_model ? " (بالنموذج المدرّب على صوتك)" : ""}</p>
        <textarea value=${sample} onInput=${(e) => setSample(e.target.value)}></textarea>
        <div class="actions"><button class="primary" disabled=${!!busy} onClick=${tryVoice}>${busy === "try" ? html`<${Busy} text=${`بيتولد... ${Math.floor(waited / 60)}:${String(waited % 60).padStart(2, "0")} (عادةً 3–6 دقايق)`} />` : "▶ قولها بصوتي"}</button>
          ${audio && html`<audio controls autoplay src=${audio}></audio>`}</div>
        ${mode !== "clone" && can("edit") && html`<p><button onClick=${useClone}>استخدم صوتي المولّد في كل الفيديوهات</button></p>`}`
      : html`<p class="muted">${clone?.why || ""}</p>`}
    </div>
    ${can("admin") && html`<div class="card"><h2>3) تدريب كامل على صوتك (مرة واحدة)</h2>
      <p class="muted">بعد ما توصل لـ ${t.target_minutes} دقيقة تقريبًا: نزّل التسجيلات ودفتر التدريب، وافتحه في Google Colab المجاني
        (من القائمة: Runtime ← Change runtime type ← T4 GPU)، وشغّل الخلايا بالترتيب. في الآخر بينزّل ملف <code>model_mine.pt</code> ترفعه هنا.</p>
      <div class="actions">
        <a href=${`/api/v1/projects/${pid}/voice/dataset.zip`}><button>⬇ تسجيلاتي (dataset)</button></a>
        <a href="/api/v1/voice/notebook"><button>⬇ دفتر التدريب (Colab)</button></a>
        <a href="https://colab.research.google.com/" target="_blank" rel="noopener"><button>فتح Google Colab</button></a>
      </div>
      <p><label>رفع النموذج المدرّب (model_mine.pt)</label><input type="file" accept=".pt" disabled=${!!busy} onChange=${uploadModel} />
        ${busy === "model" && html`<${Busy} text="بيترفع (ممكن ياخد دقايق)..." />`}</p>
      ${t.has_model && html`<p class="check ok">✓ النموذج المدرّب على صوتك شغّال</p>`}
      ${t.has_model && t.new_minutes >= 1 && html`<p class="check">سجّلت ${t.new_minutes} دقيقة جديدة بصوتك من آخر تدريب (جمل وسطور فيديوهات).
        النموذج بيتعلم منها لما تدرّبه تاني بنفس الخطوات: نزّل التسجيلات من جديد، شغّل الدفتر، وارفع النموذج الجديد.</p>`}
    </div>
    <div class="card"><h2>نطق الكلمات</h2>
      <p class="muted">لو كلمة اتنطقت غلط (زي «جرّب» أو اسم منتجك)، اكتبها بالتشكيل الصح: سطر لكل كلمة بالشكل <code>جرب = جَرِّبْ</code></p>
      <textarea style="min-height:110px" value=${pron} onInput=${(e) => setPron(e.target.value)}></textarea>
      <button onClick=${savePron}>حفظ</button></div>`}`;
}
