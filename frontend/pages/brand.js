/* Brand Brain: brand profile, audience, rules and logos. */
import { useState, useEffect } from "preact/hooks";
import { html, api, API, useFetch, mediaPath, Busy, LogoPicker } from "../lib.js";

/* ---------- Brand Brain ---------- */
export function BrandBrain({ pid }) {
  const [bb, reload] = useFetch(`/projects/${pid}/brand-brain`);
  const [brand, setBrand] = useState(null);
  const [aud, setAud] = useState(null);
  const [prod, setProd] = useState({ name: "", price: "", description: "", features: "" });
  const [rule, setRule] = useState({ kind: "forbidden_word", text: "" });
  const [media] = useFetch(mediaPath(pid));
  useEffect(() => { if (bb) { setBrand(bb.brand || { name: "", description: "", mission: "", tone: "", language: "ar", dialect: "", primary_color: "#0F766E", secondary_color: "#F59E0B", logo_position: "top_right", video_template: "classic" }); setAud(bb.audience || { demographics: "", interests: [], pain_points: [], goals: [] }); } }, [bb && bb.products.length, bb && bb.rules.length, bb === null]);
  if (!bb || !brand || !aud) return html`<${Busy} text="تحميل..." />`;
  const split = (s) => s.split(/[،,\n]/).map((x) => x.trim()).filter(Boolean);
  const saveBrand = async (e) => { e.preventDefault(); await api(`/projects/${pid}/brand`, { method: "PUT", body: brand }); await api(`/projects/${pid}/audience`, { method: "PUT", body: aud }); reload(); };
  const addProd = async (e) => { e.preventDefault(); await api(`/projects/${pid}/products`, { method: "POST", body: { ...prod, features: split(prod.features) } }); setProd({ name: "", price: "", description: "", features: "" }); reload(); };
  const addRule = async (e) => { e.preventDefault(); await api(`/projects/${pid}/rules`, { method: "POST", body: rule }); setRule({ ...rule, text: "" }); reload(); };
  const B = (k, v) => setBrand({ ...brand, [k]: v });
  const A = (k, v) => setAud({ ...aud, [k]: v });
  return html`<form class="card" onSubmit=${saveBrand}>
      <h2>العلامة والجمهور</h2>
      <div class="row">
        <div class="field"><label>اسم العلامة</label><input required value=${brand.name} onInput=${(e) => B("name", e.target.value)} /></div>
        <div class="field"><label>النبرة</label><input value=${brand.tone} onInput=${(e) => B("tone", e.target.value)} placeholder="ودية، رسمية..." /></div>
        <div class="field"><label>اللهجة</label><input value=${brand.dialect} onInput=${(e) => B("dialect", e.target.value)} placeholder="خليجي، فصحى مبسطة" /></div>
        <div class="field" style="max-width:120px"><label>اللون الأساسي</label><input type="color" value=${brand.primary_color} onInput=${(e) => B("primary_color", e.target.value)} /></div>
        <div class="field" style="max-width:120px"><label>اللون الثانوي</label><input type="color" value=${brand.secondary_color} onInput=${(e) => B("secondary_color", e.target.value)} /></div>
        <${LogoPicker} pid=${pid} value=${brand.logo_media_id} media=${media} onChange=${(v) => B("logo_media_id", v)} />
        <${LogoPicker} pid=${pid} light label="الشعار الأبيض (للخلفيات الداكنة)" value=${brand.logo_light_media_id} media=${media} onChange=${(v) => B("logo_light_media_id", v)} />
        <div class="field" style="flex:0 0 180px"><label>موضع الشعار في المنشور</label><select value=${brand.logo_position || "top_right"} onChange=${(e) => B("logo_position", e.target.value)}>
          <option value="top_right">أعلى اليمين</option><option value="top_left">أعلى اليسار</option><option value="bottom_right">أسفل اليمين</option><option value="bottom_left">أسفل اليسار</option></select></div>
        <div class="field" style="flex:0 0 180px"><label>الموقع (للبطاقة الختامية)</label><input dir="ltr" value=${brand.website || ""} onInput=${(e) => B("website", e.target.value)} placeholder="maeen.app" /></div>
        <div class="field" style="flex:0 0 200px"><label>العرض (اختياري)</label><input value=${brand.offer || ""} onInput=${(e) => B("offer", e.target.value)} placeholder="جرّب مجانًا 7 أيام" /></div>
        <div class="field" style="flex:0 0 200px"><label>شكل الفيديو</label><select value=${brand.video_style || "auto"} onChange=${(e) => B("video_style", e.target.value)}>
          <option value="auto">متنوّع فاتح (موصى به)</option><option value="clean">أبيض نظيف</option><option value="cream">كريمي دافئ</option>
          <option value="tint">لون العلامة الفاتح</option><option value="sun">اللون الثانوي</option><option value="corporate">رسمي</option>
          <option value="modern">داكن متدرّج (القديم)</option><option value="calm">داكن هادئ</option><option value="energetic">داكن حماسي</option></select></div>
        <div class="field" style="flex:0 0 220px"><label>قالب الفيديو</label><select value=${brand.video_template || "classic"} onChange=${(e) => B("video_template", e.target.value)}>
          ${(bb.video_templates || []).map((t) => html`<option value=${t.key} title=${t.description}>${t.label}</option>`)}</select></div>
        <div class="field" style="flex:0 0 200px"><label>صوت الفيديو</label><select value=${brand.video_voice || "auto"} onChange=${(e) => B("video_voice", e.target.value)}>
          <option value="muse">صوت Muse (افتراضي، يولّد تلقائيًا)</option><option value="auto">تعليق صوتي آلي + موسيقى</option><option value="mine">صوتي أنا (أسجّل السطور من «صوتي»)</option><option value="clone">صوتي (توليد تلقائي من غير تسجيل)</option><option value="off">موسيقى + نص فقط (بدون تعليق)</option></select></div>
      </div>
      <p><label>وصف النشاط</label><textarea value=${brand.description} onInput=${(e) => B("description", e.target.value)}></textarea></p>
      <p><label>الرسالة</label><input value=${brand.mission} onInput=${(e) => B("mission", e.target.value)} /></p>
      <p><label>الجمهور المستهدف</label><input value=${aud.demographics} onInput=${(e) => A("demographics", e.target.value)} placeholder="عائلات في الرياض" /></p>
      <div class="row">
        <div class="field"><label>الاهتمامات (افصل بفاصلة)</label><input value=${aud.interests.join("، ")} onInput=${(e) => A("interests", split(e.target.value))} /></div>
        <div class="field"><label>نقاط الألم</label><input value=${aud.pain_points.join("، ")} onInput=${(e) => A("pain_points", split(e.target.value))} /></div>
        <div class="field"><label>الأهداف</label><input value=${aud.goals.join("، ")} onInput=${(e) => A("goals", split(e.target.value))} /></div>
      </div>
      <${VoiceCharter} value=${brand.voice_charter} onChange=${(v) => B("voice_charter", v)} />
      <${FeatureTopics} pid=${pid} value=${brand.feature_topics} media=${media} onChange=${(v) => B("feature_topics", v)} />
      <p><button class="primary">حفظ</button></p>
    </form>
    <div class="card"><h2>المنتجات والخدمات</h2>
      <ul class="list">${bb.products.map((p) => html`<li><span>${p.name} <span class="muted">${p.price}</span></span><button class="danger" onClick=${async () => { await api(`/projects/${pid}/products/${p.id}`, { method: "DELETE" }); reload(); }}>حذف</button></li>`)}</ul>
      <form class="row" style="margin-top:12px" onSubmit=${addProd}>
        <div class="field"><label>الاسم</label><input required value=${prod.name} onInput=${(e) => setProd({ ...prod, name: e.target.value })} /></div>
        <div class="field"><label>السعر</label><input value=${prod.price} onInput=${(e) => setProd({ ...prod, price: e.target.value })} placeholder="49 ريال" /></div>
        <div class="field"><label>الوصف</label><input value=${prod.description} onInput=${(e) => setProd({ ...prod, description: e.target.value })} /></div>
        <button class="primary">إضافة</button>
      </form></div>
    <div class="card"><h2>قواعد العلامة</h2>
      <ul class="list">${bb.rules.map((r) => html`<li><span>${{ forbidden_word: "كلمة ممنوعة", must_do: "يجب", must_not: "يمنع" }[r.kind]}: ${r.text}</span><button class="danger" onClick=${async () => { await api(`/projects/${pid}/rules/${r.id}`, { method: "DELETE" }); reload(); }}>حذف</button></li>`)}</ul>
      <form class="row" style="margin-top:12px" onSubmit=${addRule}>
        <div class="field" style="max-width:180px"><label>النوع</label><select value=${rule.kind} onChange=${(e) => setRule({ ...rule, kind: e.target.value })}><option value="forbidden_word">كلمة ممنوعة</option><option value="must_do">يجب</option><option value="must_not">يمنع</option></select></div>
        <div class="field"><label>النص</label><input required value=${rule.text} onInput=${(e) => setRule({ ...rule, text: e.target.value })} /></div>
        <button class="primary">إضافة</button>
      </form></div>`;
}

