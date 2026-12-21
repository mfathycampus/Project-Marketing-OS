"""Public one-time claim page: GET shows a button (prefetch-safe), POST reveals the code once."""
import html

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app import claim_codes
from app.db import get_session, utcnow

router = APIRouter()
_HEADERS = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer"}


def _page(body: str, status: int = 200) -> HTMLResponse:
    doc = ("<!doctype html><html lang=\"ar\" dir=\"rtl\"><meta charset=\"utf-8\">"
           "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
           "<title>استلام كود معين</title>"
           "<body style=\"font-family:system-ui,sans-serif;max-width:480px;margin:40px auto;padding:0 16px;text-align:center\">"
           f"{body}</body></html>")
    return HTMLResponse(doc, status_code=status, headers=_HEADERS)


@router.get("/claim/{token}")
def claim_page(token: str, session: Session = Depends(get_session, scope="function")):
    if claim_codes.peek(session, token, utcnow()) is None:
        return _page("<h1>الرابط غير صالح</h1><p>الرابط ده انتهى أو اتستخدم قبل كده. "
                     "اكتب «تجربة» في تعليق جديد وهنبعت لك رابط جديد.</p>", 410)
    return _page("<h1>كود الخطة المجانية بتاعك جاهز 🎟️</h1>"
                 "<p>اضغط الزر وهيظهر الكود مرة واحدة بس، فانسخه واحفظه.</p>"
                 f"<form method=\"post\" action=\"/claim/{html.escape(token, quote=True)}\">"
                 "<button style=\"font-size:18px;padding:12px 28px\">اعرض الكود</button></form>")


@router.post("/claim/{token}")
def claim_redeem(token: str, session: Session = Depends(get_session, scope="function")):
    code = claim_codes.redeem(session, token, utcnow())
    if code is None:
        return _page("<h1>الرابط غير صالح</h1><p>الرابط ده انتهى أو اتستخدم قبل كده.</p>", 410)
    return _page("<h1>ده كودك 🎟️</h1><p>انسخه دلوقتي، مش هيظهر تاني من الرابط ده:</p>"
                 f"<p dir=\"ltr\" style=\"font-size:22px;font-weight:bold;letter-spacing:1px\">{html.escape(code)}</p>"
                 "<p>حمّل معين من <a href=\"https://getmaeen.com/\">getmaeen.com</a> وفعّل الكود: "
                 "الخطة المجانية 30 دقيقة كل شهر.</p>")
