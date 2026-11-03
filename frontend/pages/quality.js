/* Quality report of a post (measured by the design renderer + copy checks): shown on every card before approval. */
import { h } from "preact";
import { useState } from "preact/hooks";
import htm from "htm";

const html = htm.bind(h);

/* Approve path for an item: a known problem is approved only after an explicit confirmation (null = cancelled). */
export function approvePath(id, qa) {
  const errors = (qa?.issues || []).filter((i) => i.severity === "error");
  if (!errors.length) return `/content-items/${id}/approve`;
  const ok = confirm(`فحص الجودة وجد ${errors.length === 1 ? "مشكلة" : errors.length + " مشكلات"}:\n- ${errors.map((e) => e.message).join("\n- ")}\n\nتعتمد المنشور رغم ذلك؟`);
  return ok ? `/content-items/${id}/approve?force=true` : null;
}

export function Quality({ qa }) {
  const [open, setOpen] = useState(false);
  if (!qa || !qa.issues) return null;
  const unchecked = qa.visual_checked === false
    ? html`<p class="check warn-line">⚠ التصميم لم يُفحص بصريًا (رُسم بالمحرك البديل): راجعه بعينك أو أعد التصميم</p>` : null;
  if (qa.issues.length === 0) return unchecked || html`<p class="check ok">✓ فحص الجودة: لا ملاحظات</p>`;
  const errors = qa.issues.filter((i) => i.severity === "error"), warns = qa.issues.filter((i) => i.severity !== "error");
  const head = errors.length ? `✗ فحص الجودة: ${errors.length} مشكلة${warns.length ? ` و${warns.length} ملاحظة` : ""}` : `⚠ فحص الجودة: ${warns.length} ملاحظة`;
  return html`${unchecked}<div class=${"check qa" + (errors.length ? " bad" : "")}>
    <p class=${errors.length ? "bad" : "warn"} style="cursor:pointer" onClick=${() => setOpen(!open)}>${head} ${open ? "▴" : "▾"}</p>
    ${(open || errors.length > 0) && html`<ul class="qa-list">${[...errors, ...warns].map((i) => html`<li class=${i.severity === "error" ? "bad" : "warn"}>${i.message}</li>`)}</ul>`}
  </div>`;
}
