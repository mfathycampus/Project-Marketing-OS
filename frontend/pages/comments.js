/* Comments: answers drafted by the AI that wait for you, and "write <keyword> in the comments" rules that send a private message. */
import { useState } from "preact/hooks";
import { html, PLATFORMS, api, fmtTime, toast, Busy, useFetch, can } from "../lib.js";

const KIND = { question: "سؤال", praise: "مدح", complaint: "شكوى", spam: "سبام", other: "تعليق", lead: "طلب الرابط" };
const STATUS = { new: "بدون رد لسه", draft: "رد جاهز للاعتماد", sent: "اترد عليه", ignored: "متجاهَل", failed: "ما اترسلش" };
const DM = { sent: "📩 اتبعتله رسالة خاصة", skipped: "📩 ما اتبعتش (اتبعتله قبل كده أو فات 7 أيام)", failed: "📩 الرسالة الخاصة ما اترسلتش" };

function Rules({ pid, rules, reload }) {
  const empty = { keyword: "", message: "", public_reply: "بعتنالك رسالة خاصة 📩", code_server: "", code_key: "", code_days: 7, code_tier: "trial", require_whatsapp: false };
  const [f, setF] = useState(empty);
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try { await api(`/projects/${pid}/comment-rules`, { method: "POST", body: f }); setF(empty); reload(); toast("اتضافت الكلمة", true); }
    catch {} finally { setBusy(false); }
  };
  const withCode = f.message.includes("{code}");
  const setServer = async (r) => {
    const server = prompt("عنوان خادم أكواد التجربة (اللي فيه صفحة /admin):", r.code_server || "https://");
    if (server === null) return;
    const key = prompt("رمز الإدارة (ADMIN_TOKEN). سيبه فاضي لو مش عايز تغيّره:", "");
    if (key === null) return;
    await api(`/comment-rules/${r.id}`, { method: "PATCH", body: { code_server: server.trim(), code_key: key.trim() } });
    reload(); toast("اتحفظ خادم الأكواد", true);
  };
  const toggle = async (r) => { await api(`/comment-rules/${r.id}`, { method: "PATCH", body: { active: !r.active } }); reload(); };
  const del = async (r) => { if (confirm(`تمسح كلمة «${r.keyword}»؟`)) { await api(`/comment-rules/${r.id}`, { method: "DELETE" }); reload(); } };
  return html`<div class="card">
    <h2>اكتب كلمة في الكومنت توصلك رسالة</h2>
    <p class="muted">لما حد يكتب الكلمة في تعليق على أي منشور، يوصله الرد ده في رسالة خاصة تلقائيًا (مرة واحدة لكل شخص، وخلال 7 أيام من التعليق)، ويتكتب تحت تعليقه رد قصير.
      في المنشور نفسه اكتب مثلًا: «اكتب <b>معين</b> في التعليقات ونبعتلك رابط التجربة».</p>
    ${rules.map((r) => html`<div class="rule-row" key=${r.id}>
      <div><b>«${r.keyword}»</b> ← ${r.message}${r.public_reply ? html`<br /><span class="muted">رد في التعليقات: ${r.public_reply}</span>` : null}
        <br /><span class="muted">${r.post ? `على منشور: ${r.post} · ` : ""}اتبعت ${r.sent_count} رسالة</span>
        ${r.require_whatsapp && html`<br /><span class="muted">📱 الكود مربوط برقم واتساب: بنطلب الرقم في الرسالة الخاصة والكود بيتبعت عليه، مرة واحدة لكل رقم</span>`}
        ${r.gives_code && html`<br /><span class="muted">🔑 كل شخص بياخد كود ${r.code_tier === "free" ? "الخطة المجانية" : "تجربة"} جديد ${r.code_days} يوم من ${r.code_server || "؟"}${r.has_code_key ? "" : " (ناقص رمز الإدارة)"}</span>`}</div>
      ${can("approve") && html`<div class="row-actions">${r.gives_code && can("admin") && html`<button onClick=${() => setServer(r)}>خادم الأكواد</button>`}<button onClick=${() => toggle(r)}>${r.active ? "إيقاف" : "تشغيل"}</button><button class="danger" onClick=${() => del(r)}>حذف</button></div>`}
    </div>`)}
    ${can("approve") && html`<div class="rule-form">
      <div class="field"><label>الكلمة</label><input value=${f.keyword} placeholder="معين" onInput=${(e) => setF({ ...f, keyword: e.target.value })} /></div>
      <div class="field"><label>الرسالة الخاصة</label><textarea rows="2" value=${f.message} placeholder="أهلًا! ده رابط تجربة معين: ..." onInput=${(e) => setF({ ...f, message: e.target.value })}></textarea></div>
      <p class="muted" style="font-size:13px">اكتب <b>{code}</b> في الرسالة عشان كل شخص ياخد كود تجربة جديد بيتعمل له تلقائيًا من موقع الأكواد.</p>
      ${withCode && html`<div class="field"><label>عنوان خادم الأكواد</label><input dir="ltr" value=${f.code_server} placeholder="https://vtaw-license.....workers.dev" onInput=${(e) => setF({ ...f, code_server: e.target.value })} /></div>
        <div class="field"><label>رمز الإدارة (ADMIN_TOKEN)</label><input type="password" dir="ltr" value=${f.code_key} onInput=${(e) => setF({ ...f, code_key: e.target.value })} /></div>
        <div class="field" style="max-width:220px"><label>نوع الكود</label><select value=${f.code_tier} onChange=${(e) => setF({ ...f, code_tier: e.target.value })}><option value="trial">تجربة كاملة لمدة محددة</option><option value="free">الخطة المجانية (30 دقيقة شهريًا)</option></select></div>
        <label class="check"><input type="checkbox" checked=${f.require_whatsapp} onChange=${(e) => setF({ ...f, require_whatsapp: e.target.checked })} /> اربط الكود برقم واتساب (نطلب الرقم في الخاص ونبعت الكود عليه، مرة واحدة لكل رقم — يحتاج WhatsApp Business API في .env)</label>
        <div class="field" style="max-width:140px"><label>مدة الكود (أيام)</label><input type="number" min="1" max="3650" value=${f.code_days} onInput=${(e) => setF({ ...f, code_days: +e.target.value || 7 })} /></div>`}
      <div class="field"><label>رد قصير تحت التعليق (اختياري)</label><input value=${f.public_reply} onInput=${(e) => setF({ ...f, public_reply: e.target.value })} /></div>
      <button class="primary" disabled=${busy || !f.keyword.trim() || !f.message.trim() || (withCode && (!f.code_server.trim() || !f.code_key.trim()))} onClick=${add}>إضافة</button>
    </div>`}
  </div>`;
}

