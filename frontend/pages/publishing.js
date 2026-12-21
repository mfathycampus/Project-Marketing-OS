/* Publishing: account connections, the publication queue with pre-flight checks, delivery attempts. */
import { useState, useEffect } from "preact/hooks";
import { html, API, PSTATUS, PLATFORMS, toastSetter, can, api, useFetch, LOC, fmtTime, Busy } from "../lib.js";
import { ScheduleEditor } from "./campaigns.js";

/* ---------- Publishing ---------- */
function Connections({ pid, query }) {
  const [conns, reload] = useFetch(`/projects/${pid}/social-connections`);
  const [status] = useFetch("/meta/status");
  const [li] = useFetch("/linkedin/status");
  const [yt] = useFetch("/youtube/status");
  const [tt] = useFetch("/tiktok/status");
  const [pages, setPages] = useState(null);
  const [orgs, setOrgs] = useState(null);
  useEffect(() => {
    if (query.meta_error) toastSetter("تعذّر الربط: " + query.meta_error);
    if (query.li_error) toastSetter("تعذّر ربط لينكدإن: " + query.li_error);
    if (query.yt_error) toastSetter("تعذّر ربط يوتيوب: " + query.yt_error);
    if (query.tt_error) toastSetter("تعذّر ربط تيك توك: " + query.tt_error);
    if (query.pick_li) api(`/linkedin/pending/${query.pick_li}`).then(setOrgs).catch(() => {});
    if (query.connected) { toastSetter("تم ربط الحساب", true); reload(); }
    if (query.pick) api(`/meta/pending/${query.pick}`).then(setPages).catch(() => {});
  }, [query.meta_error, query.li_error, query.yt_error, query.tt_error, query.pick_li, query.connected, query.pick]);
  const choose = async (page_id) => { await api("/meta/select", { method: "POST", body: { pending_id: query.pick, page_id } }); setPages(null); location.hash = `#/p/${pid}/publish`; reload(); };
  const chooseOrg = async (org_id) => { await api("/linkedin/select", { method: "POST", body: { pending_id: query.pick_li, org_id } }); setOrgs(null); location.hash = `#/p/${pid}/publish`; reload(); };
  const label = { facebook: "فيسبوك (صفحة)", instagram: "إنستغرام", linkedin: "لينكدإن (صفحة شركة)",
                  youtube: "يوتيوب (تعليقات فقط)", tiktok: "تيك توك (تعليقات فقط)" };
  const setupBox = (st, name) => st && !st.configured && html`<div class="warn-line" style="text-align:start;overflow-wrap:anywhere">
    <strong>${name}: الربط لسه مش مهيأ على السيرفر</strong> (ناقص: ${st.missing.join("، ")}). دي خطوات مرة واحدة:
    <ol style="margin:6px 0;padding-inline-start:20px">${st.setup.map((s) => html`<li>${s}</li>`)}</ol>
    رابط الرجوع اللي يتسجل في التطبيق: <code dir="ltr" style="overflow-wrap:anywhere">${st.redirect_uri}</code></div>`;
  const byPlat = Object.fromEntries((conns || []).map((c) => [c.platform, c]));
  return html`<div class="card"><h2>ربط الحسابات</h2>
    ${status && !status.configured && html`<p class="muted">لم يُضبط تطبيق Meta بعد. أضف META_APP_ID و META_APP_SECRET في ملف .env (الدليل: docs/meta-setup-ar.md) ثم أعد تشغيل الخادم.</p>`}
    <ul class="list">${["facebook", "instagram", "linkedin", "youtube", "tiktok"].map((pl) => { const c = byPlat[pl]; return html`<li><span>${label[pl]}: ${c ? html`<strong>${c.account_name}</strong> ${c.status === "expired" ? html`<span class="badge s-rejected">يحتاج إعادة ربط</span> <span class="muted" style="font-size:13px">${c.last_error || ""}</span>` : html`<span class="badge s-approved">متصل</span>${c.platform === "linkedin" && c.expires_at ? html` <span class="muted" style="font-size:13px">ينتهي ${new Date(c.expires_at).toLocaleDateString(LOC)}</span>` : ""}`}` : html`<span class="muted">${["youtube", "tiktok"].includes(pl) ? "غير متصل (تعليقات «تجربة» مش شغالة)" : "غير متصل (النشر يدوي)"}</span>`}</span>
      ${c && html`<button class="danger" onClick=${async () => { await api(`/projects/${pid}/social-connections/${c.id}`, { method: "DELETE" }); reload(); }}>فصل</button>`}</li>`; })}</ul>
    ${byPlat.facebook && !byPlat.instagram && html`<p class="muted">إنستغرام غير متصل: تأكد أن لحساب إنستغرام (احترافي) ربطًا بصفحة فيسبوك، وأن صلاحيات إنستغرام مضافة في META_SCOPES، ثم أعد الربط.</p>`}
    ${status && status.configured && html`<p><a href=${`${API}/meta/connect?project_id=${pid}`}><button class="primary" type="button">${conns && conns.length ? "إعادة الربط بحساب Meta" : "ربط فيسبوك وإنستغرام"}</button></a></p>
      ${!status.public_base_url_set ? html`<p class="muted">إنستغرام ينشر تلقائيًا عبر صفحة فيسبوك المرتبطة (تُرفع الصورة مؤقتًا كصورة غير منشورة ثم تُحذف).</p>`
        : html`<p><button type="button" onClick=${async () => { const r = await api("/meta/check-public-url"); toastSetter(r.ok ? "الرابط العام يعمل" : "الرابط العام غير متاح: " + r.detail, r.ok); }}>فحص الرابط العام</button></p>`}`}
    ${li && !li.configured && html`<p class="muted">لينكدإن: أضف LINKEDIN_CLIENT_ID و LINKEDIN_CLIENT_SECRET في .env (الدليل: docs/linkedin-setup-ar.md).</p>`}
    ${li && li.configured && html`<p><a href=${`${API}/linkedin/connect?project_id=${pid}`}><button class="primary" type="button">${byPlat.linkedin ? "إعادة ربط لينكدإن" : "ربط صفحة لينكدإن"}</button></a></p>
      <p class="muted" style="overflow-wrap:anywhere">رابط رجوع لينكدإن المسجل في التطبيق لازم يكون: <code dir="ltr" style="overflow-wrap:anywhere">${li.redirect_uri}</code>
      ${li.missing_scopes && li.missing_scopes.length ? html`<br />صلاحيات تعليقات لينكدإن لسه مش مطلوبة (${li.missing_scopes.join("، ")}): ما تضيفهاش في LINKEDIN_SCOPES غير بعد ما تظهر معتمدة في تبويب Auth، وإلا شاشة الموافقة هتقع.` : ""}</p>`}
    ${setupBox(yt, "يوتيوب")}
    ${yt && yt.configured && html`<p><a href=${`${API}/youtube/connect?project_id=${pid}`}><button class="primary" type="button">${byPlat.youtube ? "إعادة ربط يوتيوب" : "ربط يوتيوب"}</button></a>
      <span class="muted"> هتوافق بحساب قناة معين على قراءة التعليقات والرد عليها بس.</span></p>`}
    ${setupBox(tt, "تيك توك")}
    ${tt && tt.configured && html`<p><a href=${`${API}/tiktok/connect?project_id=${pid}`}><button class="primary" type="button">${byPlat.tiktok ? "إعادة ربط تيك توك" : "ربط تيك توك"}</button></a>
      <span class="muted"> هتوافق بحساب معين على قراءة التعليقات والرد عليها بس.</span></p>`}
    ${orgs && html`<div class="modal"><div class="box"><h2>اختر صفحة الشركة</h2>
      ${orgs.map((o) => html`<p><button style="width:100%;text-align:start" onClick=${() => chooseOrg(o.id)}>${o.name}</button></p>`)}</div></div>`}
    ${pages && html`<div class="modal"><div class="box"><h2>اختر الصفحة</h2>
      ${pages.map((p) => html`<p><button style="width:100%;text-align:start" onClick=${() => choose(p.id)}>${p.name}${p.instagram ? ` — إنستغرام: @${p.instagram}` : " — لا يوجد إنستغرام مرتبط"}</button></p>`)}</div></div>`}
  </div>`;
}


