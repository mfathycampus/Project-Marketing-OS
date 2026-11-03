"""Professional social templates (HTML/CSS, rendered by Chromium) that adapt to any canvas size.

One small design system is shared by all templates: brand header (logo + eyebrow chip), display headline,
supporting text, a device frame for the product screenshot (a phone for tall screenshots, a desktop window for
wide ones), content cards and a call-to-action footer. The layout switches between three arrangements:

  wide   (LinkedIn 1200x627 ...)  text column beside the media column
  square (1080x1080)              text beside the media when there is a screenshot, stacked otherwise
  tall   (4:5 posts, stories)     stacked: header, headline, media, cards, CTA

A tiny script shrinks the type until nothing overflows, so long Arabic headlines never get clipped.
"""
import base64
import io
import mimetypes
import os
from html import escape
from pathlib import Path

from PIL import Image

DARK_TEMPLATES = {"offer_square", "announcement_story", "steps_square"}


def _data_uri(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    mime = mimetypes.guess_type(path)[0] or "image/png"
    return f"data:{mime};base64," + base64.b64encode(Path(path).read_bytes()).decode("ascii")


def _ratio(path: str) -> float | None:
    try:
        with Image.open(path) as im:
            return im.width / max(1, im.height)
    except (OSError, ValueError):
        return None


def _hex(c: str, fallback: str) -> str:
    c = (c or "").strip()
    return c if len(c) == 7 and c.startswith("#") else fallback


def _mix(c1: str, c2: str, k: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * k):02x}" for x, y in zip(a, b))


def luminance(c: str) -> float:
    """WCAG relative luminance of #rrggbb."""
    out = []
    for i in (1, 3, 5):
        v = int(c[i:i + 2], 16) / 255
        out.append(v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(a: str, b: str) -> float:
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def ink_on(bg: str, light: str = "#ffffff", dark: str = "#1a1a1a") -> str:
    """The text color (light or dark) that reads best on `bg`."""
    return light if contrast(light, bg) >= contrast(dark, bg) else dark


def readable(c: str, on: str, target: float = 4.5) -> str:
    """`c` darkened (or lightened) step by step until it reaches `target` contrast on `on` — keeps the brand hue."""
    toward = "#000000" if luminance(on) > 0.3 else "#ffffff"
    k, out = 0.0, c
    while contrast(out, on) < target and k < 1:
        k = round(k + 0.08, 2)
        out = _mix(c, toward, min(k, 1))
    return out


CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:var(--W);height:var(--H);overflow:hidden}
body{font-family:"Tajawal","Noto Sans Arabic",sans-serif;color:var(--fg);background:var(--bg);position:relative;
 -webkit-font-smoothing:antialiased;text-rendering:geometricPrecision}
.bg{position:absolute;inset:0;z-index:0;overflow:hidden}
.bg .g1{position:absolute;width:calc(var(--u)*900);height:calc(var(--u)*900);border-radius:50%;
 background:radial-gradient(circle,var(--glow1) 0%,transparent 65%);top:calc(var(--u)*-380);inset-inline-start:calc(var(--u)*-260)}
.bg .g2{position:absolute;width:calc(var(--u)*760);height:calc(var(--u)*760);border-radius:50%;
 background:radial-gradient(circle,var(--glow2) 0%,transparent 65%);bottom:calc(var(--u)*-340);inset-inline-end:calc(var(--u)*-240)}
