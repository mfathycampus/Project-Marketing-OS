/* Quality report of a post (measured by the design renderer + copy checks): shown on every card before approval. */
import { h } from "preact";
import { useState } from "preact/hooks";
import htm from "htm";

const html = htm.bind(h);

export function Quality({ qa }) {
  const [open, setOpen] = useState(false);
  if (!qa || !qa.issues) return null;
  if (qa.issues.length === 0) return html`<p class="check ok">✓ فحص الجودة: لا ملاحظات</p>`;
  const errors = qa.issues.filter((i) => i.severity === "error"), warns = qa.issues.filter((i) => i.severity !== "error");
  const head = errors.length ? `✗ فحص الجودة: ${errors.length} مشكلة${warns.length ? ` و${warns.length} ملاحظة` : ""}` : `⚠ فحص الجودة: ${warns.length} ملاحظة`;
  return html`<div class=${"check qa" + (errors.length ? " bad" : "")}>
    <p class=${errors.length ? "bad" : "warn"} style="cursor:pointer" onClick=${() => setOpen(!open)}>${head} ${open ? "▴" : "▾"}</p>
    ${(open || errors.length > 0) && html`<ul class="qa-list">${[...errors, ...warns].map((i) => html`<li class=${i.severity === "error" ? "bad" : "warn"}>${i.message}</li>`)}</ul>`}
  </div>`;
}
