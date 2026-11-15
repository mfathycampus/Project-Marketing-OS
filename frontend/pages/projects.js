/* Projects list, archive/delete, and the project shell with its tabs. */
import { useState, useEffect } from "preact/hooks";
import { html, PLATFORMS, toastSetter, currentUser, can, api, upload, postBlob, useFetch, arDate, Busy } from "../lib.js";
import { Autopilot } from "./autopilot.js";
import { BrandBrain } from "./brand.js";
import { Calendar } from "./calendar.js";
import { Campaigns, Approvals } from "./campaigns.js";
import { Comments } from "./comments.js";
import { Publishing } from "./publishing.js";
import { Results } from "./results.js";
import { VoiceStudio } from "./voice.js";

/* ---------- Projects ---------- */
export function Projects() {
  const [showArchived, setShowArchived] = useState(false);
  const [list, reload] = useFetch(`/projects${showArchived ? "?include_archived=true" : ""}`);
  const [name, setName] = useState("");
  const [deleting, setDeleting] = useState(null);
  const create = async (e) => {
    e.preventDefault();
    const p = await api("/projects", { method: "POST", body: { name } });
    location.hash = `#/p/${p.id}/brand`;
  };
  const restore = async (p) => { try { await api(`/projects/${p.id}/restore`, { method: "POST" }); toastSetter("استُعيد المشروع", true); reload(); } catch {} };
  const active = (list || []).filter((p) => p.status !== "archived"), archived = (list || []).filter((p) => p.status === "archived");
  return html`<h1>المشاريع</h1>
    ${can("edit") && html`<form class="card row" onSubmit=${create}>
      <div class="field"><label>اسم مشروع جديد</label><input required value=${name} onInput=${(e) => setName(e.target.value)} placeholder="مثال: مطاعم المذاق" /></div>
      <button class="primary">إنشاء مشروع</button>
    </form>`}
    ${list === null ? html`<${Busy} text="تحميل..." />` : active.length === 0 ? html`<p class="muted">لا توجد مشاريع نشطة.</p>` : html`
      <div class="grid">${active.map((p) => html`<a class="card" style="text-decoration:none;color:inherit" href=${"#/p/" + p.id}><h2>${p.name}</h2><span class="muted">${p.timezone}</span></a>`)}</div>`}
    ${can("admin") && html`<p><button type="button" class="linkish" onClick=${() => setShowArchived(!showArchived)}>${showArchived ? "إخفاء المشاريع المؤرشفة" : "عرض المشاريع المؤرشفة"}</button></p>
      ${showArchived && html`${archived.length === 0 ? html`<p class="muted">لا توجد مشاريع مؤرشفة.</p>` : html`<div class="grid">${archived.map((p) => html`<div class="card archived">
        <h2>${p.name}</h2><p class="muted">مؤرشف: لا يُنشر له شيء والطيار الآلي متوقف.</p>
        <div class="actions"><button class="primary" onClick=${() => restore(p)}>استعادة</button><button class="danger" onClick=${() => setDeleting(p)}>حذف نهائي</button></div></div>`)}</div>`}`}`}
    ${deleting && html`<${DeleteProject} p=${deleting} onClose=${() => setDeleting(null)} onDone=${() => { setDeleting(null); reload(); }} />`}`;
}

/* Admin: archive (pause, reversible) or delete (everything, permanent) a project. */
function ProjectAdmin({ project }) {
  const [deleting, setDeleting] = useState(false);
  if (!can("admin") || !project) return null;
  const archive = async () => {
    if (!confirm(`أرشفة «${project.name}»؟\n\nيختفي من القائمة، ويتوقف الطيار الآلي، وتُلغى المنشورات المجدولة القادمة. كل البيانات تبقى ويمكن استعادته من «عرض المشاريع المؤرشفة».`)) return;
    try { const r = await api(`/projects/${project.id}/archive`, { method: "POST" }); toastSetter(`أُرشف المشروع${r.cancelled_publications ? ` وأُلغي ${r.cancelled_publications} منشور مجدول` : ""}`, true); location.hash = "#/"; } catch {}
  };
  return html`<div class="actions project-admin"><button onClick=${archive}>أرشفة المشروع</button><button class="danger" onClick=${() => setDeleting(true)}>حذف المشروع نهائيًا</button>
    ${deleting && html`<${DeleteProject} p=${project} onClose=${() => setDeleting(false)} onDone=${() => { location.hash = "#/"; }} />`}</div>`;
}

