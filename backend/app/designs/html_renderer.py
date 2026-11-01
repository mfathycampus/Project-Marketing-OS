"""HTML/CSS -> PNG renderer (Chromium via Playwright). No external service needed."""
import glob
import base64
import mimetypes
import os
from html import escape
from pathlib import Path
from string import Template

from app.designs.provider import DesignRequest, DesignResult
from app.designs.registry import REGISTRY

TEMPLATES = Path(__file__).parent / "templates"


def render_html(req: DesignRequest) -> str:
    spec = REGISTRY[req.template_key]
    raw = (TEMPLATES / f"{req.template_key}.html").read_text(encoding="utf-8")
    ctx = {f.name.upper(): escape(req.values.get(f.name, "")) for f in spec.fields}
    image_src, image_style = "", "none"
    image_position = "50% 50%"
    if req.image_focus:
        image_position = f"{req.image_focus[0] * 100:.1f}% {req.image_focus[1] * 100:.1f}%"
    logo_src, logo_style = "", "display:none;"
    if req.logo and os.path.isfile(req.logo):
        mime = mimetypes.guess_type(req.logo)[0] or "image/png"
        logo_src = f"data:{mime};base64," + base64.b64encode(Path(req.logo).read_bytes()).decode("ascii")
        vertical = "top:28px;" if req.logo_position.startswith("top") else "bottom:28px;"
        horizontal = "left:28px;" if req.logo_position.endswith("left") else "right:28px;"
        logo_style = f"display:block;position:absolute;{vertical}{horizontal}max-width:170px;max-height:90px;object-fit:contain;z-index:4;"
    if req.image_path and os.path.isfile(req.image_path):
        raw_image = Path(req.image_path).read_bytes()
        mime = mimetypes.guess_type(req.image_path)[0] or "image/png"
        image_src = f"data:{mime};base64," + base64.b64encode(raw_image).decode("ascii")
        image_style = "block"
    ctx.update(
        WIDTH=spec.width, HEIGHT=spec.height, PRIMARY=escape(req.primary_color),
        SECONDARY=escape(req.secondary_color), BRAND=escape("" if req.logo else req.brand_name),
        DIR="rtl" if req.rtl else "ltr",
        EYEBROW=escape(req.values.get("eyebrow", "")), LABEL=escape(req.values.get("label", "")),
        FOOTER=escape(req.values.get("footer", "")), BEFORE=escape(req.values.get("before", "")),
        AFTER=escape(req.values.get("after", "")), STEP_1=escape(req.values.get("step_1", "")),
        STEP_2=escape(req.values.get("step_2", "")), STEP_3=escape(req.values.get("step_3", "")),
        IMAGE_SRC=image_src, IMAGE_STYLE=image_style, IMAGE_POSITION=image_position,
        LOGO_SRC=logo_src, LOGO_STYLE=logo_style,
    )
    return Template(raw).safe_substitute(ctx)


class RendererUnavailable(RuntimeError):
    """Playwright or its Chromium is not installed for the Python running the server."""


def _launch(p):
    """Launch Chromium; fall back to any installed build when Playwright's pinned one is missing."""
    try:
        return p.chromium.launch()
    except Exception as first:
        root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "/opt/pw-browsers")
        for pattern in ("chromium-*/chrome-linux*/chrome", "chromium/chrome-linux*/chrome", "chromium/chrome"):
            for exe in sorted(glob.glob(os.path.join(root, pattern)), reverse=True):
                return p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        raise RendererUnavailable(
            "متصفح Chromium غير مثبت لـ playwright. نفّذ: python -m playwright install chromium ثم أعد المحاولة "
            f"({str(first).splitlines()[0][:120]})") from first


class HtmlRenderer:
    name = "html"

    def render(self, req: DesignRequest) -> DesignResult:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RendererUnavailable(
                "حزمة playwright غير مثبتة في بيئة Python التي تشغّل الخادم. نفّذ: "
                "python -m pip install playwright ثم python -m playwright install chromium، وأعد تشغيل الخادم") from exc

        spec = REGISTRY[req.template_key]
        html = render_html(req)
        with sync_playwright() as p:
            browser = _launch(p)
            try:
                page = browser.new_page(viewport={"width": spec.width, "height": spec.height})
                page.set_content(html, wait_until="load")
                png = page.screenshot(type="png")
            finally:
                browser.close()
        return DesignResult(png=png, width=spec.width, height=spec.height)