/* The owner's fixed voice: first person, convictions, one light call to action, no price (backend content/voice.py). */
function VoiceCharter({ value, onChange }) {
  const v = { enabled: false, rule: "صوت ثابت، بداية متغيّرة، ونهاية واحدة واضحة", persona: "", convictions: [], no_price: true, ...(value || {}) };
  const set = (k, x) => onChange({ ...v, [k]: x });
  const setC = (i, k, x) => set("convictions", v.convictions.map((c, j) => (j === i ? { ...c, [k]: x } : c)));
  return html`<fieldset class="card" style="margin:12px 0">
    <legend>صوت صاحب المشروع</legend>
    <p class="muted">صوت ثابت في كل منشور مهما تغيّرت الحملة: بصيغة المتكلم، بداية متغيّرة (موقف، سؤال، رقم، اعتراف)، ونهاية واحدة خفيفة (جرّب، راسلني، احفظ، شارك).</p>
    <p><label><input type="checkbox" checked=${v.enabled} onChange=${(e) => set("enabled", e.target.checked)} /> تفعيل الصوت الثابت</label>
      <label style="margin-inline-start:16px"><input type="checkbox" checked=${v.no_price} onChange=${(e) => set("no_price", e.target.checked)} /> بدون ذكر السعر أو دفع للبيع</label></p>
    <p><label>القاعدة</label><input value=${v.rule} onInput=${(e) => set("rule", e.target.value)} /></p>
    <p><label>من المتكلم</label><input value=${v.persona} onInput=${(e) => set("persona", e.target.value)} placeholder="أنا محمد، بنيت معين بنفسي" /></p>
    ${v.convictions.map((c, i) => html`<div class="row">
      <div class="field"><label>القناعة ${i + 1}</label><input value=${c.title} onInput=${(e) => setC(i, "title", e.target.value)} /></div>
      <div class="field" style="flex:2"><label>اللحظات التي عشتها</label><textarea value=${c.story} onInput=${(e) => setC(i, "story", e.target.value)}></textarea></div>
      <button type="button" class="danger" onClick=${() => set("convictions", v.convictions.filter((_, j) => j !== i))}>حذف</button></div>`)}
    ${v.convictions.length < 5 && html`<p><button type="button" onClick=${() => set("convictions", [...v.convictions, { title: "", story: "" }])}>إضافة قناعة</button></p>`}
    <h3>نهاية ثابتة لكل منشور (فيسبوك وإنستغرام ويوتيوب وتيك توك — مش لينكدإن)</h3>
    <p class="muted">بتبقى الدعوة الوحيدة في المنشور. شغّالة حتى لو الصوت الثابت مقفول.</p>
    <p><label>الجملة</label><textarea rows="2" value=${v.standing_cta || ""} onInput=${(e) => set("standing_cta", e.target.value)} placeholder="حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق وأبعت لك كود الخطة المجانية: 30 دقيقة كل شهر."></textarea></p>
    <p><label>نسخة قصيرة للتصميم والفيديو (40 حرف)</label><input maxlength="40" value=${v.standing_cta_short || ""} onInput=${(e) => set("standing_cta_short", e.target.value)} placeholder="اكتب «تجربة» في التعليقات" /></p>
    <p><label><input type="checkbox" checked=${!!v.cta_backfill} onChange=${(e) => set("cta_backfill", e.target.checked)} /> الصفحة تكتبها تعليق على كل منشور (الجديد أول ما يتنشر، والقديم)</label>
      <label style="margin-inline-start:16px"><input type="checkbox" checked=${v.standing_cta_in_caption !== false} onChange=${(e) => set("standing_cta_in_caption", e.target.checked)} /> وكمان في آخر نص كل منشور جديد</label></p>
  </fieldset>`;
}

