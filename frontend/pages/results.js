/* Results: performance summary, alerts, recommendations and lessons per project. */
import { useState } from "preact/hooks";
import { html, PLATFORMS, api, fmtTime, iso, toastSetter, Busy, useFetch, LessonsBox, MetricsForm, MetricsLine } from "../lib.js";

const HEALTH_TONE = { not_connected: "high", learning: "info", unmeasured: "medium", invisible: "high", low_reach: "high", low_engagement: "high", healthy: "ok" };

/* Is anyone seeing and engaging with the posts at all? The absolute diagnosis, what to do about it, the
   autopilot brake, and the weekly review (content, format and the project itself). */
function HealthCard({ pid }) {
  const [d, reload] = useFetch(`/projects/${pid}/health`);
  const [busy, setBusy] = useState(false);
  if (!d) return null;
  const h = d.health, r = d.review;
  const pct = (v) => v == null ? "—" : `${(v * 100).toFixed(1)}%`;
  const fol = h.total_followers;
  const make = async () => { setBusy(true); try { await api(`/projects/${pid}/review`, { method: "POST" }); toastSetter("تم إعداد المراجعة", true); reload(); } catch {} finally { setBusy(false); } };
  const list = (title, xs) => xs?.length ? html`<div><h3>${title}</h3><ul>${xs.map((x) => html`<li>${x}</li>`)}</ul></div>` : null;
  return html`<div class=${"card health-card health-" + (HEALTH_TONE[h.state] || "info")}>
    <h2>تشخيص الأداء: ${h.label}</h2>
    <div class="kpi-grid">
      <div><strong>${h.posts}</strong><span>منشور في آخر ${h.window_days} يومًا</span></div>
      <div><strong>${h.avg_reach ?? "—"}</strong><span>متوسط الوصول للمنشور</span></div>
      <div><strong>${pct(h.engagement_rate)}</strong><span>معدل التفاعل</span></div>
      <div><strong>${h.interactions_per_post ?? "—"}</strong><span>تفاعل لكل منشور</span></div>
      <div><strong>${fol ?? "—"}</strong><span>المتابعون</span></div>
    </div>
    <p>${h.reason}</p>
    ${h.actions?.length ? html`<ol class="health-actions">${h.actions.map((a) => html`<li>${a}</li>`)}</ol>` : null}
    ${d.cap === 0 ? html`<p class="muted" style="max-height:none">⏸ الطيار الآلي أوقف توليد محتوى جديد حتى يتصل حساب، لأنه لن يُنشر.</p>` : null}
    ${d.cap ? html`<p class="muted" style="max-height:none">⏸ الطيار الآلي مخفّض إلى ${d.cap} منشورات أسبوعيًا حتى يتحسن هذا التشخيص، والحملات القادمة تصحيحية. تقدر تلغي التخفيض من إعدادات الطيار الآلي.</p>` : null}
    <div class="health-review">
      <div class="ap-row"><h3>المراجعة الأسبوعية${r ? ` (${r.week})` : ""}</h3>
        <button disabled=${busy || h.state === "learning"} onClick=${make}>${busy ? html`<${Busy} text="يحلّل..." />` : r ? "↻ حدّث المراجعة" : "أعدّ المراجعة الآن"}</button></div>
      ${!r ? html`<p class="muted">${h.state === "learning" ? "تحتاج 5 منشورات منشورة على الأقل في آخر 3 أسابيع." : "تُعدّ تلقائيًا مرة كل أسبوع."}</p>` : html`
        <p><strong>${r.summary}</strong></p>
        ${r.root_cause && html`<p><b>السبب الأرجح:</b> ${r.root_cause}</p>`}
        <div class="exp-grid">${list("المحتوى", r.content)}${list("طريقة العرض", r.format)}${list("المشروع نفسه", r.project)}</div>
        ${r.next_week && html`<p><b>الأسبوع القادم:</b> ${r.next_week}</p>`}`}
    </div>
  </div>`;
}

