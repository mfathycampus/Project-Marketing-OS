/* Autopilot page: every coming day covered by content learned from results; the person only approves.
   Helpers from app.js arrive in `ui` so this module has no circular import. */
import { h } from "preact";
import { useState, useEffect } from "preact/hooks";
import htm from "htm";
import { Quality, approvePath } from "./quality.js";

const html = htm.bind(h);
const LOC = "ar-SA-u-ca-gregory-nu-latn";
const dayName = (s) => new Date(s + "T00:00:00Z").toLocaleDateString(LOC, { weekday: "short", timeZone: "UTC" });
const dayNum = (s) => new Date(s + "T00:00:00Z").toLocaleDateString(LOC, { day: "numeric", month: "short", timeZone: "UTC" });
const STATE = {
  published: ["تم النشر", "ok"], approved: ["معتمد ومجدول", "ok"], awaiting_approval: ["بانتظار اعتمادك", "warn"],
  in_production: ["قيد التصميم", "busy"], missing: ["يُولَّد", "bad"], rest: ["راحة (الأداء ضعيف)", "rest"],
};
const MODE = { corrective: "حملة تصحيحية: زاوية جديدة وصيغ مختلفة", exploit: "الأفضل أداءً حتى الآن", explore: "تجربة زاوية جديدة", learned: "أفضل وقت مُقاس", exploring: "يجرّب أوقاتًا مختلفة", fixed: "وقت ثابت حددته" };
const OBJ = { increase_orders: "زيادة الطلبات", brand_awareness: "الوعي بالعلامة", engagement: "رفع التفاعل", new_product: "إطلاق منتج" };
const TPL = { offer_square: "عرض", quote_square: "معرفة", announcement_story: "ستوري", problem_solution_square: "مشكلة وحل", steps_square: "خطوات" };