/* The brand's standing call to action as the page's comment on posts published before it was in every caption. */
function Backfill({ pid, state, reload }) {
  const [busy, setBusy] = useState(false);
  if (!state || !state.on) return null;
  const run = async () => {
    setBusy(true);
    try { const r = await api(`/projects/${pid}/comments/cta-backfill`, { method: "POST" }); toast(`اتكتب التعليق على ${r.commented} منشور`, true); reload(); }
    catch {} finally { setBusy(false); }
  };
  return html`<div class="card">
    <h2>تعليق الرابط على كل منشور</h2>
    <p class="muted">الصفحة بتكتب تعليق الرابط المختصر وجملة «اكتب تجربة» على كل منشور: الجديد خلال ربع ساعة من نشره، والقديم كام منشور كل مرة عشان Meta ما تعتبرهوش سبام. والمنشورات دي بتتقري تعليقاتها كمان.</p>
    <p>اتكتب على ${state.done} · فاضل ${state.left}</p>
    ${state.left > 0 && can("approve") && html`<button disabled=${busy} onClick=${run}>${busy ? html`<${Busy} text="بكتب..." />` : "اكتب على الدفعة الجاية دلوقتي"}</button>`}
  </div>`;
}

function Comment({ c, reload }) {
  const [text, setText] = useState(c.reply || "");
  const [busy, setBusy] = useState(false);
  const act = async (path, body) => {
    setBusy(true);
    try { await api(`/comments/${c.id}/${path}`, { method: "POST", body }); reload(); if (path === "reply") toast("اتنشر الرد", true); }
    catch {} finally { setBusy(false); }
  };
  const open = c.status !== "sent" && c.status !== "ignored";
  return html`<div class=${"card comment c-" + c.status}>
    <div class="ap-row"><span><b>${c.author || "مستخدم"}</b> <span class="muted">· ${PLATFORMS[c.platform] || c.platform}${c.at ? " · " + fmtTime(c.at) : ""}</span></span>
      <span class="badge">${KIND[c.kind] || STATUS[c.status]}</span></div>
    ${c.post?.headline && html`<p class="muted" style="margin:4px 0;font-size:13px">على: ${c.post.url ? html`<a href=${c.post.url} target="_blank" rel="noopener">${c.post.headline}</a>` : c.post.headline}</p>`}
    <p class="comment-text">${c.text}</p>
    ${c.dm_status && html`<p class="muted" style="font-size:13px">${DM[c.dm_status]}</p>`}
    ${c.trial_code && html`<p class="muted" style="font-size:13px">🔑 كود التجربة: <code dir="ltr">${c.trial_code}</code></p>`}
    ${c.whatsapp_status && html`<p class="muted" style="font-size:13px">📱 واتساب: ${{ awaiting: "مستنيين الرقم في الرسالة الخاصة", sent: "الكود اتبعت على الرقم", duplicate: "الرقم أخد كود قبل كده", failed: "الإرسال على واتساب فشل" }[c.whatsapp_status] || c.whatsapp_status}${c.whatsapp_masked ? ` (${c.whatsapp_masked})` : ""}</p>`}
    ${c.error && html`<p class="error">${c.error}</p>`}
    ${c.dm_status === "failed" && can("approve") && html`<button disabled=${busy} onClick=${() => act("retry")}>ابعت الرسالة تاني</button>`}
    ${open ? html`<textarea rows="2" value=${text} placeholder=${c.status === "new" ? "لسه ما اتكتبلوش رد: اكتبه أو استنى الذكاء الاصطناعي" : ""} onInput=${(e) => setText(e.target.value)}></textarea>
      ${can("approve") && html`<div class="row-actions">
        <button class="primary" disabled=${busy || !text.trim()} onClick=${() => act("reply", { text })}>اعتماد ونشر الرد</button>
        <button disabled=${busy} onClick=${() => act("ignore")}>تجاهل</button></div>`}`
      : html`${c.reply && html`<p class="reply-text">↩ ${c.reply}</p>`}
        ${c.status === "ignored" && can("approve") && html`<button disabled=${busy} onClick=${() => act("reopen")}>رجّعه</button>`}`}
  </div>`;
}

