/* Entertainment places from Google (restaurants, cafes, parks, play areas...) -> a table and a CSV for Excel. */
import { useState, useMemo } from "preact/hooks";
import { html, api, useFetch, Busy, toastSetter } from "../lib.js";

const COLS = [["name", "الاسم"], ["category", "النوع"], ["area", "المنطقة"], ["phone", "الهاتف"], ["rating", "التقييم"], ["reviews", "مراجعات"], ["address", "العنوان"]];
const CSV_COLS = [["name", "الاسم"], ["category", "النوع"], ["type", "تصنيف جوجل"], ["area", "المنطقة"], ["address", "العنوان"], ["phone", "الهاتف"],
  ["phone_intl", "الهاتف الدولي"], ["website", "الموقع"], ["rating", "التقييم"], ["reviews", "عدد المراجعات"], ["price", "الأسعار"], ["status", "الحالة"],
  ["hours", "مواعيد العمل"], ["lat", "خط العرض"], ["lng", "خط الطول"], ["maps_url", "رابط الخريطة"]];

function load(key, fallback) { try { const v = localStorage.getItem("places:" + key); return v ? JSON.parse(v) : fallback; } catch { return fallback; } }
function keep(key, v) { try { localStorage.setItem("places:" + key, JSON.stringify(v)); } catch {} }