function PubCard({ p, reload }) {
  const [busy, setBusy] = useState(false);
  const [url, setUrl] = useState("");
  const act = async (path, body) => { setBusy(true); try { await api(path, { method: "POST", body: body || {} }); reload(); } catch {} finally { setBusy(false); } };
  const copy = async () => { try { await navigator.clipboard.writeText(p.caption); toastSetter("تم نسخ النص", true); } catch { toastSetter("تعذّر النسخ، انسخ النص يدويًا"); } };
  return html`<div class="card item">
    <div class="actions" style="justify-content:space-between"><strong>${PLATFORMS[p.platform] || p.platform}</strong><span class=${"badge p-" + p.status}>${PSTATUS[p.status]}</span></div>
    <p class="muted" style="max-height:none">${fmtTime(p.scheduled_at)} · ${p.campaign_name}</p>
    ${p.media_type === "video" && !p.has_video && p.status !== "published" && html`<p class="error" style="max-height:none">⚠️ الفيديو لم يُولَّد بعد.
      <button disabled=${busy} onClick=${() => act(`/content-items/${p.content_item_id}/video`)}>🎬 توليد الفيديو</button> ثم «إعادة المحاولة».</p>`}
    ${["awaiting_manual", "scheduled", "needs_check", "published", "failed"].includes(p.status) && (p.media_type === "video" && p.has_video
      ? html`<video src=${`${API}/content-items/${p.content_item_id}/video`} poster=${`${API}/content-items/${p.content_item_id}/design/image?platform=${p.platform}`} controls playsinline preload="none"></video>`
      : html`<img src=${`${API}/content-items/${p.content_item_id}/design/image?platform=${p.platform}`} alt="" loading="lazy" onError=${(e) => (e.target.style.display = "none")} />`)}
    <h3>${p.headline}</h3><p style="max-height:none;color:var(--ink)">${p.caption}</p>
    ${p.last_error && html`<p style="color:var(--bad);max-height:none">${p.last_error}</p>`}
    ${p.checks && html`<${Checks} c=${p.checks} />`}
    ${p.attempts > 0 && html`<${Attempts} pid=${p.id} />`}
    <div class="actions">
      ${p.status === "needs_check" && can("approve") && html`<button class="primary" disabled=${busy} onClick=${() => act(`/publications/${p.id}/confirm-retry`)}>تحققت: أعد النشر</button>
        <button class="danger" disabled=${busy} onClick=${() => act(`/publications/${p.id}/cancel`)}>إلغاء آمن</button>`}
      ${p.status === "awaiting_manual" && html`<button onClick=${copy}>نسخ النص</button>
        ${p.media_type === "video" ? html`<a href=${`${API}/content-items/${p.content_item_id}/video`} download=${`reel-${p.id.slice(0, 8)}.mp4`}><button type="button">تنزيل الفيديو</button></a>`
          : html`<a href=${p.image ? p.image.url.replace("/api/v1", API) : `${API}/content-items/${p.content_item_id}/design/image`}
              download=${`${p.platform}-${p.id.slice(0, 8)}${p.image?.width ? `-${p.image.width}x${p.image.height}` : ""}.png`}>
              <button type="button">تنزيل الصورة${p.image?.width ? ` (${p.image.width}×${p.image.height})` : ""}</button></a>`}
        <input style="flex:1;min-width:140px" placeholder="رابط المنشور (اختياري)" value=${url} onInput=${(e) => setUrl(e.target.value)} />
        ${can("approve") && html`<button class="primary" disabled=${busy} onClick=${() => act(`/publications/${p.id}/mark-published`, { url: url || null })}>تم النشر</button>`}`}
      ${p.status === "needs_check" && html`<button onClick=${copy}>نسخ النص</button>`}
      ${p.status === "published" && p.external_url && html`<a href=${p.external_url} target="_blank" rel="noopener">فتح المنشور</a>`}
      ${can("approve") && ["scheduled", "failed"].includes(p.status) && html`<${ScheduleEditor} pub=${p} onDone=${reload} />`}
      ${p.status === "failed" && can("approve") && html`<button disabled=${busy} onClick=${() => act(`/publications/${p.id}/retry`)}>إعادة المحاولة</button>`}
      ${["scheduled", "awaiting_manual", "failed"].includes(p.status) && can("approve") && html`<button class="danger" disabled=${busy} onClick=${() => act(`/publications/${p.id}/cancel`)}>إلغاء</button>`}
    </div></div>`;
}