/* The product's features: every post (and every reel) shows one of them in turn, with its own screens
   (backend content/topics.py), so the content is not about one feature only. */
function FeatureTopics({ pid, value, media, onChange }) {
  const rows = value || [];
  const picked = new Set(rows.flatMap((r) => r.media_ids || []));
  const screens = (media || []).filter((m) => m.kind !== "audio" && (m.status !== "hold" || picked.has(m.id)));  // hold: not offered for a new pick, kept visible only to unpick
  const setR = (i, k, x) => onChange(rows.map((r, j) => (j === i ? { ...r, [k]: x } : r)));
  const toggle = (i, id) => {
    const ids = rows[i].media_ids || [];
    setR(i, "media_ids", ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id].slice(0, 6));
  };
  return html`<fieldset class="card" style="margin:12px 0">
    <legend>مميزات المنتج (محاور المحتوى)</legend>
    <p class="muted">كل منشور وكل ريل بيتكلم عن ميزة واحدة من دول بالدور، الأقل ظهورًا الأول، وبيعرض شاشاتها هي. اختار لكل ميزة شاشاتها من <a href=${`#/media?p=${pid}`}>وسائط المشروع</a> (حتى 6).</p>
    ${rows.map((r, i) => html`<div class="card" style="margin:8px 0">
      <div class="row">
        <div class="field" style="flex:0 0 220px"><label>الميزة ${i + 1}</label><input maxlength="80" value=${r.title} onInput=${(e) => setR(i, "title", e.target.value)} placeholder="سجّلني" /></div>
        <div class="field" style="flex:2"><label>بتعمل إيه ولمين (اللحظة اللي بتوفرها)</label><textarea maxlength="500" value=${r.pitch} onInput=${(e) => setR(i, "pitch", e.target.value)}></textarea></div>
        <label style="flex:0 0 auto"><input type="checkbox" checked=${r.enabled !== false} onChange=${(e) => setR(i, "enabled", e.target.checked)} /> ضمن الدور</label>
        <button type="button" class="danger" onClick=${() => onChange(rows.filter((_, j) => j !== i))}>حذف</button>
      </div>
      <div class="row" style="gap:6px;flex-wrap:wrap">
        ${screens.map((m) => {
          const on = (r.media_ids || []).includes(m.id);
          return html`<button type="button" title=${m.description || m.filename} onClick=${() => toggle(i, m.id)}
            style=${`padding:2px;border-radius:8px;border:2px solid ${on ? "var(--primary, #0F766E)" : "transparent"};opacity:${on ? 1 : 0.55}`}>
            <img src=${`${API}/media/${m.id}/poster`} alt="" style="height:64px;max-width:90px;object-fit:cover;border-radius:6px" />
            ${m.kind === "video" && html`<div style="font-size:11px">🎬</div>`}</button>`;
        })}
        ${!screens.length && html`<span class="muted">مفيش وسائط في المشروع لسه.</span>`}
      </div></div>`)}
    ${rows.length < 16 && html`<p><button type="button" onClick=${() => onChange([...rows, { title: "", pitch: "", media_ids: [], enabled: true }])}>إضافة ميزة</button></p>`}
  </fieldset>`;
}