function downloadCsv(rows) {
  const cell = (v) => { const s = v == null ? "" : String(v); return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  const text = "﻿" + [CSV_COLS.map((c) => c[1]).join(","), ...rows.map((r) => CSV_COLS.map(([k]) => cell(r[k])).join(","))].join("\r\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  a.download = `places-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function PlacesPage() {
  const [meta] = useFetch("/places/categories");
  const [cats, setCats] = useState(() => load("cats", ["restaurants", "cafes", "parks", "kids_play"]));
  const [custom, setCustom] = useState(() => load("custom", ""));
  const [areas, setAreas] = useState(() => load("areas", ""));
  const [minRating, setMinRating] = useState(0);
  const [minReviews, setMinReviews] = useState(0);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState(() => load("last", null));
  const [filter, setFilter] = useState("");
  const [sort, setSort] = useState("reviews");
  const [onlyPhone, setOnlyPhone] = useState(false);

  const areaList = areas.split(/\n|،|,/).map((a) => a.trim()).filter(Boolean);
  const customList = custom.split(/\n|،|,/).map((a) => a.trim()).filter(Boolean);
  const pairs = (cats.length + customList.length) * Math.max(1, areaList.length);
  const toggle = (k) => setCats(cats.includes(k) ? cats.filter((c) => c !== k) : [...cats, k]);

  const run = async (e) => {
    e.preventDefault();
    keep("cats", cats); keep("custom", custom); keep("areas", areas);
    setBusy(true);
    try {
      const r = await api("/places/search", { method: "POST", body: { categories: [...cats, ...customList], areas: areaList, min_rating: +minRating, min_reviews: +minReviews } });
      setRes(r); keep("last", r);
      toastSetter(`لقينا ${r.places.length} مكان`, true);
    } catch {} finally { setBusy(false); }
  };

  const rows = useMemo(() => {
    if (!res) return [];
    const q = filter.trim();
    let list = res.places.filter((p) => (!onlyPhone || p.phone) && (!q || [p.name, p.address, p.category, p.area].some((v) => (v || "").includes(q))));
    const num = (v) => (v == null ? -1 : v);
    list = [...list].sort(sort === "name" ? (a, b) => a.name.localeCompare(b.name, "ar") : (a, b) => num(b[sort]) - num(a[sort]));
    return list;
  }, [res, filter, sort, onlyPhone]);

  if (!meta) return html`<${Busy} text="تحميل..." />`;
  return html`<section>
    <h1>أماكن ترفيهية من جوجل</h1>
    <p class="muted">مطاعم وكافيهات ومنتزهات وأماكن ألعاب… الاسم والعنوان والهاتف والموقع والتقييم، من Google Places الرسمي. نزّلها CSV وافتحها في Excel.</p>
    ${!meta.configured && html`<p class="role-note">لسه مفيش مفتاح Google Places. شغّل <b>set-google-places.bat</b> والصق المفتاح، وبعدين start.bat. الخطوات في docs/places-ar.md.</p>`}
    <form class="card" onSubmit=${run}>
      <label><b>نوع المكان</b></label>
      <div class="row" style="flex-wrap:wrap;gap:6px;margin:6px 0 10px">
        ${meta.categories.map((c) => html`<button type="button" key=${c.key} class=${"chip-btn" + (cats.includes(c.key) ? " on" : "")} onClick=${() => toggle(c.key)}>${c.label}</button>`)}
      </div>
      <div class="row" style="flex-wrap:wrap;gap:12px">
        <label class="field">المناطق أو المدن (سطر لكل منطقة)
          <textarea rows="4" value=${areas} onInput=${(e) => setAreas(e.target.value)} placeholder=${"مدينة نصر\nالتجمع الخامس\nالشيخ زايد"}></textarea></label>
        <label class="field">أنواع إضافية بكلماتك (اختياري، سطر لكل نوع)
          <textarea rows="4" value=${custom} onInput=${(e) => setCustom(e.target.value)} placeholder=${"بادل\nبيتزا\nمطعم سوري"}></textarea></label>
      </div>
      <div class="row" style="flex-wrap:wrap;gap:12px;align-items:end">
        <label class="field">أقل تقييم <input type="number" min="0" max="5" step="0.1" value=${minRating} onInput=${(e) => setMinRating(e.target.value)} /></label>
        <label class="field">أقل عدد مراجعات <input type="number" min="0" step="1" value=${minReviews} onInput=${(e) => setMinReviews(e.target.value)} /></label>
        <button class="primary" disabled=${busy || !meta.configured || !(cats.length + customList.length) || pairs > meta.max_queries}>${busy ? "جارٍ البحث…" : "ابحث"}</button>
      </div>
      <p class="muted" style="font-size:13px;margin:8px 0 0">${pairs} عملية بحث (كل نوع × كل منطقة، حتى 60 مكان لكل واحدة)${pairs > meta.max_queries ? ` — الحد ${meta.max_queries}، قلّل الأنواع أو المناطق` : ""}.</p>
    </form>
    ${busy && html`<${Busy} text="بنسحب البيانات من جوجل… ممكن ياخد دقيقة" />`}
    ${res && !busy && html`<div class="card">
      <div class="row" style="flex-wrap:wrap;gap:10px;align-items:center">
        <b>${rows.length} من ${res.places.length} مكان</b>
        <input style="max-width:220px" placeholder="فلترة بالاسم أو العنوان" value=${filter} onInput=${(e) => setFilter(e.target.value)} />
        <select style="width:auto" value=${sort} onChange=${(e) => setSort(e.target.value)}>
          <option value="reviews">الأكثر مراجعات</option><option value="rating">الأعلى تقييمًا</option><option value="name">بالاسم</option></select>
        <label style="display:flex;gap:6px;align-items:center;width:auto"><input type="checkbox" style="width:auto" checked=${onlyPhone} onChange=${(e) => setOnlyPhone(e.target.checked)} /> اللي ليها رقم بس</label>
        <span class="sp" style="flex:1"></span>
        <button class="primary" disabled=${!rows.length} onClick=${() => downloadCsv(rows)}>تنزيل CSV (Excel)</button>
      </div>
      ${res.errors?.length > 0 && html`<p class="warn-line">بعض عمليات البحث ما كملتش: ${res.errors.slice(0, 3).join(" · ")}</p>`}
      <div style="overflow-x:auto;margin-top:10px"><table class="tbl">
        <thead><tr>${COLS.map(([, h]) => html`<th>${h}</th>`)}<th></th></tr></thead>
        <tbody>${rows.slice(0, 500).map((p) => html`<tr key=${p.id}>
          <td><b>${p.name}</b>${p.website && html`<br /><a href=${p.website} target="_blank" rel="noopener" class="muted" style="font-size:12px">الموقع</a>`}</td>
          <td>${p.category}</td><td>${p.area}</td>
          <td dir="ltr" style="white-space:nowrap">${p.phone ? html`<a href=${"tel:" + (p.phone_intl || p.phone).replace(/\s/g, "")}>${p.phone}</a>` : "—"}</td>
          <td>${p.rating ?? "—"}</td><td>${p.reviews}</td><td class="muted" style="font-size:12px">${p.address}</td>
          <td><a href=${p.maps_url} target="_blank" rel="noopener">الخريطة</a></td></tr>`)}</tbody>
      </table></div>
      ${rows.length > 500 && html`<p class="muted">بيظهر أول 500 بس؛ ملف CSV فيه الكل.</p>`}
    </div>`}
  </section>`;
}