.bg .dots{position:absolute;inset:0;opacity:var(--dots);
 background-image:radial-gradient(var(--dotc) calc(var(--u)*1.6),transparent calc(var(--u)*1.8));
 background-size:calc(var(--u)*34) calc(var(--u)*34);
 -webkit-mask-image:linear-gradient(160deg,#000 0%,transparent 55%)}
.deco{display:none;position:absolute;pointer-events:none}
.look-paper .d1{display:block;width:calc(var(--u)*620);height:calc(var(--u)*620);border-radius:50%;background:var(--deco1);
 top:calc(var(--u)*-300);inset-inline-start:calc(var(--u)*-240)}
.look-paper .d2{display:block;width:calc(var(--u)*130);height:calc(var(--u)*130);border-radius:50%;
 border:calc(var(--u)*12) solid var(--deco2);top:calc(var(--u)*150);inset-inline-start:calc(var(--u)*-50)}
.look-cream .d1{display:block;width:150%;height:calc(var(--u)*260);background:var(--deco2);opacity:.45;
 transform:rotate(-8deg);bottom:calc(var(--u)*-120);left:-25%}
.look-cream .d2{display:block;width:calc(var(--u)*90);height:calc(var(--u)*90);background:var(--deco1);
 border-radius:calc(var(--u)*22);transform:rotate(18deg);top:calc(var(--u)*70);inset-inline-start:calc(var(--u)*60)}
.look-tint .d1{display:block;width:calc(var(--u)*520);height:calc(var(--u)*520);border-radius:50%;background:#ffffff;
 opacity:.55;bottom:calc(var(--u)*-220);inset-inline-start:calc(var(--u)*-160)}
.look-sun .d1{display:block;width:calc(var(--u)*760);height:calc(var(--u)*760);border-radius:50%;background:#ffffff;opacity:.22;
 bottom:calc(var(--u)*-360);inset-inline-start:calc(var(--u)*-260)}
.look-sun .d2{display:block;width:calc(var(--u)*240);height:calc(var(--u)*240);border-radius:50%;
 border:calc(var(--u)*3) solid rgba(0,0,0,.12);top:calc(var(--u)*-80);inset-inline-start:calc(var(--u)*120)}
.look-frame .d1{display:block;inset:calc(var(--u)*22);border:calc(var(--u)*10) solid var(--primary);border-radius:calc(var(--u)*40)}
.look-frame .d2{display:block;width:calc(var(--u)*200);height:calc(var(--u)*30);background:var(--secondary);
 border-radius:999px;bottom:calc(var(--u)*8);inset-inline-start:calc(var(--u)*90)}
.page{position:relative;z-index:1;width:100%;height:100%;padding:calc(var(--u)*var(--pad));display:flex;
 padding-top:max(calc(var(--u)*var(--pad)),var(--safe-top,0px));padding-bottom:max(calc(var(--u)*var(--pad)),var(--safe-bottom,0px));
 flex-direction:column;gap:calc(var(--u)*28*var(--k))}
.head{display:flex;align-items:center;justify-content:space-between;gap:calc(var(--u)*20);flex:none;min-height:calc(var(--u)*64)}
.logo{height:calc(var(--u)*72);max-width:calc(var(--u)*260);object-fit:contain;display:block}
.brand{font-weight:800;font-size:calc(var(--u)*36);color:var(--accent-text)}
.chip{display:inline-flex;align-items:center;gap:calc(var(--u)*10);padding:calc(var(--u)*12) calc(var(--u)*22);
 border-radius:999px;font-weight:700;font-size:calc(var(--u)*24*var(--k));background:var(--chip-bg);color:var(--chip-fg);
 border:calc(var(--u)*1.5) solid var(--chip-line);white-space:nowrap}
.chip:before{content:"";width:calc(var(--u)*10);height:calc(var(--u)*10);border-radius:50%;background:var(--secondary)}
.body{flex:1;min-height:0;display:flex;gap:calc(var(--u)*44)}
.layout-tall .body,.layout-stack .body{flex-direction:column;gap:calc(var(--u)*30*var(--k))}
.text{display:flex;flex-direction:column;gap:calc(var(--u)*22*var(--k));justify-content:center;min-width:0}
.layout-wide .text,.layout-square .text{flex:1.15}
h1{font-weight:800;font-size:calc(var(--u)*var(--h1)*var(--k));line-height:1.16;letter-spacing:-.01em;color:var(--fg)}
h1 .hl{color:var(--hl);background:linear-gradient(transparent 62%,var(--hl-bg) 62%,var(--hl-bg) 92%,transparent 92%)}
.desc{font-size:calc(var(--u)*var(--p)*var(--k));line-height:1.55;color:var(--muted);font-weight:500}
.media{position:relative;min-width:0;min-height:0;display:flex;align-items:center;justify-content:center}
.layout-wide .media,.layout-square .media{flex:1}
.layout-tall .media,.layout-stack .media{flex:1}
.device{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);width:10px;height:10px;
 filter:drop-shadow(0 calc(var(--u)*30) calc(var(--u)*40) rgba(0,0,0,.28)) drop-shadow(0 calc(var(--u)*6) calc(var(--u)*10) rgba(0,0,0,.18))}
.layout-tall .text,.layout-stack .text{flex:none}
.layout-square .text{flex:1.2}
.phone{border-radius:calc(var(--u)*56);background:#111418;padding:calc(var(--u)*13);border:calc(var(--u)*2) solid #3a4048}
.phone .screen{width:100%;height:100%;border-radius:calc(var(--u)*44);overflow:hidden;position:relative;background:#fff}
.phone .notch{position:absolute;top:calc(var(--u)*24);left:50%;transform:translateX(-50%);width:28%;height:calc(var(--u)*28);
 background:#111418;border-radius:999px;z-index:2}
.window{border-radius:calc(var(--u)*20);background:#fff;overflow:hidden;border:calc(var(--u)*1.5) solid rgba(0,0,0,.08);
 display:flex;flex-direction:column}
.window .bar{height:calc(var(--u)*40);flex:none;background:#eef1f4;display:flex;align-items:center;gap:calc(var(--u)*9);
 padding:0 calc(var(--u)*18);direction:ltr;border-bottom:calc(var(--u)*1.5) solid #e1e5ea}
.window .bar i{width:calc(var(--u)*13);height:calc(var(--u)*13);border-radius:50%;display:block}
.window .screen{flex:1;min-height:0;overflow:hidden;background:#fff}
.screen img{width:100%;height:100%;object-fit:cover;object-position:var(--focus);display:block}
.photo{width:100%;height:100%;border-radius:calc(var(--u)*30);overflow:hidden;
 box-shadow:0 calc(var(--u)*24) calc(var(--u)*48) rgba(0,0,0,.25)}
.photo img{width:100%;height:100%;object-fit:cover;object-position:var(--focus);display:block}
.cards{display:flex;gap:calc(var(--u)*18);flex:none}
.cards.col{flex-direction:column}
.card{flex:1;border-radius:calc(var(--u)*26);padding:calc(var(--u)*24*var(--k)) calc(var(--u)*26*var(--k));display:flex;gap:calc(var(--u)*16);
 align-items:flex-start;font-size:calc(var(--u)*var(--card)*var(--k));line-height:1.4;font-weight:700}
.card .ic{flex:none;width:calc(var(--u)*46*var(--k));height:calc(var(--u)*46*var(--k));border-radius:50%;display:flex;align-items:center;
 justify-content:center;font-size:calc(var(--u)*26*var(--k));font-weight:800}
.card small{display:block;font-size:.72em;font-weight:700;opacity:.75;margin-bottom:calc(var(--u)*4)}
.card.before{background:var(--before-bg);color:var(--before-fg);border:calc(var(--u)*2) solid var(--before-line)}
.card.before .ic{background:var(--before-ic);color:var(--before-fg)}
.card.after{background:var(--primary);color:#fff;box-shadow:0 calc(var(--u)*18) calc(var(--u)*36) var(--after-shadow)}
.card.after .ic{background:var(--secondary);color:#1a1a1a}
.steps{display:flex;flex-direction:column;gap:calc(var(--u)*16*var(--k));flex:none;position:relative}
.step{display:flex;align-items:center;gap:calc(var(--u)*20);background:var(--step-bg);border:calc(var(--u)*1.5) solid var(--step-line);
 border-radius:calc(var(--u)*24);padding:calc(var(--u)*18*var(--k)) calc(var(--u)*22);font-size:calc(var(--u)*var(--card)*var(--k));font-weight:700;
 color:var(--fg)}
.step b{flex:none;width:calc(var(--u)*54*var(--k));height:calc(var(--u)*54*var(--k));border-radius:50%;background:var(--secondary);color:#1a1a1a;
 display:flex;align-items:center;justify-content:center;font-size:calc(var(--u)*28*var(--k));font-weight:800}
.price{align-self:flex-start;background:var(--price-bg);color:var(--price-fg);font-weight:800;border-radius:calc(var(--u)*22);
 padding:calc(var(--u)*10) calc(var(--u)*28);font-size:calc(var(--u)*64*var(--k));line-height:1.2;transform:rotate(-2deg);
 box-shadow:0 calc(var(--u)*14) calc(var(--u)*28) rgba(0,0,0,.22)}
.label{align-self:flex-start;font-weight:700;font-size:calc(var(--u)*24*var(--k));color:var(--secondary)}
.foot{flex:none;display:flex;align-items:center;justify-content:space-between;gap:calc(var(--u)*24)}
.cta{display:inline-flex;align-items:center;gap:calc(var(--u)*16);background:var(--cta-bg);color:var(--cta-fg);font-weight:800;
 border-radius:999px;padding:calc(var(--u)*22*var(--k)) calc(var(--u)*40*var(--k));font-size:calc(var(--u)*var(--ctaf)*var(--k));
 box-shadow:0 calc(var(--u)*16) calc(var(--u)*32) var(--cta-shadow);white-space:nowrap}
.cta .arr{width:calc(var(--u)*44*var(--k));height:calc(var(--u)*44*var(--k));border-radius:50%;background:var(--cta-arr-bg);color:var(--cta-arr-fg);
 display:flex;align-items:center;justify-content:center;font-size:calc(var(--u)*26*var(--k))}
.url{font-weight:700;font-size:calc(var(--u)*26*var(--k));color:var(--muted);direction:ltr}
.quote-mark{font-size:calc(var(--u)*220);line-height:.6;font-weight:800;color:var(--secondary);height:calc(var(--u)*90)}
.layout-wide .foot{margin-top:calc(var(--u)*6)}
"""

FIT_JS = """
<script>
window.__fit=(function(){
  var r=document.documentElement, k=1, H=window.innerHeight;
  function over(){
    var p=document.querySelector('.page');
    if(p.scrollHeight>H+1) return true;
    var b=document.querySelector('.body'); if(b && b.scrollHeight>b.clientHeight+14) return true;
    var f=document.querySelector('.foot'), tx=document.querySelector('.text');  // text running under the CTA
    if(f && tx && tx.getBoundingClientRect().bottom>f.getBoundingClientRect().top+2) return true;
    var els=document.querySelectorAll('.text,.cards,.steps,.foot,.head');
    for(var i=0;i<els.length;i++){ if(els[i].scrollWidth>els[i].clientWidth+2) return true; }
    var t=document.querySelector('.text'); if(t && t.scrollHeight>t.clientHeight+14) return true;  // the tilted price badge pokes out a few px
    return false;
  }
  while(over() && k>0.5){ k-=0.03; r.style.setProperty('--k',k.toFixed(2)); }
  var m=document.querySelector('.media'), d=document.querySelector('.device');
  if(m && m.clientHeight<H*0.16){ m.style.display='none'; }
  else if(m && d){  // largest device of the screenshot's shape that fits the media slot
    var ar=parseFloat(d.getAttribute('data-ar'))||1, bw=m.clientWidth, bh=m.clientHeight;
    var dw=Math.min(bw, bh*ar), dh=dw/ar;
    d.style.width=dw+'px'; d.style.height=dh+'px';
  }
});
</script>
"""


# Instagram / TikTok / Facebook stories draw the profile bar over the top ~12% and the reply box / caption over the
# bottom ~18% of a 9:16 frame: no text or logo may sit there.
SAFE_TOP, SAFE_BOTTOM = 0.12, 0.18
COVER_SAFE = 0.14  # a 9:16 reel cover cropped to 3:4 in the profile grid loses 12.5% at the top and the bottom

# Run after FIT_JS: what a reviewer would catch by eye, measured. Read back by the renderer as window.__qa.
QA_JS = """
<script>
window.__qaRun=(function(){
  var W=window.innerWidth, H=window.innerHeight, issues=[];
  var k=parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--k'))||1;
  var p=document.querySelector('.page');
  if(p && p.scrollHeight>H+1) issues.push({code:'text_overflow', severity:'error'});
  var b=document.querySelector('.body'), f=document.querySelector('.foot');
  if(b && b.scrollHeight>b.clientHeight+14) issues.push({code:'text_overflow', severity:'error'});
  if(b && f){ var tb=document.querySelector('.text'); if(tb && tb.getBoundingClientRect().bottom>f.getBoundingClientRect().top+2)
    issues.push({code:'text_overlap', severity:'error'}); }
  var els=document.querySelectorAll('.head,.text,.cards,.steps,.foot,.cta,h1,.desc');
  var outside=false, unsafe=false, top=parseFloat(SAFE_T)*H, bottom=H-parseFloat(SAFE_B)*H;
  for(var i=0;i<els.length;i++){
    var r=els[i].getBoundingClientRect(); if(!r.width||!r.height) continue;
    if(els[i].scrollWidth>els[i].clientWidth+2 && els[i].tagName!=='H1') outside=true;
    if(r.left<-1||r.top<-1||r.right>W+1||r.bottom>H+1) outside=true;
    if(SAFE_ON && (r.top<top-1||r.bottom>bottom+1)) unsafe=true;
  }
  if(outside) issues.push({code:'text_outside', severity:'error'});
  if(unsafe) issues.push({code:'unsafe_zone', severity:'warning'});
  if(k<=0.5) issues.push({code:'text_overflow', severity:'error'});
  else if(k<0.7) issues.push({code:'text_shrunk', severity:'warning', value:Math.round(k*100)});
  var t=document.querySelector('h1'); if(t){ var fs=parseFloat(getComputedStyle(t).fontSize);
    if(fs<Math.min(W,H)*0.035) issues.push({code:'headline_small', severity:'warning', value:Math.round(fs)}); }
  window.__qa={k:k, issues:issues};
});
// measure only once the embedded fonts are in: a fallback font has other widths and would fool both steps
(document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve()).then(function(){
  window.__fit(); window.__qaRun(); window.__done=true; });
</script>
"""


def layout_for(w: int, h: int, has_media: bool, media_ar: float = 1.0) -> str:
    if w > h * 1.35:
        return "wide"
    if h >= w * 1.2:
        return "tall"
    # a wide app window beside the text gets 40% of the width and can't be read: put it under the text, full width
    return "square" if has_media and media_ar < 1.15 else "stack"


# Looks: the same post in different clothes, rotated so a feed never looks like one template repeated.
# All are light and flat (no dark gradient, no blurred blobs); each has its own background and decoration.
LOOKS = ("paper", "cream", "tint", "sun", "frame")
LOOK_AR = {"paper": "أبيض نظيف", "cream": "كريمي دافئ", "tint": "لون العلامة الفاتح", "sun": "اللون الثانوي",
           "frame": "إطار بلون العلامة"}


def _look_theme(look: str, primary: str, secondary: str) -> dict:
    ink = "#14211f"
    base = {"paper": "#ffffff", "cream": "#fbf5ea", "tint": _mix(primary, "#ffffff", .90), "sun": secondary,
            "frame": "#ffffff"}[look]
    if contrast(ink, base) < 7:
        ink = "#111111"
    accent = readable(primary, base, 4.5)
    cta_bg = primary if contrast(primary, base) >= 1.6 else readable(primary, base, 4.5)
    cta_fg = ink_on(cta_bg)
    on_sun = look == "sun"
    t = {
        "bg": base, "fg": ink, "muted": _mix(ink, base, .32), "glow1": "transparent", "glow2": "transparent",
        "dots": ".55" if look == "tint" else "0", "dotc": f"{primary}40",
        "chip-bg": "#ffffff" if on_sun else f"{primary}14", "chip-fg": accent, "chip-line": f"{primary}2e",
        "accent-text": accent, "hl": accent, "hl-bg": "#ffffff99" if on_sun else f"{secondary}66",
        "step-bg": "#ffffff", "step-line": f"{primary}22",
        "cta-bg": cta_bg, "cta-fg": cta_fg, "cta-shadow": f"{primary}40",
        "cta-arr-bg": "#ffffff" if on_sun else secondary, "cta-arr-fg": "#1a1a1a",
        "before-bg": "#ffffff", "before-fg": "#4e5d58", "before-line": "#dfe5e2", "before-ic": "#eef1ef",
        "after-shadow": f"{primary}44",
        "price-bg": primary if on_sun else secondary, "price-fg": ink_on(primary) if on_sun else ink_on(secondary),
        "deco1": _mix(primary, base, .86), "deco2": _mix(secondary, base, .55) if not on_sun else "#ffffff55",
        "dark": False,
    }
    return t


def _theme(key: str, primary: str, secondary: str, look: str = "") -> dict:
    if look in LOOKS:
        return _look_theme(look, primary, secondary)
    dark = "#0b1f1d"
    if key in DARK_TEMPLATES:
        # white text sits on the whole gradient: a light brand color (yellow, sky blue) is deepened until it reads
        primary = readable(primary, "#ffffff", 4.5)
        deep = _mix(primary, "#000000", .62)
        cta_fg = ink_on(secondary)
        return {
            "bg": f"linear-gradient(155deg,{primary} 0%,{_mix(primary, dark, .55)} 48%,{deep} 100%)",
            "fg": "#ffffff", "muted": "rgba(255,255,255,.82)", "glow1": "rgba(255,255,255,.16)",
            "glow2": f"{secondary}55", "dots": ".18", "dotc": "rgba(255,255,255,.9)",
            "chip-bg": "rgba(255,255,255,.12)", "chip-fg": "#fff", "chip-line": "rgba(255,255,255,.22)",
            "accent-text": "#fff", "hl": readable(secondary, primary, 3.0), "hl-bg": "transparent",
            "step-bg": "rgba(255,255,255,.10)", "step-line": "rgba(255,255,255,.18)",
            "cta-bg": secondary, "cta-fg": cta_fg, "cta-shadow": "rgba(0,0,0,.30)",
            "cta-arr-bg": cta_fg, "cta-arr-fg": secondary,
            "before-bg": "rgba(255,255,255,.08)", "before-fg": "rgba(255,255,255,.88)",
            "before-line": "rgba(255,255,255,.18)", "before-ic": "rgba(255,255,255,.14)",
            "after-shadow": "rgba(0,0,0,.3)", "price-bg": secondary, "price-fg": "#1a1a1a", "dark": True,
        }
    paper = "#f7f4ee" if key == "quote_square" else "#f5f7f6"
    ink = readable(primary, paper, 4.5)  # brand-colored text on the light paper
    cta_fg = ink_on(primary)
    return {
        "bg": f"linear-gradient(170deg,#ffffff 0%,{paper} 60%,{_mix(paper, primary, .10)} 100%)",
        "fg": "#14211f", "muted": "#56645f", "glow1": f"{primary}22", "glow2": f"{secondary}2e",
        "dots": ".35", "dotc": f"{primary}55",
        "chip-bg": f"{primary}14", "chip-fg": ink, "chip-line": f"{primary}2e",
        "accent-text": ink, "hl": ink, "hl-bg": f"{secondary}55",
        "step-bg": "#ffffff", "step-line": f"{primary}22",
        "cta-bg": primary, "cta-fg": cta_fg, "cta-shadow": f"{primary}55",
        "cta-arr-bg": secondary, "cta-arr-fg": "#1a1a1a",
        "before-bg": "#ffffff", "before-fg": "#4e5d58", "before-line": "#dfe5e2", "before-ic": "#eef1ef",
        "after-shadow": f"{primary}44", "price-bg": secondary, "price-fg": "#1a1a1a", "dark": False,
    }


def _media_html(image: str, focus: tuple[float, float] | None) -> tuple[str, str]:
    """(html, device aspect ratio) for the media slot."""
    uri = _data_uri(image)
    if not uri:
        return "", "1"
    ar = _ratio(image) or 1.0
    if ar >= 1.15:  # a whole desktop screen shrunk into a post is unreadable: show the part that matters, larger
        try:
            from app.media.focus import zoom_crop

            with Image.open(image) as im:
                part = zoom_crop(im.convert("RGB"), focus)
                if part.size != im.size:
                    buf = io.BytesIO()
                    part.save(buf, "JPEG", quality=90)
                    uri = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                    ar = part.width / part.height
        except (OSError, ValueError):
            pass
    img = f'<img src="{uri}" alt="">'
    if ar <= 0.72:  # phone screenshot
        return f'<div class="device phone" data-ar="0.49"><div class="notch"></div><div class="screen">{img}</div></div>', "0.49"
    if ar >= 1.15:  # desktop / app window screenshot
        dev_ar = f"{ar / (1 + 40 / 900 * ar):.4f}"  # the title bar adds a little height
        bar = '<div class="bar"><i style="background:#ff5f57"></i><i style="background:#febc2e"></i><i style="background:#28c840"></i></div>'
        return f'<div class="device window" data-ar="{dev_ar}">{bar}<div class="screen">{img}</div></div>', dev_ar
    return f'<div class="device photo-wrap" data-ar="{min(1.6, max(0.75, ar)):.3f}"><div class="photo">{img}</div></div>', "1"


def build_html(req, w: int, h: int) -> str:
    """Full HTML page for `req` (a DesignRequest) at w x h."""
    key = req.template_key
    v = {k: escape((req.values.get(k) or "").strip()) for k in (
        "eyebrow", "headline", "description", "price", "label", "cta", "footer", "before", "after",
        "step_1", "step_2", "step_3")}
    primary, secondary = _hex(req.primary_color, "#0F766E"), _hex(req.secondary_color, "#F59E0B")
    look = req.look if getattr(req, "look", "") in LOOKS else ""
    t = _theme(key, primary, secondary, look)
    logo = req.logo_light if t["dark"] and req.logo_light and os.path.isfile(req.logo_light) else req.logo
    logo_uri = _data_uri(logo)
    media, dev_ar = _media_html(req.image_path, req.image_focus) if key != "quote_square" else ("", "1")
    layout = layout_for(w, h, bool(media), float(dev_ar))
    u = min(w, h) / 1080
    sizes = {"wide": (70, 28, 30, 32, 56), "square": (74, 30, 28, 32, 60), "tall": (88, 34, 32, 36, 64),
             "stack": (92, 34, 32, 36, 64)}[layout]
    h1, p, card, ctaf, pad = sizes
    if key == "quote_square":
        h1 = int(h1 * 1.05)

    head_logo = f'<img class="logo" src="{logo_uri}" alt="">' if logo_uri else (
        f'<div class="brand">{escape(req.brand_name or "")}</div>' if req.brand_name else "<div></div>")
    chip = f'<div class="chip">{v["eyebrow"]}</div>' if v["eyebrow"] else "<div></div>"
    on_left = (req.logo_position or "top_right").endswith("left")
    # RTL: the first child sits on the right
    first, second = (head_logo, chip) if (req.rtl != on_left) else (chip, head_logo)
    head = f'<div class="head">{first}{second}</div>'

    text = [f'<h1>{v["headline"]}</h1>']
    if key == "quote_square":
        text.insert(0, '<div class="quote-mark">”</div>')
    if v["description"]:
        text.append(f'<p class="desc">{v["description"]}</p>')
    if key == "offer_square" and v["price"]:
        text.append(f'<div class="price">{v["price"]}</div>')
    if v["label"] and key in ("quote_square", "offer_square", "announcement_story"):
        text.append(f'<div class="label">{v["label"]}</div>')

    extra = ""
    if key == "problem_solution_square" and (v["before"] or v["after"]):
        cols = "cards" if layout in ("tall", "stack") else "cards col"
        extra = (f'<div class="{cols}"><div class="card before"><span class="ic">✕</span><div><small>قبل</small>{v["before"]}</div></div>'
                 f'<div class="card after"><span class="ic">✓</span><div><small>بعد</small>{v["after"]}</div></div></div>')
    elif key == "steps_square":
        steps = [s for s in (v["step_1"], v["step_2"], v["step_3"]) if s]
        extra = '<div class="steps">' + "".join(
            f'<div class="step"><b>{i + 1}</b><span>{s}</span></div>' for i, s in enumerate(steps)) + "</div>"

    media_block = f'<div class="media">{media}</div>' if media else ""
    if layout in ("wide", "square"):
        inner = "".join(text) + extra
        body = f'<div class="body"><div class="text">{inner}</div>{media_block}</div>'
    else:
        body = f'<div class="body"><div class="text">{"".join(text)}</div>{media_block}{extra}</div>'

    url = escape(getattr(req, "website", "") or "") or v["footer"]
    cta = (f'<div class="cta"><span>{v["cta"]}</span><span class="arr">{"←" if req.rtl else "→"}</span></div>'
           if v["cta"] else "<div></div>")
    foot = f'<div class="foot">{cta}<div class="url">{url}</div></div>' if (v["cta"] or url) else ""

    focus = req.image_focus or (0.5, 0.0)
    style_vars = ";".join(f"--{k}:{val}" for k, val in t.items() if k != "dark")
    root = (f"--W:{w}px;--H:{h}px;--u:{u:.5f}px;--k:1;--pad:{pad};--h1:{h1};--p:{p};--card:{card};--ctaf:{ctaf};"
            f"--primary:{primary};--secondary:{secondary};--dev-ar:{dev_ar};"
            f"--focus:{focus[0] * 100:.1f}% {focus[1] * 100:.1f}%;{style_vars}")
    cover = getattr(req, "platform", "") == "reel_cover"
    if cover:  # the profile grid shows only the middle 3:4 of a reel cover
        root += f";--safe-top:{round(h * COVER_SAFE)}px;--safe-bottom:{round(h * COVER_SAFE)}px"
    elif h >= w * 1.7:  # 9:16 story / reel: the platform's own bars cover the top and bottom
        root += f";--safe-top:{round(h * SAFE_TOP)}px;--safe-bottom:{round(h * SAFE_BOTTOM)}px"
    from app.designs.html_renderer import font_face_css

    return (f'<!doctype html><html dir="{"rtl" if req.rtl else "ltr"}" lang="ar" style="{root}"><head><meta charset="utf-8">'
            f"<style>{font_face_css()}{CSS}</style></head>"
            f'<body class="t-{key} layout-{layout}{" look-" + look if look else ""}"><div class="bg"><div class="g1"></div><div class="g2"></div><div class="dots"></div>'
            f'<div class="deco d1"></div><div class="deco d2"></div></div>'
            f'<div class="page">{head}{body}{foot}</div>{FIT_JS}{_qa_js(w, h, cover)}</body></html>')


def _qa_js(w: int, h: int, cover: bool = False) -> str:
    story = h >= w * 1.7
    top, bottom = (COVER_SAFE, COVER_SAFE) if cover else (SAFE_TOP, SAFE_BOTTOM)
    return (QA_JS.replace("SAFE_T", str(top)).replace("SAFE_B", str(bottom))
            .replace("SAFE_ON", "true" if story else "false"))