function DeleteProject({ p, onClose, onDone }) {
  const [sum] = useFetch(`/projects/${p.id}/delete-summary`);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const del = async () => {
    setBusy(true);
    try { await api(`/projects/${p.id}`, { method: "DELETE", body: { confirm_name: typed } }); toastSetter(`حُذف «${p.name}» نهائيًا`, true); onDone(); } catch {} finally { setBusy(false); }
  };
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box">
    <h2 class="error">حذف «${p.name}» نهائيًا</h2>
    <p>سيُحذف المشروع وكل ما يخصه من قاعدة البيانات والملفات، ولا يمكن التراجع:</p>
    ${sum ? html`<ul class="list"><li><span>الحملات</span><b>${sum.campaigns}</b></li><li><span>المنشورات</span><b>${sum.content_items}</b></li>
      <li><span>منشورة على المنصات (تبقى على المنصات نفسها)</span><b>${sum.published}</b></li><li><span>مجدولة (تُلغى)</span><b>${sum.scheduled}</b></li>
      <li><span>صور وتسجيلات في المكتبة</span><b>${sum.media}</b></li><li><span>حسابات مربوطة (تُفصل)</span><b>${sum.connections}</b></li></ul>` : html`<${Busy} text="..." />`}
    <p class="muted">إن كنت تريد إيقافه فقط مع الاحتفاظ بالبيانات، استخدم «أرشفة المشروع» بدلًا من الحذف.</p>
    <div class="field"><label>للتأكيد اكتب اسم المشروع: <b>${p.name}</b></label><input value=${typed} onInput=${(e) => setTyped(e.target.value)} /></div>
    <div class="actions" style="margin-top:12px"><button class="danger primary-danger" disabled=${busy || typed.trim() !== p.name.trim()} onClick=${del}>${busy ? "يحذف..." : "حذف نهائي"}</button><button onClick=${onClose}>إلغاء</button></div>
  </div></div>`;
}

/* ---------- Project shell ---------- */
export function Project({ id, tab: rawTab }) {
  const [tab, qs] = (rawTab || "").split("?");
  const query = Object.fromEntries(new URLSearchParams(qs || ""));
  const [project] = useFetch(`/projects/${id}`);
  const [alerts, reloadAlerts] = useFetch(`/projects/${id}/alerts?unread_only=true`);
  useEffect(() => { const t = setInterval(reloadAlerts, 30000); return () => clearInterval(t); }, [reloadAlerts]);
  const tabs = [["autopilot", "الطيار الآلي"], ["approvals", "للاعتماد"], ["comments", "التعليقات"], ["voice", "صوتي"], ["campaigns", "الحملات"], ["calendar", "التقويم"], ["publish", "النشر"], ["results", "النتائج"], ["brand", "هوية العلامة"]];
  const cur = tab || "autopilot";
  const readAlert = async (alert) => { await api(`/projects/${id}/alerts/${alert.id}/read`, { method: "POST" }); reloadAlerts(); };
  return html`<h1>${project ? project.name : "..."}</h1>
    ${currentUser && currentUser.role !== "admin" && html`<${RoleNotice} role=${currentUser.role} />`}
    ${project && project.status === "archived" && html`<p class="role-note" style="border-inline-start-color:var(--warn)">هذا المشروع مؤرشف: لا يُنشر له شيء والطيار الآلي متوقف. استعده من قائمة المشاريع ← «عرض المشاريع المؤرشفة».</p>`}
    ${alerts?.length ? html`<div class="global-alert-strip">${alerts.slice(0, 3).map((a) => html`<div><strong>${a.title}</strong><span>${a.reason}</span><button onClick=${() => readAlert(a)}>تمت القراءة</button></div>`)}</div>` : null}
    <div class="tabs">${tabs.map(([k, l]) => html`<button class=${cur === k ? "on" : ""} onClick=${() => (location.hash = `#/p/${id}/${k}`)}>${l}</button>`)}</div>
    ${cur === "autopilot" && html`<${Autopilot} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), PLATFORMS, arDate, can }} />`}
    ${cur === "voice" && html`<${VoiceStudio} pid=${id} ui=${{ api, useFetch, Busy, toast: (m, ok) => toastSetter(m, ok), upload, postBlob, can }} />`}
    ${cur === "approvals" && html`<${Approvals} pid=${id} />`}
    ${cur === "comments" && html`<${Comments} pid=${id} />`}
    ${cur === "campaigns" && html`<${Campaigns} pid=${id} />`}
    ${cur === "calendar" && html`<${Calendar} pid=${id} />`}
    ${cur === "publish" && html`<${Publishing} pid=${id} query=${query} />`}
    ${cur === "results" && html`<${Results} pid=${id} />`}
    ${cur === "brand" && html`<${BrandBrain} pid=${id} /><${ProjectAdmin} project=${project} />`}`;
}

function RoleNotice({ role }) {
  const text = {
    editor: "دورك «كاتب»: تكتب وتعدّل وتولّد التصاميم وترسل للاعتماد. الاعتماد والجدولة والنشر للمراجع أو المدير.",
    reviewer: "دورك «مراجع»: تعدّل وتعتمد وترفض وتجدول وتدير النشر والطيار الآلي. ربط الحسابات والمستخدمون للمدير.",
  }[role];
  return text ? html`<p class="role-note">${text}</p>` : null;
}
