"""Connect YouTube / TikTok for comment reading («تجربة» claim links).

The owner only ever does the consent click in his own account; app creation
and credentials are one-time setup shown in the status payload / UI.
"""
import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Project
from app.social import connect

router = APIRouter()

SETUP = {
    "youtube": [
        "في Google Cloud Console: فعّل YouTube Data API v3 في مشروعك",
        "أنشئ OAuth client من نوع Web application وأضف رابط الرجوع المعروض هنا كما هو",
        "شاشة الموافقة: أضف صلاحية youtube.force-ssl، وانشر التطبيق (In production) وإلا انتهى التجديد بعد 7 أيام",
        "حط YOUTUBE_CLIENT_ID و YOUTUBE_CLIENT_SECRET في .env على السيرفر وأعد التشغيل",
        "اضغط «ربط يوتيوب» ووافق بحساب قناة معين نفسه",
    ],
    "tiktok": [
        "في TikTok API for Business أنشئ تطبيقًا واطلب صلاحيات TikTok Accounts: ‏Get Business Comment و Manage Account Comment (comment.list و comment.list.manage) وانتظر اعتماد تيك توك",
        "حط رابط الرجوع المعروض هنا في TikTok account holder redirect URL (لازم ينتهي بـ /)",
        "انسخ TikTok account holder authorization URL من صفحة التطبيق",
        "حط TIKTOK_CLIENT_ID و TIKTOK_CLIENT_SECRET و TIKTOK_AUTHORIZE_URL في .env على السيرفر وأعد التشغيل",
        "اضغط «ربط تيك توك» ووافق بحساب معين نفسه",
    ],
}


def _ui(project_id, suffix: str) -> RedirectResponse:
    return RedirectResponse(f"/ui/#/p/{project_id}/publish?{suffix}")


def _status(platform: str) -> dict:
    return {"platform": platform, "configured": connect.configured(platform),
            "missing": connect.missing_config(platform),
            "redirect_uri": connect.redirect_uri(platform),
            "scopes": [connect.YOUTUBE_SCOPE] if platform == "youtube" else list(connect.TIKTOK_SCOPES),
            "setup": SETUP[platform],
            "purpose": "قراءة التعليقات والرد برابط استلام «تجربة» فقط — النشر يفضل يدويًا"}


@router.get("/youtube/status")
def youtube_status():
    return _status("youtube")


@router.get("/tiktok/status")
def tiktok_status():
    return _status("tiktok")


def _connect(platform: str, project_id: uuid.UUID, session: Session) -> RedirectResponse:
    if not connect.configured(platform):
        raise HTTPException(400, "إعدادات الربط ناقصة في .env: " + ", ".join(connect.missing_config(platform)))
    if session.get(Project, project_id) is None:
        raise HTTPException(404, "project not found")
    url = connect.youtube_login_url(project_id) if platform == "youtube" else connect.tiktok_login_url(project_id)
    return RedirectResponse(url)


@router.get("/youtube/connect")
def youtube_connect(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _connect("youtube", project_id, session)


@router.get("/tiktok/connect")
def tiktok_connect(project_id: uuid.UUID, session: Session = Depends(get_session, scope="function")):
    return _connect("tiktok", project_id, session)


@router.get("/youtube/callback")
def youtube_callback(state: str, code: str | None = None, error: str | None = None,
                     session: Session = Depends(get_session, scope="function")):
    try:
        project_id = connect.read_state("youtube", state)
    except connect.ConnectError as exc:
        raise HTTPException(400, str(exc))
    if error or not code:
        return _ui(project_id, "yt_error=" + quote(
            "الموافقة ما كملتش. لو ظهرت شاشة «Google hasn't verified this app» اضغط Advanced ثم Continue، "
            "واختر حساب قناة معين ووافق على صلاحية يوتيوب"))
    client = connect.ConnectClient()
    try:
        tokens = client.youtube_exchange(code)
        if not tokens.get("refresh_token"):
            raise connect.ConnectError(
                "Google ما بعتتش refresh token، فالربط هيموت بعد ساعة. أعد الربط ووافق من جديد "
                "(وتأكد أن التطبيق In production مش Testing)")
        channel = client.youtube_channel(tokens["access_token"])
    except Exception as exc:  # noqa: BLE001 - shown to the owner, never contains tokens
        return _ui(project_id, "yt_error=" + quote(str(exc)[:300]))
    connect.save_connection(session, project_id, "youtube", channel["id"], channel["name"], tokens)
    session.commit()
    return _ui(project_id, "connected=1")


@router.get("/tiktok/callback/")
def tiktok_callback(state: str, auth_code: str | None = None, code: str | None = None,
                    error: str | None = None, session: Session = Depends(get_session, scope="function")):
    try:
        project_id = connect.read_state("tiktok", state)
    except connect.ConnectError as exc:
        raise HTTPException(400, str(exc))
    auth_code = auth_code or code
    if error or not auth_code:
        return _ui(project_id, "tt_error=" + quote("الموافقة ما كملتش. أعد الربط ووافق بحساب معين على صلاحيات التعليقات"))
    client = connect.ConnectClient()
    try:
        tokens = client.tiktok_exchange(auth_code)
        granted = {s.strip() for s in (tokens.get("scope") or "").replace(";", ",").split(",") if s.strip()}
        missing = [s for s in connect.TIKTOK_SCOPES if s not in granted]
        if missing:
            raise connect.ConnectError(
                "تيك توك ما منحش صلاحيات التعليقات (" + ", ".join(missing) + "). "
                "لازم اعتماد التطبيق لصلاحيات Get Business Comment و Manage Account Comment أولًا، ثم إعادة الموافقة")
        if not tokens.get("open_id"):
            raise connect.ConnectError("تيك توك ما رجّعش معرّف الحساب (open_id). أعد الربط")
    except Exception as exc:  # noqa: BLE001
        return _ui(project_id, "tt_error=" + quote(str(exc)[:300]))
    connect.save_connection(session, project_id, "tiktok", str(tokens["open_id"]), "حساب تيك توك", tokens)
    session.commit()
    return _ui(project_id, "connected=1")
