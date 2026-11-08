/* Comments: answers drafted by the AI that wait for you, and "write <keyword> in the comments" rules that send a private message. */
import { useState } from "preact/hooks";
import { html, PLATFORMS, api, fmtTime, toast, Busy, useFetch, can } from "../lib.js";

const KIND = { question: "سؤال", praise: "مدح", complaint: "شكوى", spam: "سبام", other: "تعليق", lead: "طلب الرابط" };
const STATUS = { new: "بدون رد لسه", draft: "رد جاهز للاعتماد", sent: "اترد عليه", ignored: "متجاهَل", failed: "ما اترسلش" };
const DM = { sent: "📩 اتبعتله رسالة خاصة", skipped: "📩 ما اتبعتش (اتبعتله قبل كده أو فات 7 أيام)", failed: "📩 الرسالة الخاصة ما اترسلتش" };

function Rules({ pid, rules, reload }) {
  const empty = { keyword: "", message: "", public_reply: "بعتنالك رسالة خاصة 📩" };
  const [f, setF] = useState(empty);
  const [busy, setBusy] = useState(false);
  const add = async () => {
    setBusy(true);
    try { await api(`/projects/${pid}/comment-rules`, { method: "POST", body: f }); setF(empty); reload(); toast("اتضافت الكلمة", true); }
    catch {} finally { setBusy(false); }
  };
  const toggle = async (r) => { await api(`/comment-rules/${r.id}`, { method: "PATCH", body: { active: !r.active } }); reload(); };
  const del = async (r) => { if (confirm(`تمسح كلمة «${r.keyword}»؟`)) { await api(`/comment-rules/${r.id}`, { method: "DELETE" }); reload(); } };
  return html`<div class="card">
    <h2>اكتب كلمة في الكومنت توصلك رسالة</h2>
    <p class="muted">لما حد يكتب الكلمة في تعليق على أي منشور، يوصله الرد ده في رسالة خاصة تلقائيًا (مرة واحدة لكل شخص، وخلال 7 أيام من التعليق)، ويتكتب تحت تعليقه رد قصير.
      في المنشور نفسه اكتب مثلًا: «اكتب <b>معين</b> في التعليقات ونبعتلك رابط التجربة».</p>
    ${rules.map((r) => html`<div class="rule-row" key=${r.id}>
      <div><b>«${r.keyword}»</b> ← ${r.message}${r.public_reply ? html`<br /><span class="muted">رد في التعليقات: ${r.public_reply}</span>` : null}
        <br /><span class="muted">${r.post ? `على منشور: ${r.post} · ` : ""}اتبعت ${r.sent_count} رسالة</span></div>
      ${can("approve") && html`<div class="row-actions"><button onClick=${() => toggle(r)}>${r.active ? "إيقاف" : "تشغيل"}</button><button class="danger" onClick=${() => del(r)}>حذف</button></div>`}
    </div>`)}
    ${can("approve") && html`<div class="rule-form">
      <div class="field"><label>الكلمة</label><input value=${f.keyword} placeholder="معين" onInput=${(e) => setF({ ...f, keyword: e.target.value })} /></div>
      <div class="field"><label>الرسالة الخاصة</label><textarea rows="2" value=${f.message} placeholder="أهلًا! ده رابط تجربة معين: ..." onInput=${(e) => setF({ ...f, message: e.target.value })}></textarea></div>
      <div class="field"><label>رد قصير تحت التعليق (اختياري)</label><input value=${f.public_reply} onInput=${(e) => setF({ ...f, public_reply: e.target.value })} /></div>
      <button class="primary" disabled=${busy || !f.keyword.trim() || !f.message.trim()} onClick=${add}>إضافة</button>
    </div>`}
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
    ${c.error && html`<p class="error">${c.error}</p>`}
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
    <${Rules} pid=${pid} rules=${d.rules} reload=${reload} />
    <div class="tabs small">
      <button class=${show === "waiting" ? "on" : ""} onClick=${() => setShow("waiting")}>مستنية رد (${d.waiting})</button>
      <button class=${show === "all" ? "on" : ""} onClick=${() => setShow("all")}>الكل</button>
    </div>
    ${d.comments.length ? d.comments.map((c) => html`<${Comment} key=${c.id + c.status} c=${c} reload=${reload} />`)
      : html`<p class="check ok">✓ ${show === "waiting" ? "مفيش تعليقات مستنية رد" : "لسه مفيش تعليقات"}</p>`}
  </section>`;
}