export function Publishing({ pid, query }) {
  const [list, reload] = useFetch(`/projects/${pid}/publications`);
  useEffect(() => { const t = setInterval(reload, 10000); return () => clearInterval(t); }, []);
  if (!list) return html`<${Busy} text="تحميل..." />`;
  const groups = [["needs_check", "يحتاج تحققًا قبل الإعادة"], ["awaiting_manual", "بانتظار النشر اليدوي"], ["failed", "فشل"], ["scheduled", "مجدول"], ["published", "تم النشر"]];
  return html`${can("admin") ? html`<${Connections} pid=${pid} query=${query || {}} />` : html`<p class="muted">ربط حسابات المنصات وفصلها من صلاحيات المدير.</p>`}
    <p class="muted">المنصات المتصلة تُنشر تلقائيًا في الموعد. غيرها يُجهَّز لتنشره يدويًا بنسخ النص وتنزيل الصورة.</p>
    ${list.filter((p) => p.status !== "cancelled").length === 0 && html`<p class="muted">لا توجد منشورات مجدولة. اعتمد المنشورات في صفحة الحملة ثم اضغط "جدولة المعتمد".</p>`}
    ${groups.map(([st, label]) => { const rows = list.filter((p) => p.status === st); return rows.length ? html`<h2>${label} (${rows.length})</h2><div class="grid">${rows.map((p) => html`<${PubCard} key=${p.id} p=${p} reload=${reload} />`)}</div>` : null; })}`;
}

/* Pre-flight result of one platform: will it publish? */
function Checks({ c }) {
  if (!c.errors.length && !c.warnings.length) return html`<p class="check ok">✓ جاهز للنشر ${c.mode === "auto" ? "تلقائيًا" : ""}</p>`;
  return html`<div class="check">${c.errors.map((e) => html`<p class="bad">✗ ${e}</p>`)}${c.warnings.map((w) => html`<p class="warn">⚠ ${w}</p>`)}</div>`;
}

function Attempts({ pid }) {
  const [open, setOpen] = useState(false);
  const [rows] = useFetch(open ? `/publications/${pid}/attempts` : null);
  return html`<div><button type="button" class="linkish" onClick=${() => setOpen(!open)}>${open ? "إخفاء" : "سجل المحاولات"}</button>
    ${open && rows && html`<ul class="list" style="font-size:13px">${rows.map((a) => html`<li><span>#${a.attempt} · ${fmtTime(a.started_at)} · ${{ published: "نُشر", failed: "فشل", awaiting_manual: "للنشر اليدوي", started: "بدأ" }[a.status] || a.status}</span><span class="muted" style="max-width:60%">${a.error || ""}</span></li>`)}</ul>`}</div>`;
}
