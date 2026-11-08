/* Home ("اليوم"): what needs you now, across every project — approvals, recordings, today's posts, problems. */
import { html, PLATFORMS, fmtTime, useFetch, Busy } from "../lib.js";

function Stat({ n, label, href, tone }) {
  const body = html`<b class=${tone && n ? tone : ""}>${n}</b><span>${label}</span>`;
  return href && n ? html`<a class="stat" href=${href}>${body}</a>` : html`<div class="stat">${body}</div>`;
}

export function Home() {
  const [d] = useFetch("/dashboard");
  if (!d) return html`<${Busy} text="تحميل..." />`;
  if (!d.projects.length) return null;
  const t = d.totals;
  const first = (k) => d.projects.find((p) => p[k] > 0);
  const todo = [];
  if (t.pending) todo.push(html`<a class="todo" href=${`#/p/${first("pending").id}/approvals`}><b>${t.pending}</b> منشور مستني اعتمادك</a>`);
  if (t.voice_waiting) todo.push(html`<a class="todo" href=${`#/p/${first("voice_waiting").id}/voice`}><b>${t.voice_waiting}</b> فيديو مستني صوتك</a>`);
  if (t.comments_waiting) todo.push(html`<a class="todo" href=${`#/p/${first("comments_waiting").id}/comments`}><b>${t.comments_waiting}</b> تعليق مستني ردك</a>`);
  if (t.attention) todo.push(html`<a class="todo bad" href=${`#/p/${first("attention").id}/publish`}><b>${t.attention}</b> منشور محتاج تدخّلك (فشل أو نشر يدوي)</a>`);
  return html`<section class="home">
    <h1>اليوم</h1>
    ${todo.length ? html`<div class="todos">${todo}</div>` : html`<p class="check ok">✓ مفيش حاجة مستنياك دلوقتي</p>`}
    <div class="grid">${d.projects.map((p) => html`<div class="card proj-card" key=${p.id}>
      <div class="ap-row"><h2><a href=${`#/p/${p.id}/autopilot`}>${p.name}</a></h2>
        <span class=${"badge" + (p.autopilot ? " p-published" : "")}>${p.autopilot ? "الطيار الآلي شغّال" : "الطيار الآلي متوقف"}</span></div>
      <div class="stats">
        <${Stat} n=${p.pending} label="للاعتماد" href=${`#/p/${p.id}/approvals`} tone="warn" />
        <${Stat} n=${p.today_scheduled} label="مجدول اليوم" href=${`#/p/${p.id}/publish`} />
        <${Stat} n=${p.today_published} label="اتنشر اليوم" />
        <${Stat} n=${p.attention} label="محتاج تدخّل" href=${`#/p/${p.id}/publish`} tone="bad" />
      </div>
      ${p.comments_waiting > 0 && html`<p><a href=${`#/p/${p.id}/comments`}>💬 ${p.comments_waiting} تعليق مستني ردك</a></p>`}
      ${p.voice_waiting > 0 && html`<p><a href=${`#/p/${p.id}/voice`}>🎙 ${p.voice_waiting} فيديو مستني صوتك</a></p>`}
      <p class="muted" style="margin:0;font-size:13px">${p.next ? `المنشور الجاي: ${fmtTime(p.next.at)} · ${PLATFORMS[p.next.platform] || p.next.platform} · ${p.next.headline}` : "مفيش منشورات مجدولة"}</p>
    </div>`)}</div>
  </section>`;
}
