/* Login, users and roles (admin), audit log (admin), own password. Helpers from app.js arrive in `ui`. */
import { h } from "preact";
import { useState } from "preact/hooks";
import htm from "htm";

const html = htm.bind(h);
const LOC = "ar-SA-u-ca-gregory-nu-latn";
const ROLES = { admin: "مدير", reviewer: "مراجع", editor: "كاتب" };
const ROLE_HELP = {
  admin: "كل شيء: المستخدمون، ربط الحسابات، حذف المشاريع، سجل التعديلات",
  reviewer: "يعدّل ويعتمد ويرفض ويجدول، وإعدادات الطيار الآلي",
  editor: "يكتب ويعدّل ويولّد التصاميم ويرسل للاعتماد، ولا يعتمد",
};
const when = (s) => (s ? new Date(s).toLocaleString(LOC, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—");

export function Login({ onDone }) {
  const [f, setF] = useState({ username: "", password: "" });
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault(); setBusy(true); setErr("");
    try {
      const r = await fetch("/api/v1/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(f) });
      const j = await r.json();
      if (!r.ok) throw new Error(j.detail || "تعذّر الدخول");
      onDone(j);
    } catch (x) { setErr(x.message); } finally { setBusy(false); }
  };
  return html`<form class="card login" onSubmit=${submit}>
    <h1>Marketing OS</h1>
    <div class="field"><label>اسم المستخدم</label><input autocomplete="username" value=${f.username} onInput=${(e) => setF({ ...f, username: e.target.value })} autofocus /></div>
    <div class="field" style="margin-top:10px"><label>كلمة المرور</label><input type="password" autocomplete="current-password" value=${f.password} onInput=${(e) => setF({ ...f, password: e.target.value })} /></div>
    ${err && html`<p class="error">${err}</p>`}
    <button class="primary" style="margin-top:14px;width:100%" disabled=${busy || !f.username || !f.password}>${busy ? "..." : "دخول"}</button>
  </form>`;
}

/* Which projects a reviewer / editor works on: they see only those (an admin sees every project). */
function UserProjects({ ui, u, projects }) {
  const { api, useFetch, toast } = ui;
  const [m, reload] = useFetch(`/users/${u.id}/projects`);
  const [open, setOpen] = useState(false);
  const [sel, setSel] = useState(null);
  if (u.role === "admin") return html`<span class="muted">كل المشاريع</span>`;
  if (!m || !projects) return html`<span class="muted">...</span>`;
  const chosen = sel || new Set(m.project_ids);
  const names = projects.filter((p) => m.project_ids.includes(p.id)).map((p) => p.name);
  const toggle = (id) => { const n = new Set(chosen); n.has(id) ? n.delete(id) : n.add(id); setSel(n); };
  const save = async () => {
    try { await api(`/users/${u.id}/projects`, { method: "PUT", body: { project_ids: [...chosen] } }); toast("اتحفظت مشاريعه ✓", true); setOpen(false); setSel(null); reload(); } catch {}
  };
  if (!open) return html`<button title=${names.join("، ")} onClick=${() => setOpen(true)}>${m.project_ids.length ? `${m.project_ids.length} مشروع` : "⚠️ ولا مشروع"}</button>`;
  return html`<div class="member-pick">${projects.map((p) => html`<label key=${p.id}><input type="checkbox" checked=${chosen.has(p.id)} onChange=${() => toggle(p.id)} /> ${p.name}${p.status !== "active" ? " (مؤرشف)" : ""}</label>`)}
    <div class="actions"><button class="primary" onClick=${save}>حفظ</button><button onClick=${() => { setOpen(false); setSel(null); }}>إلغاء</button></div></div>`;
}

export function Users({ ui }) {
  const { api, useFetch, Busy, toast } = ui;
  const [list, reload] = useFetch("/users");
  const [projects] = useFetch("/projects?include_archived=true");
  const [f, setF] = useState({ username: "", name: "", role: "editor", password: "" });
  if (!list) return html`<${Busy} text="تحميل..." />`;
  const add = async (e) => { e.preventDefault(); try { await api("/users", { method: "POST", body: f }); toast("أُضيف المستخدم", true); setF({ username: "", name: "", role: "editor", password: "" }); reload(); } catch {} };
  const patch = async (u, body, msg) => { try { await api(`/users/${u.id}`, { method: "PATCH", body }); toast(msg, true); reload(); } catch {} };
  const reset = (u) => { const p = prompt(`كلمة مرور جديدة لـ ${u.username} (10 أحرف على الأقل)`); if (p) patch(u, { password: p }, "تم تغيير كلمة المرور وتسجيل خروجه من كل الأجهزة"); };
  return html`<h1>المستخدمون والصلاحيات</h1>
    <div class="card"><ul class="list">${Object.entries(ROLES).map(([k, v]) => html`<li><b>${v}</b><span class="muted">${ROLE_HELP[k]}</span></li>`)}</ul>
      <p class="muted" style="max-height:none">المدير بيشوف كل المشاريع. المراجع والكاتب بيشوفوا بس المشاريع اللي تختارها له من عمود «المشاريع»، ومشروع جديد بيعمله واحد منهم بيتضاف له تلقائيًا.</p></div>
    <div class="card"><table class="tbl"><thead><tr><th>المستخدم</th><th>الدور</th><th>المشاريع</th><th>آخر دخول</th><th>الحالة</th><th></th></tr></thead><tbody>
      ${list.map((u) => html`<tr key=${u.id} class=${u.active ? "" : "off"}>
        <td><b>${u.name || u.username}</b><div class="muted">${u.username}</div></td>
        <td><select value=${u.role} onChange=${(e) => patch(u, { role: e.target.value }, "تم تغيير الدور")}>${Object.entries(ROLES).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select></td>
        <td><${UserProjects} ui=${ui} u=${u} projects=${projects} /></td>
        <td>${when(u.last_login_at)}</td>
        <td>${u.active ? "نشط" : "موقوف"}</td>
        <td class="actions"><button onClick=${() => reset(u)}>كلمة مرور</button>
          <button class=${u.active ? "danger" : ""} onClick=${() => patch(u, { active: !u.active }, u.active ? "أُوقف الحساب" : "أُعيد تفعيل الحساب")}>${u.active ? "إيقاف" : "تفعيل"}</button></td>
      </tr>`)}</tbody></table></div>
    <form class="card" onSubmit=${add}><h2>إضافة مستخدم</h2><div class="row">
      <div class="field"><label>اسم الدخول (إنجليزي)</label><input value=${f.username} onInput=${(e) => setF({ ...f, username: e.target.value.trim() })} placeholder="sara" /></div>
      <div class="field"><label>الاسم</label><input value=${f.name} onInput=${(e) => setF({ ...f, name: e.target.value })} /></div>
      <div class="field"><label>الدور</label><select value=${f.role} onChange=${(e) => setF({ ...f, role: e.target.value })}>${Object.entries(ROLES).map(([k, v]) => html`<option value=${k}>${v}</option>`)}</select></div>
      <div class="field"><label>كلمة المرور (10 أحرف على الأقل)</label><input type="password" autocomplete="new-password" value=${f.password} onInput=${(e) => setF({ ...f, password: e.target.value })} /></div>
      <button class="primary" disabled=${!f.username || f.password.length < 10}>إضافة</button></div></form>`;
}

const ACTIONS = [
  [/\/approve$/, "اعتمد منشورًا"], [/\/reject$/, "رفض منشورًا"], [/approve-all$/, "اعتمد حملة كاملة"], [/schedule/, "جدولة"],
  [/\/publications\/.+\/cancel$/, "ألغى نشرًا"], [/\/publications\/.+\/retry$/, "أعاد محاولة نشر"], [/mark-published$/, "علّم كمنشور"],
  [/^POST \/projects\/\{project_id\}\/campaigns$/, "أنشأ حملة"], [/^PATCH \/content-items/, "عدّل منشورًا"],
  [/autopilot$/, "غيّر إعدادات الطيار الآلي"], [/autopilot\/run$/, "شغّل فحص الطيار الآلي"], [/\/design$/, "طلب تصميمًا"],
  [/^POST \/projects$/, "أنشأ مشروعًا"], [/^DELETE \/projects\/\{project_id\}$/, "حذف مشروعًا"], [/\/brand$/, "عدّل هوية العلامة"],
  [/social-connections/, "فصل حسابًا"], [/(meta|linkedin)\/select$/, "ربط حسابًا"], [/^POST \/users$/, "أضاف مستخدمًا"],
  [/^PATCH \/users/, "عدّل مستخدمًا"], [/^PUT \/users\/.+\/projects$/, "غيّر مشاريع مستخدم"], [/^login$/, "دخل"], [/auth\/logout$/, "خرج"], [/auth\/password$/, "غيّر كلمة مروره"], [/^login_failed$/, "محاولة دخول فاشلة"], [/\/media/, "عدّل الوسائط"],
];
const label = (a) => (ACTIONS.find(([r]) => r.test(a)) || [null, a])[1];

export function Audit({ ui }) {
  const { useFetch, Busy } = ui;
  const [user, setUser] = useState("");
  const [rows] = useFetch(`/audit?limit=300${user ? `&user=${encodeURIComponent(user)}` : ""}`);
  if (!rows) return html`<${Busy} text="تحميل..." />`;
  const names = [...new Set(rows.map((r) => r.username).filter(Boolean))];
  return html`<h1>سجل التعديلات</h1>
    <div class="card"><div class="row"><div class="field" style="max-width:260px"><label>المستخدم</label>
      <select value=${user} onChange=${(e) => setUser(e.target.value)}><option value="">الكل</option>${names.map((n) => html`<option>${n}</option>`)}</select></div></div>
    <table class="tbl" style="margin-top:12px"><thead><tr><th>الوقت</th><th>من</th><th>ماذا</th><th>النتيجة</th></tr></thead><tbody>
      ${rows.map((r, i) => html`<tr key=${i} class=${r.status >= 400 ? "warnrow" : ""}>
        <td>${when(r.at)}</td><td>${r.username || "—"}</td>
        <td title=${r.action + " " + r.path}>${label(r.action)}${r.params?.project_id ? html` · <a href=${`#/p/${r.params.project_id}`}>المشروع</a>` : ""}</td>
        <td>${r.status >= 400 ? (r.status === 403 ? "مرفوض (صلاحية)" : `فشل ${r.status}`) : "تم"}</td></tr>`)}
    </tbody></table></div>`;
}

export function Account({ ui, me }) {
  const { api, toast } = ui;
  const [f, setF] = useState({ current: "", new: "", again: "" });
  const save = async (e) => {
    e.preventDefault();
    if (f.new !== f.again) return toast("كلمتا المرور الجديدتان غير متطابقتين");
    try { await api("/auth/password", { method: "POST", body: { current: f.current, new: f.new } }); toast("تم تغيير كلمة المرور", true); setF({ current: "", new: "", again: "" }); } catch {}
  };
  return html`<h1>حسابي</h1><div class="card"><p><b>${me.name || me.username}</b> · ${ROLES[me.role]}</p><p class="muted">${ROLE_HELP[me.role]}</p></div>
    <form class="card" onSubmit=${save}><h2>تغيير كلمة المرور</h2><div class="row">
      <div class="field"><label>الحالية</label><input type="password" autocomplete="current-password" value=${f.current} onInput=${(e) => setF({ ...f, current: e.target.value })} /></div>
      <div class="field"><label>الجديدة (10 أحرف على الأقل)</label><input type="password" autocomplete="new-password" value=${f.new} onInput=${(e) => setF({ ...f, new: e.target.value })} /></div>
      <div class="field"><label>تأكيد الجديدة</label><input type="password" autocomplete="new-password" value=${f.again} onInput=${(e) => setF({ ...f, again: e.target.value })} /></div>
      <button class="primary" disabled=${!f.current || f.new.length < 10}>حفظ</button></div></form>`;
}