export function Autopilot({ pid, ui }) {
  const { api, useFetch, Busy, toast, PLATFORMS, arDate } = ui;
  const canApprove = !ui.can || ui.can("approve");
  const [data, reload, setData] = useFetch(`/projects/${pid}/autopilot`);
  const [busy, setBusy] = useState("");
  const [showSettings, setShowSettings] = useState(false);
  useEffect(() => { const t = setInterval(reload, 20000); return () => clearInterval(t); }, [reload]);
  if (!data) return html`<${Busy} text="تحميل..." />`;
  const s = data.settings;
  const run = async () => { setBusy("run"); try { setData(await api(`/projects/${pid}/autopilot/run`, { method: "POST" })); toast("تم الفحص", true); } catch {} finally { setBusy(""); } };
  const save = async (body) => { setBusy("save"); try { setData(await api(`/projects/${pid}/autopilot`, { method: "PUT", body: { ...s, ...body } })); toast("تم الحفظ", true); setShowSettings(false); } catch {} finally { setBusy(""); } };
  const toggle = () => save({ enabled: !s.enabled });
  const pending = data.coverage.flatMap((d) => d.items.filter((i) => i.status === "pending_approval").map((i) => ({ ...i, date: d.date })));
  const act = async (path, body) => { setBusy(path); try { await api(path, { method: "POST", ...(body ? { body } : {}) }); reload(); } catch {} finally { setBusy(""); } };
  const approveAll = async () => {  // posts with a quality problem are left for their own, deliberate approval
    setBusy("all"); let n = 0;
    const held = pending.filter((it) => (it.qa?.issues || []).some((i) => i.severity === "error"));
    try { for (const it of pending) { if (held.includes(it)) continue; await api(`/content-items/${it.id}/approve`, { method: "POST" }); n++; }
      toast(`اعتُمد ${n} منشور وجُدول تلقائيًا${held.length ? ` · ${held.length} فيه مشكلة جودة: راجعه واعتمده وحده` : ""}`, true); }
    catch {} finally { setBusy(""); reload(); } };
  const sum = data.summary;
  return html`
    <div class="card ap-head">
      <div class="ap-switch">
        <button class=${s.enabled ? "primary" : ""} disabled=${!!busy || !canApprove} onClick=${toggle}>${s.enabled ? "● الطيار الآلي يعمل" : "تشغيل الطيار الآلي"}</button>
        <div>
          <strong>${s.enabled ? "يولّد المحتوى من نتائجك ويغطي كل يوم؛ أنت تعتمد فقط" : "متوقف: لن يُولَّد محتوى تلقائيًا"}</strong>
          <p class="muted" style="margin:2px 0 0">${s.last_status || "لم يعمل بعد"}${s.last_run_at ? ` · آخر فحص ${new Date(s.last_run_at).toLocaleTimeString(LOC, { hour: "2-digit", minute: "2-digit" })}` : ""}</p>
          ${s.last_error && html`<p class="error" style="margin:2px 0 0">آخر خطأ: ${s.last_error.slice(0, 200)}</p>`}
          ${data.job?.status === "failed" && html`<p class="error" style="margin:2px 0 0">تعذّر توليد آخر حملة: ${(data.job.error || "").slice(0, 200)}. سيُعاد المحاولة تلقائيًا بعد ساعة.</p>`}
          ${["pending", "processing"].includes(data.job?.status) && html`<p style="margin:2px 0 0"><${Busy} text="يولّد حملة جديدة لسد الأيام الفارغة..." /></p>`}
        </div>
      </div>
      <div class="actions">
        ${s.enabled && canApprove && html`<button disabled=${!!busy} onClick=${run}>${busy === "run" ? html`<${Busy} text="يفحص..." />` : "↻ افحص الآن"}</button>`}
        ${canApprove && html`<button onClick=${() => setShowSettings(!showSettings)}>⚙ الإعدادات</button>`}
      </div>
    </div>
    ${s.health && s.brake === "auto" && s.health.max_per_week != null && html`<div class="card health-card health-high">
      <strong>⏸ ${s.health.max_per_week === 0 ? "توليد المحتوى متوقف" : `النشر مخفّض إلى ${s.health.max_per_week} أسبوعيًا`}: ${s.health.label}</strong>
      <p>${s.health.reason}</p>
      <p class="muted" style="max-height:none">بدل إنتاج منشور يومي لا يراه أحد أو لا يتفاعل معه، الطيار الآلي ينشر عددًا أقل بصيغ مختلفة، ويرجع لمعدله لما تتحسن النتائج. التفاصيل وما تفعله في <a href=${`#/p/${pid}/results`}>صفحة النتائج</a>.</p>
    </div>`}
    ${showSettings && html`<${Settings} s=${s} busy=${busy === "save"} onSave=${save} PLATFORMS=${PLATFORMS} />`}
    <div class="kpi-grid ap-kpi">
      <div><strong>${sum.covered}/${sum.days}</strong><span>أيام معتمدة</span></div>
      <div><strong>${sum.pending_approval}</strong><span>بانتظار اعتمادك</span></div>
      <div><strong>${sum.in_production}</strong><span>قيد التصميم</span></div>
      <div><strong class=${sum.missing_days ? "bad" : ""}>${sum.missing_days}</strong><span>أيام بلا محتوى</span></div>
      <div><strong class=${sum.at_risk.length ? "bad" : ""}>${sum.at_risk.length}</strong><span>أيام قريبة غير معتمدة</span></div>
    </div>
    <div class="card"><h2>الأيام القادمة</h2>
      <div class="ap-days">${data.coverage.map((d) => html`<div class=${`ap-day st-${STATE[d.state][1]}${d.at_risk ? " risk" : ""}${d.date === data.today ? " today" : ""}`}>
        <div class="ap-date"><b>${dayName(d.date)}</b> ${dayNum(d.date)}</div>
        <div class="ap-state">${d.date === data.today && d.state === "missing" ? "بلا منشور اليوم" : STATE[d.state][0]}${d.at_risk ? " ⚠" : ""}</div>
        ${d.items.map((i) => html`<div class=${"ap-item" + (i.status === "approved" && !i.publications.length ? " unsched" : "")} title=${i.status === "approved" && !i.publications.length ? "معتمد لكنه لم يُجدول: افتح صفحة النشر" : i.headline}>${i.status === "approved" && !i.publications.length ? "⚠ " : ""}${i.time || ""} ${i.media_type === "video" ? "🎬" : ""} ${i.headline}</div>`)}
      </div>`)}</div>
      <p class="muted" style="margin:10px 0 0;font-size:13px">اليوم الحالي لا يُولَّد له محتوى (لا وقت للتصميم والاعتماد)؛ المحتوى غير المعتمد عند فوات يومه ينتقل تلقائيًا لأقرب يوم فارغ.</p>
    </div>
    <div class="card"><div class="ap-row"><h2>بانتظار اعتمادك (${pending.length})</h2>
      ${pending.length > 1 && canApprove && html`<button class="primary" disabled=${!!busy} onClick=${approveAll}>${busy === "all" ? html`<${Busy} text="يعتمد..." />` : `اعتماد الكل (${pending.length})`}</button>`}</div>
      ${pending.length === 0 ? html`<p class="muted">لا شيء الآن. سيصلك تنبيه عند وصول محتوى جديد.</p>` : html`<div class="grid">${pending.map((it) => html`<div class="card item" key=${it.id}>
        ${it.media_type === "video" && it.has_video
          ? html`<video src=${`/api/v1/content-items/${it.id}/video?v=${it.rendered_at || ""}`} controls playsinline preload="none"></video>`
          : html`<img src=${`/api/v1/content-items/${it.id}/design/image?platform=${it.platform}&v=${it.rendered_at || ""}`} alt="" loading="lazy" />`}
        <h3>${it.headline}</h3>
        <p>${it.caption}</p>
        ${it.hashtags?.length ? html`<p class="muted" style="max-height:none;direction:rtl">${it.hashtags.join(" ")}</p>` : null}
        <p class="muted" style="max-height:none">${arDate(it.date)} · ${it.time || ""} · ${TPL[it.template_key] || ""}</p>
        <div class="actions" style="margin-bottom:8px">${it.platforms.map((p) => html`<span class="badge">${PLATFORMS[p] || p}</span>`)}</div>
        <${Quality} qa=${it.qa} />
        <${Preflight} id=${it.id} useFetch=${useFetch} PLATFORMS=${PLATFORMS} />
        <div class="actions">
          ${canApprove ? html`<button class="primary" disabled=${!!busy} onClick=${() => { const p = approvePath(it.id, it.qa); if (p) act(p); }}>اعتماد وجدولة</button>
          <button class="danger" disabled=${!!busy} onClick=${() => { const r = prompt("سبب الرفض (يساعد في التحسين)؟", ""); if (r !== null) act(`/content-items/${it.id}/reject`, { reason: r }); }}>رفض</button>` : html`<span class="muted">الاعتماد للمراجع أو المدير</span>`}
          <a href=${`#/p/${pid}/c/${it.campaign_id}`}><button>تعديل</button></a>
        </div>
      </div>`)}</div>`}
    </div>
    ${data.last_campaign && html`<${Why} c=${data.last_campaign} pid=${pid} />`}`;
}

/* Before approving: will it publish on each platform? (approval schedules it at once) */
function Preflight({ id, useFetch, PLATFORMS }) {
  const [rows] = useFetch(`/content-items/${id}/preflight`);
  if (!rows) return null;
  const bad = rows.filter((r) => r.errors.length), manual = rows.filter((r) => !r.errors.length && r.mode === "manual");
  if (!bad.length && !manual.length) return html`<p class="check ok">✓ سيُنشر تلقائيًا على ${rows.map((r) => PLATFORMS[r.platform] || r.platform).join(" و")}</p>`;
  return html`<div class="check">${bad.map((r) => html`<p class="bad">✗ ${PLATFORMS[r.platform] || r.platform}: ${r.errors.join("؛ ")}</p>`)}
    ${manual.map((r) => html`<p class="warn">⚠ ${r.warnings[0] || `${PLATFORMS[r.platform] || r.platform}: نشر يدوي`}</p>`)}</div>`;
}

function Why({ c, pid }) {
  const w = c.why || {};
  const ins = w.insight || {};
  const tpls = Object.entries(ins.template_scores || {}).sort((a, b) => b[1][0] - a[1][0]);
  const times = Object.entries(ins.time_scores || {}).sort((a, b) => b[1][0] - a[1][0]);
  return html`<div class="card"><h2>لماذا اختار الطيار الآلي آخر حملة؟</h2>
    <p><a href=${`#/p/${pid}/c/${c.id}`}><b>${c.name}</b></a> · يبدأ ${c.start_date || ""}</p>
    <ul class="list">
      <li><span>الزاوية</span><span>${w.angle || "—"} (${MODE[w.angle_mode] || ""})</span></li>
      ${w.video_mode && html`<li><span>الشكل</span><span>${w.videos ?? 0} فيديو (ريلز) ${{ learned_video_reach: "(الريلز وصلت لناس أكثر بوضوح من الصور)", video_first: "(الفيديو أولًا من الإعدادات)", video_only: "(فيديو فقط من الإعدادات)", fixed: "(حسب العدد الأسبوعي)" }[w.video_mode] || ""}</span></li>`}
      ${w.corrective && html`<li><span>لماذا تصحيحية</span><span>${w.health?.reason || ""}</span></li>`}
      <li><span>الهدف</span><span>${OBJ[w.objective] || w.objective || "—"}</span></li>
      <li><span>وقت النشر</span><span>${MODE[w.time_mode] || "—"}</span></li>
      <li><span>منشورات مُقاسة اعتمد عليها</span><span>${ins.measured ?? 0}${ins.engagement_rate != null ? ` · تفاعل ${(ins.engagement_rate * 100).toFixed(1)}%` : ""}</span></li>
      ${tpls.length > 0 && html`<li><span>أداء القوالب</span><span>${tpls.map(([k, v]) => `${TPL[k] || k}: ${v[0]} (${v[1]})`).join(" · ")}</span></li>`}
      ${times.length > 0 && html`<li><span>أداء الأوقات</span><span>${times.map(([k, v]) => `${k}: ${v[0]} (${v[1]})`).join(" · ")}</span></li>`}
    </ul>
    ${ins.measured < 3 && html`<p class="muted" style="font-size:13px">ما زالت النتائج قليلة؛ الطيار الآلي يجرّب زوايا وأوقاتًا مختلفة ليتعلم. كلما زادت النتائج المقاسة صار اختياره أدق.</p>`}
  </div>`;
}

function Settings({ s, busy, onSave, PLATFORMS }) {
  const [f, setF] = useState({ ...s, post_times: (s.post_times || []).join("، ") });
  const set = (k, v) => setF((o) => ({ ...o, [k]: v }));
  const num = (k, min, max) => html`<input type="number" min=${min} max=${max} value=${f[k]} onInput=${(e) => set(k, Number(e.target.value))} />`;
  const togglePlatform = (p) => set("platforms", f.platforms.includes(p) ? f.platforms.filter((x) => x !== p) : [...f.platforms, p]);
  const submit = (e) => {
    e.preventDefault();
    onSave({ ...f, post_times: f.post_times.split(/[,،\s]+/).filter(Boolean) });
  };
  return html`<form class="card" onSubmit=${submit}><h2>إعدادات الطيار الآلي</h2>
    <div class="row">
      <div class="field"><label>منشورات في اليوم</label>${num("posts_per_day", 1, 5)}</div>
      <div class="field"><label>يغطي كم يومًا للأمام</label>${num("horizon_days", 3, 30)}</div>
      <div class="field"><label>أيام كل حملة مولّدة</label>${num("batch_days", 2, 14)}</div>
      <div class="field"><label>فيديوهات في الأسبوع</label>${num("videos_per_week", 0, 14)}</div>
      <div class="field"><label>نبّهني إن لم يُعتمد يوم قبله بـ (أيام)</label>${num("review_lead_days", 0, 7)}</div>
    </div>
    <div class="field" style="margin-top:12px"><label>المنصات (كل منشور يُنشر عليها كلها)</label>
      <div class="actions">${["instagram", "facebook", "linkedin", "tiktok", "x"].map((p) => html`<label class="check"><input type="checkbox" checked=${f.platforms.includes(p)} onChange=${() => togglePlatform(p)} />${PLATFORMS[p]}</label>`)}</div></div>
    <div class="field" style="margin-top:12px"><label>أوقات النشر (مثل 19:00، 21:30). اتركه فارغًا ليتعلم الطيار الآلي أفضل وقت من النتائج</label>
      <input value=${f.post_times} onInput=${(e) => set("post_times", e.target.value)} placeholder="فارغ = يتعلم تلقائيًا" /></div>
    <div class="field" style="margin-top:12px"><label>الصور أم الفيديو (ريلز)</label>
      <select value=${f.media_mix || "auto"} onChange=${(e) => set("media_mix", e.target.value)}>
        <option value="auto">تلقائي من النتائج: فيديو أكثر إذا وصلت الريلز لناس أكثر من الصور (مستحسن)</option>
        <option value="video_first">الفيديو أولًا: كل المنشورات ريلز إلا صورة واحدة في الأسبوع</option>
        <option value="video_only">فيديو فقط: أوقف توليد الصور</option>
        <option value="fixed">ثابت: حسب «فيديوهات في الأسبوع» فقط</option>
      </select>
      <p class="muted" style="margin:4px 0 0;font-size:13px">كل فيديو بصوتك يحتاج تسجيل سطوره من صفحة «صوتي».</p></div>
    <div class="field" style="margin-top:12px"><label>عند ضعف النتائج</label>
      <select value=${f.brake || "auto"} onChange=${(e) => set("brake", e.target.value)}>
        <option value="auto">خفّض النشر تلقائيًا واجعل الحملات تصحيحية (مستحسن)</option>
        <option value="off">استمر بنفس المعدل مهما كانت النتائج</option>
      </select></div>
    <div class="field" style="margin-top:12px"><label>تعليمات ثابتة لكل حملة (اختياري)</label>
      <textarea value=${f.guidance} onInput=${(e) => set("guidance", e.target.value)} placeholder="مثال: ركّز على باقة الشركات هذا الشهر، ولا تذكر الأسعار"></textarea></div>
    <div class="actions" style="margin-top:12px"><button class="primary" disabled=${busy || !f.platforms.length}>حفظ</button></div>
  </form>`;
}