function AlertsBox({ alerts }) {
  alerts = (alerts || []).filter((a) => a.type !== "weekly_review");
  if (!alerts.length) return null;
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


/* Trial funnel + median 7-day results per format: judged by the median, not the best post.
   Downloads/activations have no source in this system yet: shown as unknown, never zero. */
function FunnelMedians({ s }) {
  if (!s) return null;
  if (!s.funnel) return html`<div class="card"><h2>قمع «تجربة» ووسيط الصيغ (7 أيام)</h2>
    <p class="muted" style="max-height:none">بيانات القمع غير متاحة بعد من الخادم؛ حدّث الصفحة، وإن استمر الغياب فالنسخة المنشورة أقدم من قياسات PR #90.</p></div>`;
  const f = s.funnel, num = (v) => v == null ? "غير معروف" : Number(v).toLocaleString("ar-SA");
  const dims = { story_format: "صيغة القصة", hook_style: "أسلوب الافتتاحية", cta_style: "أسلوب الدعوة", platform: "المنصة" };
  const med = Object.entries(s.medians || {}).filter(([, rows]) => rows.length);
  return html`<div class="card"><h2>قمع «تجربة» ووسيط الصيغ (7 أيام)</h2>
    <div class="kpi-grid">
      <div><strong>${num(f.trial_requests)}</strong><span>طلبات «تجربة»</span></div>
      <div><strong>${num(f.codes_issued)}</strong><span>أكواد مرسلة</span></div>
      <div><strong>${num(f.claim_links_sent)}</strong><span>روابط استلام مرسلة</span></div>
      <div><strong>${num(f.claim_links_opened)}</strong><span>روابط استلام فُتحت</span></div>
      <div><strong>${num(f.downloads)}</strong><span>تحميلات</span></div>
      <div><strong>${num(f.activations)}</strong><span>تفعيلات</span></div>
    </div>
    <p class="muted" style="max-height:none">${f.unknown_note}</p>
    ${med.length ? med.map(([dim, rows]) => html`<div><h3>وسيط ${dims[dim] || dim}</h3>
      <table class="jobs"><thead><tr><th>الصيغة</th><th>منشورات بلقطة 7 أيام</th><th>وسيط المشاهدات</th><th>وسيط الوصول</th><th>وسيط التفاعل</th></tr></thead>
      <tbody>${rows.map((r) => html`<tr><td>${PLATFORMS[r.key] || r.key}</td><td>${r.n}</td><td>${num(r.median_views)}</td><td>${num(r.median_reach)}</td><td>${num(r.median_engagement)}</td></tr>`)}</tbody></table></div>`)
      : html`<p class="muted" style="max-height:none">لسه مفيش لقطات 7 أيام؛ الوسيط يظهر بعد أول منشورات تكمل أسبوعها وتُجلب نتائجها.</p>`}
  </div>`;
}

const DIM_TITLES = { hook_style: "أسلوب الافتتاحية", cta_style: "أسلوب زر الدعوة", story_format: "صيغة القصة" };

/* A/B tests across posts: each style's results against what its platform usually gets, and the winner once the
   data is clear. New campaigns use the winner in most posts automatically. */
function Experiments({ pid }) {
  const [d] = useFetch(`/projects/${pid}/experiments`);
  if (!d) return null;
  const lift = (v) => v == null ? "—" : `${v >= 0 ? "+" : ""}${Math.round(v * 100)}%`;
  return html`<div class="card experiments"><h2>تجارب A/B</h2>
    <p class="muted" style="max-height:none">كل منشور جديد بياخد أسلوب افتتاحية وأسلوب دعوة، والنتيجة بتتقارن بمتوسط منصته.
      الفائز بيتعلن بس لما يبقى عنده ${3}+ نتايج واحتمال 90% على الأقل إنه الأفضل، وبعدها ثلثين المنشورات الجديدة بتستخدمه.</p>
    <div class="exp-grid">${Object.entries(d).map(([dim, r]) => html`<div>
      <h3>${DIM_TITLES[dim] || dim}${r.winner ? html` <span class="badge p-published">الفائز: ${r.winner_label}</span>` : ""}</h3>
      <table class="jobs"><thead><tr><th>الأسلوب</th><th>نتايج</th><th>مقابل المعتاد</th><th>احتمال الأفضل</th></tr></thead><tbody>
        ${r.arms.map((a) => html`<tr class=${a.key === r.winner ? "exp-win" : ""}><td>${a.label}</td><td>${a.n}</td>
          <td class=${a.lift > 0 ? "exp-up" : a.lift < 0 ? "exp-down" : ""}>${lift(a.lift)}</td>
          <td>${a.p_best == null ? html`<span class="muted">${a.n < 3 ? `محتاج ${3 - a.n}` : "—"}</span>` : `${Math.round(a.p_best * 100)}%`}</td></tr>`)}
      </tbody></table>
      ${dim === "story_format" && html`<p class="muted" style="font-size:13px">الصيغ اللي جابت +10% أو أكتر (3 نتايج على الأقل) بتتقدّم في كل حملة جديدة، وكل تالت منشور بيجرّب صيغة أقل استخدامًا.</p>`}
      ${!r.winner && html`<p class="muted" style="font-size:13px">${r.measured === 0 ? "لسه مفيش نتايج مقاسة للمنشورات اللي فيها تجربة." : "لسه مفيش فائز واضح: التجربة مستمرة."}</p>`}
    </div>`)}</div></div>`;
}

export function Results({ pid }) {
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
    <${HealthCard} pid=${pid} />
    <${AlertsBox} alerts=${data.alerts} />
    <${PerformanceSummary} s=${data.summary} onExecute=${executeRecommendation} />
    <${FunnelMedians} s=${data.summary} />
    <${Experiments} pid=${pid} />
    <${LessonsBox} lessons=${data.lessons} onMake=${lessons} busy=${busy === "lessons"} hint="كل حملة جديدة لهذا المشروع" />
    ${data.results.length === 0 ? html`<p class="muted">لا توجد منشورات منشورة بعد.</p>` : html`<div class="grid" style="margin-top:16px">
      ${data.results.map((r) => html`<div class="card item" key=${r.publication_id}>
        <h3>${r.headline || "منشور"}</h3>
        <p>${PLATFORMS[r.platform] || r.platform} · ${r.media_type === "video" ? "🎬 فيديو" : "🖼️ صورة"}${r.published_at ? ` · ${fmtTime(r.published_at)}` : ""}${r.url ? html` · <a href=${r.url} target="_blank" rel="noopener">فتح</a>` : ""}</p>
        <${MetricsLine} m=${r.metrics} />
        ${["h24", "d7"].map((k) => r.snapshots?.[k] && html`<p class="muted" style="max-height:none;font-size:13px">لقطة ${k === "h24" ? "24 ساعة" : "7 أيام"}: ${r.snapshots[k].views ?? "—"} مشاهدة · ${r.snapshots[k].reach ?? "—"} وصول</p>`)}
        ${r.metrics?.note && html`<p class="muted" style="max-height:none;font-size:13px">⚠️ ${r.metrics.note}</p>`}
        ${editing === r.publication_id ? html`<${MetricsForm} initial=${r.metrics} video=${r.media_type === "video"} onSave=${(b) => save(r.publication_id, b)} onCancel=${() => setEditing(null)} />`
          : html`<button onClick=${() => setEditing(r.publication_id)}>📈 ${r.metrics ? "عدّل" : "سجّل النتائج"}</button>`}
      </div>`)}</div>`}`;
}

/* ---------- App ---------- */
