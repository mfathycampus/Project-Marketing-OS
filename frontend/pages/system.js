/* System status (admin): is everything all right? workers, queues, backups, disk, AI cost, errors. */
import { h } from "preact";
import { useState, useEffect } from "preact/hooks";
import htm from "htm";

const html = htm.bind(h);
const LOC = "ar-SA-u-ca-gregory-nu-latn";
const when = (s) => (s ? new Date(s.endsWith("Z") || s.includes("+") ? s : s + "Z").toLocaleString(LOC, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");
const WORKER_AR = { "design-worker": "التصاميم", publisher: "النشر", insights: "النتائج والتنبيهات", "campaign-worker": "توليد الحملات", autopilot: "الطيار الآلي", studio: "فيديوهات الاستوديو" };

function Light({ ok, warn }) {
  return html`<span class=${"light " + (ok ? "ok" : warn ? "warn" : "bad")}></span>`;
}

function Telegram({ ui, on, reload }) {
  const { api, toast } = ui;
  const [open, setOpen] = useState(!on);
  const [token, setToken] = useState("");
  const [found, setFound] = useState(null);
  const [chat, setChat] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (fn) => { setBusy(true); try { await fn(); } catch {} finally { setBusy(false); } };
  const find = () => run(async () => {
    const r = await api("/system/telegram/find", { method: "POST", body: { token } });
    setFound(r); setChat(r.chats.length === 1 ? r.chats[0].id : "");
  });
  const save = () => run(async () => {
    await api("/system/telegram", { method: "POST", body: { token, chat_id: chat } });
    toast("اتحفظ ✓ — بص على Telegram، المفروض وصلتك رسالة", true); setOpen(false); reload();
  });
  const test = () => run(async () => { await api("/system/telegram/test", { method: "POST" }); toast("اتبعتت رسالة تجريبية", true); });
  return html`<div class="card" id="telegram"><div class="ap-row"><h2><${Light} ok=${on} warn=${true} /> تنبيهات Telegram</h2>
      ${on && html`<span class="row-actions"><button disabled=${busy} onClick=${test}>رسالة تجريبية</button><button onClick=${() => setOpen(!open)}>${open ? "إخفاء" : "تغيير البوت"}</button></span>`}</div>
    <p class="muted">${on ? "شغّالة: بيوصلك على جوالك أي منشور مستني اعتمادك، أو فشل نشر، أو يوم قريب من غير منشور، أو خطأ متكرر." : "غير مُعدّة: إعدادها دقيقتين ومن هنا مباشرة."}</p>
    ${open && html`<ol class="tg-steps">
      <li>في Telegram افتح <a href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather</a> وابعت <code>/newbot</code>، اختار اسم، وانسخ التوكن اللي يرجعلك.
        <input type="password" autocomplete="off" placeholder="الصق التوكن هنا (123456:ABC...)" value=${token} onInput=${(e) => { setToken(e.target.value); setFound(null); }} /></li>
      <li>افتح البوت الجديد (الرابط في رسالة BotFather) واضغط <b>Start</b>، وبعدين:
        <div><button disabled=${busy || token.trim().length < 20} onClick=${find}>دوّر على محادثتي</button></div>
        ${found && (found.chats.length ? html`<div class="tg-chats">${found.chats.map((c) => html`<label><input type="radio" name="tgchat" checked=${chat === c.id} onChange=${() => setChat(c.id)} /> ${c.name || c.id} <span class="muted">(${c.id})</span></label>`)}</div>`
          : html`<p class="warn-line">البوت @${found.bot} سليم، بس لسه ما وصلوش رسالة منك: افتحه واضغط Start (أو ابعت أي كلمة) وارجع اضغط «دوّر» تاني.</p>`)}</li>
      <li><button class="primary" disabled=${busy || !chat} onClick=${save}>حفظ وإرسال رسالة تجريبية</button></li>
    </ol>`}
  </div>`;
}

function BackupHint({ b }) {
  if (b.offsite !== "failed" || !b.hint) return null;
  return html`<li class="backup-why"><div><b>السبب:</b> ${b.hint.why}${b.error ? html`<div class="muted mono">${b.error}</div>` : null}<div><b>الحل:</b> ${b.hint.fix}</div>${b.hint.cmd ? html`<pre class="cmd" dir="ltr">${b.hint.cmd}</pre>` : null}</div></li>`;
}

export function SystemStatus({ ui }) {
  const { api, useFetch, Busy, toast } = ui;
  const [d, reload] = useFetch("/system/status");
  const [detail, setDetail] = useState(null);
  useEffect(() => { const t = setInterval(reload, 30000); return () => clearInterval(t); }, [reload]);
  if (!d) return html`<${Busy} text="تحميل..." />`;
  const q = d.queues, b = d.backup, disk = d.disk;
  const backupOk = b.known && b.ok;
  const diskOk = !disk.free_pct || disk.free_pct > 15;
  const overall = d.workers_ok && backupOk && diskOk && q.needs_attention === 0 && d.errors_last_24h === 0;
  const setBudget = async (p) => {
    const v = prompt(`السقف الشهري لتكلفة الذكاء الاصطناعي لـ «${p.name}» بالدولار (0 = بلا سقف، فارغ = الافتراضي ${d.ai.default_budget}$)`, p.own_budget ? p.ai_budget : "");
    if (v === null) return;
    try { await api(`/system/projects/${p.id}/ai-budget`, { method: "PUT", body: { ai_budget_usd: v.trim() === "" ? null : Number(v) } }); toast("تم الحفظ", true); reload(); } catch {}
  };
  const showError = async (e) => { try { setDetail(await api(`/system/errors/${e.id}`)); } catch {} };
  const clearErrors = async () => { if (confirm("مسح قائمة الأخطاء بعد إصلاحها؟ (تبدأ العدّ من جديد)")) { await api("/system/errors", { method: "DELETE" }); reload(); } };
  return html`<h1>حالة النظام</h1>
    <div class=${"card status-head " + (overall ? "good" : "attn")}>
      <b>${overall ? "✓ كل شيء يعمل" : "⚠ يوجد ما يحتاج انتباهك (التفاصيل بالأسفل)"}</b>
      <span class="muted">النسخة ${d.version} · يعمل منذ ${d.uptime_hours} ساعة · العمّال: ${d.mode === "external" ? "خدمة منفصلة" : "داخل الموقع"} ·
        التنبيهات: ${d.notifications.telegram ? "Telegram ✓" : html`<a href="#telegram" onClick=${(e) => { e.preventDefault(); document.getElementById("telegram")?.scrollIntoView({ behavior: "smooth" }); }}>Telegram غير مُعد — إعداده</a>`}</span>
    </div>
    <div class="grid status-grid">
      <div class="card"><h2><${Light} ok=${d.workers_ok} /> العمّال</h2><ul class="list">
        ${Object.keys(d.workers).length === 0 && html`<li><span class="muted">لا يعمل عمّال في هذه النسخة (تشغيل محلي للاطلاع)</span></li>`}
        ${Object.entries(d.workers).map(([k, w]) => html`<li><span><${Light} ok=${w.ok} /> ${WORKER_AR[k] || k}</span><span class="muted">${w.busy || w.busy_seconds ? "يعمل الآن" : w.seconds_since_beat != null ? `آخر نبض قبل ${Math.round(w.seconds_since_beat)} ث` : "لا نبض"}</span></li>`)}</ul></div>
      <div class="card"><h2><${Light} ok=${q.needs_attention === 0} warn=${q.needs_attention < 3} /> النشر والطوابير</h2><ul class="list">
        <li><span>مجدول خلال 24 ساعة</span><b>${q.scheduled_next_24h}</b></li><li><span>نُشر آخر 24 ساعة</span><b>${q.published_last_24h}</b></li>
        <li><span>فشل آخر 24 ساعة</span><b class=${q.failed_last_24h ? "bad" : ""}>${q.failed_last_24h}</b></li>
        <li><span>يحتاج تدخّلك (فشل / تحقق)</span><b class=${q.needs_attention ? "bad" : ""}>${q.needs_attention}</b></li>
        <li><span>تصاميم في الطابور</span><b>${q.designs_pending}</b></li><li><span>حملات قيد التوليد</span><b>${q.campaigns_pending}</b></li>
        <li><span>فيديوهات استوديو في الطابور</span><b>${q.studio_queued ?? "—"}</b></li></ul></div>
      <div class="card"><h2><${Light} ok=${backupOk} warn=${b.known} /> النسخ الاحتياطي والقرص</h2><ul class="list">
        ${b.known ? html`<li><span>آخر نسخة</span><b>منذ ${b.age_hours} ساعة</b></li><li><span>النسخة الخارجية (Google Drive)</span><b class=${b.offsite === "ok" ? "" : "bad"}>${{ ok: "رُفعت ✓", failed: "فشل الرفع", off: "غير مُعدّة" }[b.offsite]}</b></li><${BackupHint} b=${b} />`
          : html`<li><span>لا توجد معلومات بعد (تظهر بعد أول نسخة ليلية)</span></li>`}
        <li><span>المساحة الحرة</span><b class=${diskOk ? "" : "bad"}>${disk.free_gb ?? "—"} من ${disk.total_gb ?? "—"} جيجابايت</b></li>
        <li><span>حجم قاعدة البيانات</span><b>${disk.db_mb ?? "—"} ميجابايت</b></li></ul></div>
    </div>
    <${Telegram} ui=${ui} on=${d.notifications.telegram} reload=${reload} />
    <div class="card"><h2>تكلفة الذكاء الاصطناعي هذا الشهر: ${d.ai.month_total.toFixed(2)}$</h2>
      <table class="tbl"><thead><tr><th>المشروع</th><th>المصروف</th><th>السقف الشهري</th><th></th></tr></thead><tbody>
      ${d.ai.projects.map((p) => { const pct = p.ai_budget > 0 ? Math.min(100, Math.round(100 * p.ai_cost_month / p.ai_budget)) : 0; return html`<tr>
        <td>${p.name}${p.status === "archived" ? html` <span class="muted">(مؤرشف)</span>` : ""}</td>
        <td>${p.ai_cost_month.toFixed(2)}$ ${p.ai_budget > 0 ? html`<div class="bar" style="width:120px"><span style=${`width:${pct}%;background:${pct >= 100 ? "var(--bad)" : pct >= 80 ? "var(--warn)" : "var(--brand)"}`}></span></div>` : ""}</td>
        <td>${p.ai_budget > 0 ? `${p.ai_budget}$` : "بلا سقف"}${p.own_budget ? "" : html` <span class="muted">(افتراضي)</span>`}</td>
        <td><button onClick=${() => setBudget(p)}>تعديل السقف</button></td></tr>`; })}</tbody></table>
      <p class="muted" style="font-size:13px">عند بلوغ السقف يتوقف توليد الحملات لهذا المشروع حتى بداية الشهر أو رفع السقف، ويصلك تنبيه عند 80%.</p></div>
    <div class="card"><div class="ap-row"><h2><${Light} ok=${d.errors_last_24h === 0} warn=${d.errors_last_24h < 3} /> الأخطاء (${d.errors.length})</h2>
      ${d.errors.length > 0 && html`<button onClick=${clearErrors}>مسح القائمة</button>`}</div>
      ${d.errors.length === 0 ? html`<p class="muted">لا توجد أخطاء مسجلة.</p>` : html`<table class="tbl"><thead><tr><th>آخر مرة</th><th>المكان</th><th>الرسالة</th><th>التكرار</th></tr></thead><tbody>
        ${d.errors.map((e) => html`<tr class="clickable" onClick=${() => showError(e)}><td>${when(e.last_at)}</td><td>${e.source}</td><td class="msg">${e.message.slice(0, 140)}</td><td>${e.count}</td></tr>`)}</tbody></table>`}
    </div>
    ${detail && html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && setDetail(null)}><div class="box" style="max-width:820px">
      <h2>${detail.source}</h2><p>${detail.message}</p><p class="muted">تكرر ${detail.count} مرة · أول مرة ${when(detail.first_at)} · آخر مرة ${when(detail.last_at)}${detail.request_id ? ` · رمز الطلب ${detail.request_id}` : ""}</p>
      <pre class="trace">${detail.detail || "—"}</pre><button onClick=${() => setDetail(null)}>إغلاق</button></div></div>`}`;
}
