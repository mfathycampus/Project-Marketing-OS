/* Calendar of scheduled posts. */
import { useState } from "preact/hooks";
import { html, API, STATUS, PLATFORMS, useFetch, LOC, iso, addDays, arDate, Badge } from "../lib.js";

/* ---------- Calendar ---------- */
export function Calendar({ pid }) {
  const [mode, setMode] = useState("month");
  const [anchor, setAnchor] = useState(() => { const d = new Date(); return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate())); });
  // weeks start on Saturday (Gulf convention)
  const weekStart = (d) => addDays(d, -((d.getUTCDay() + 1) % 7));
  let first, last;
  if (mode === "month") {
    const m1 = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), 1));
    const m2 = new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() + 1, 0));
    first = weekStart(m1); last = addDays(weekStart(m2), 6);
  } else { first = weekStart(anchor); last = addDays(first, 6); }
  const [items, reload] = useFetch(`/projects/${pid}/calendar?start=${iso(first)}&end=${iso(last)}`);
  const [pubs] = useFetch(`/projects/${pid}/publications`);
  const pubOf = (id) => { const l = (pubs || []).filter((p) => p.content_item_id === id && p.status !== "cancelled"); return l.find((p) => p.status === "published") || l[0]; };
  const [sel, setSel] = useState(null);
  const days = []; for (let d = first; d <= last; d = addDays(d, 1)) days.push(d);
  const byDay = {}; (items || []).forEach((i) => (byDay[i.planned_date] = [...(byDay[i.planned_date] || []), i]));
  const nav = (n) => setAnchor(mode === "month" ? new Date(Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth() + n, 1)) : addDays(anchor, 7 * n));
  const title = anchor.toLocaleDateString(LOC, { month: "long", year: "numeric", timeZone: "UTC" });
  const names = days.slice(0, 7).map((d) => d.toLocaleDateString(LOC, { weekday: "short", timeZone: "UTC" }));
  const today = iso(new Date());
  return html`<div class="card row" style="align-items:center">
      <button onClick=${() => nav(1)}>→</button><strong style="min-width:150px;text-align:center">${title}</strong><button onClick=${() => nav(-1)}>←</button>
      <span class="sp" style="flex:1"></span>
      <button class=${mode === "month" ? "primary" : ""} onClick=${() => setMode("month")}>شهري</button>
      <button class=${mode === "week" ? "primary" : ""} onClick=${() => setMode("week")}>أسبوعي</button>
    </div>
    <div class="cal">${names.map((n) => html`<div class="h">${n}</div>`)}
      ${days.map((d) => { const k = iso(d); const out = mode === "month" && d.getUTCMonth() !== anchor.getUTCMonth();
        return html`<div class=${"day" + (out ? " out" : "") + (k === today ? " today" : "")} style=${mode === "week" ? "min-height:220px" : ""}>
          <div class="n">${d.getUTCDate()}</div>
          ${(byDay[k] || []).map((i) => { const pb = pubOf(i.id); return html`<button class=${"chip " + (pb ? "p-" + pb.status : "s-" + i.status)} title=${i.campaign_name} onClick=${() => setSel(i)}>${pb && pb.status === "published" ? "✓ " : pb ? "⏰ " : ""}${i.headline}</button>`; })}</div>`; })}
    </div>
    ${items && items.length === 0 && html`<p class="muted">لا يوجد محتوى مجدول في هذه الفترة.</p>`}
    ${sel && html`<${CalendarDetail} it=${sel} onClose=${() => setSel(null)} onChanged=${() => { setSel(null); reload(); }} />`}`;
}

function CalendarDetail({ it, onClose, onChanged }) {
  const [hist] = useFetch(`/content-items/${it.id}/history`);
  const hasImg = ["design_ready", "pending_approval", "approved", "rejected"].includes(it.status);
  return html`<div class="modal" onClick=${(e) => e.target === e.currentTarget && onClose()}><div class="box item">
    ${hasImg && html`<img src=${`${API}/content-items/${it.id}/design/image?platform=${it.platform}&s=${it.status}&v=${it.design?.rendered_at || ""}`} alt="" />`}
    <h3>${it.headline}</h3><p style="max-height:none">${it.caption}</p>
    <p class="muted" style="max-height:none">${it.campaign_name} · ${PLATFORMS[it.platform]} · ${arDate(it.planned_date)}</p>
    <${Badge} status=${it.status} />
    ${hist && html`<ul class="list muted">${hist.map((x) => html`<li><span>${STATUS[x.from]} ← ${STATUS[x.to]}</span><span>${new Date(x.at).toLocaleString(LOC)}</span></li>`)}</ul>`}
    <div class="actions" style="margin-top:12px">
      <button onClick=${onClose}>إغلاق</button></div>
  </div></div>`;
}