export function Comments({ pid }) {
  const [show, setShow] = useState("waiting");
  const [d, reload] = useFetch(`/projects/${pid}/comments?show=${show}`);
  const [busy, setBusy] = useState(false);
  if (!d) return html`<${Busy} text="تحميل..." />`;
  const refresh = async () => {
    setBusy(true);
    try {
      const r = await api(`/projects/${pid}/comments/refresh`, { method: "POST" });
      toast(r.new ? `${r.new} تعليق جديد${r.drafted ? ` · اتكتب ${r.drafted} رد` : ""}` : "مفيش تعليقات جديدة", true);
      reload();
    } catch {} finally { setBusy(false); }
  };
  const errors = Object.entries(d.errors || {});
  const connect = `/api/v1/meta/connect?project_id=${pid}&comments=true`;
  return html`<section>
    <div class="card">
      <div class="ap-row"><h2>التعليقات</h2>
        <button disabled=${busy || !d.connected.length} onClick=${refresh}>${busy ? html`<${Busy} text="بقرا..." />` : "اقرا التعليقات دلوقتي"}</button></div>
      <p class="muted">بتتقري تلقائيًا كل ${d.polling_minutes} دقيقة من منشورات آخر أسبوعين على فيسبوك وإنستغرام. الذكاء الاصطناعي بيكتب رد بأسلوب العلامة، ومفيش رد بيتنشر غير لما تعتمده.</p>
      ${!d.connected.length && html`<p class="warn-line">⚠ فيسبوك وإنستغرام مش مربوطين: اربطهم من تبويب النشر.</p>`}
      ${errors.map(([p, e]) => html`<p class="error">${PLATFORMS[p] || p}: ${e}</p>`)}
      ${d.connected.length > 0 && can("admin") && html`<p><a class="btn" href=${connect}>طلب صلاحيات التعليقات من Meta</a> <span class="muted">(مرة واحدة، أو لو ظهر خطأ صلاحية)</span></p>`}
    </div>
    <${Backfill} pid=${pid} state=${d.cta_backfill} reload=${reload} />
    <${Rules} pid=${pid} rules=${d.rules} reload=${reload} />
    <div class="tabs small">
      <button class=${show === "waiting" ? "on" : ""} onClick=${() => setShow("waiting")}>مستنية رد (${d.waiting})</button>
      <button class=${show === "all" ? "on" : ""} onClick=${() => setShow("all")}>الكل</button>
    </div>
    ${d.comments.length ? d.comments.map((c) => html`<${Comment} key=${c.id + c.status} c=${c} reload=${reload} />`)
      : html`<p class="check ok">✓ ${show === "waiting" ? "مفيش تعليقات مستنية رد" : "لسه مفيش تعليقات"}</p>`}
  </section>`;
}
