"""Meta (Facebook Pages + Instagram) via the Graph API.

Written for an app in *Development mode*: it works for Pages/accounts of people who hold a role in the app,
without App Review. Endpoints follow Meta's Graph API docs from memory (developers.facebook.com was not reachable
from the build sandbox), so verify against a real app: `GET /api/v1/meta/status`, then connect and publish one post.
"""
import base64
import hashlib
import hmac
import json
import time
import uuid
from urllib.parse import urlencode

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.designs.canva.crypto import decrypt, derive_key, encrypt
from app.models import SocialConnection
from app.social.images import instagram_jpeg
from app.social.provider import PermanentPublishError, PublishPayload, PublishResult

SCOPES = ["pages_show_list", "pages_read_engagement", "pages_manage_posts",
          "instagram_basic", "instagram_content_publish",
          "read_insights", "instagram_manage_insights"]
# Reach / views of each post: without them no post gets a score and nothing can be learned from the results.
# Always asked for, even when META_SCOPES was trimmed in .env before they were added.
INSIGHT_SCOPES = ["read_insights", "instagram_manage_insights"]
# Comments: read them and answer publicly (and send one private message to a commenter who wrote a keyword)
COMMENT_SCOPES = ["pages_read_user_content", "pages_manage_engagement", "pages_messaging",
                  "instagram_manage_comments", "instagram_manage_messages"]
STATE_TTL_S = 900


class MetaError(RuntimeError):
    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def _graph(path: str = "") -> str:
    return f"https://graph.facebook.com/{settings.meta_graph_version}{path}"


# ---------- signed OAuth state (survives restarts, no server memory) ----------
def _sig(data: str) -> str:
    key = derive_key(settings.encryption_key)
    return hmac.new(key, data.encode(), hashlib.sha256).hexdigest()[:32]


def make_state(project_id: uuid.UUID) -> str:
    body = f"{project_id}.{int(time.time())}"
    return base64.urlsafe_b64encode(f"{body}.{_sig(body)}".encode()).decode()


def read_state(state: str) -> uuid.UUID:
    try:
        raw = base64.urlsafe_b64decode(state.encode()).decode()
        body, sig = raw.rsplit(".", 1)
        pid, ts = body.split(".")
        ok = hmac.compare_digest(sig, _sig(body)) and time.time() - int(ts) <= STATE_TTL_S
        if ok:
            return uuid.UUID(pid)
    except Exception:  # noqa: BLE001
        pass
    raise MetaError("invalid or expired login state, start the connection again")


def login_url(project_id: uuid.UUID, comments: bool = False) -> str:
    """`comments`: also ask for the comment permissions. Kept separate, so an app that has not added them yet
    in Meta can still reconnect for publishing."""
    q = {"client_id": settings.meta_app_id, "redirect_uri": settings.meta_redirect_uri,
         "state": make_state(project_id), "response_type": "code"}
    scopes = [x.strip() for x in settings.meta_scopes.split(",") if x.strip()] or list(SCOPES)
    instagram = any(x.startswith("instagram_") for x in scopes)
    scopes += [x for x in INSIGHT_SCOPES if x not in scopes and (instagram or not x.startswith("instagram_"))]
    if comments:
        scopes += [x for x in COMMENT_SCOPES if x not in scopes]
    if settings.meta_config_id:
        q["config_id"] = settings.meta_config_id  # the configuration in Meta lists the permissions
        # The Business Login configuration screen may not list read_insights (seen Dec 2026), while `scope` still
        # works for user tokens: send the full list too, so nothing the configuration grants is lost either way.
        if settings.meta_config_with_scope:
            q["scope"] = ",".join(scopes)
    else:
        q["scope"] = ",".join(scopes)
    return f"https://www.facebook.com/{settings.meta_graph_version}/dialog/oauth?{urlencode(q)}"


# ---------- Graph client ----------
class MetaClient:
    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=60)

    def _call(self, method: str, url: str, **kw) -> dict:
        r = self.http.request(method, url, **kw)
        try:
            data = r.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if r.status_code >= 400 or "error" in data:
            err = data.get("error") if isinstance(data.get("error"), dict) else {}
            debug = data.get("debug_info") if isinstance(data.get("debug_info"), dict) else {}  # rupload errors
            raise MetaError(err.get("message") or debug.get("message") or f"HTTP {r.status_code}", err.get("code"))
        return data

    def exchange_code(self, code: str) -> str:
        d = self._call("GET", _graph("/oauth/access_token"), params={
            "client_id": settings.meta_app_id, "client_secret": settings.meta_app_secret,
            "redirect_uri": settings.meta_redirect_uri, "code": code})
        d = self._call("GET", _graph("/oauth/access_token"), params={  # short-lived -> long-lived user token
            "grant_type": "fb_exchange_token", "client_id": settings.meta_app_id,
            "client_secret": settings.meta_app_secret, "fb_exchange_token": d["access_token"]})
        return d["access_token"]

    def pages(self, user_token: str) -> list[dict]:
        """Pages the user manages; page tokens obtained from a long-lived user token do not expire."""
        d = self._call("GET", _graph("/me/accounts"), params={
            "fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": user_token})
        return d.get("data", [])

    def granted_page_ids(self, user_token: str) -> list[str]:
        """Pages the user selected for this app (granular scopes). Works when /me/accounts comes back empty."""
        try:
            d = self._call("GET", _graph("/debug_token"), params={
                "input_token": user_token, "access_token": f"{settings.meta_app_id}|{settings.meta_app_secret}"})
        except (MetaError, httpx.HTTPError):
            return []
        ids: list[str] = []
        for g in d.get("data", {}).get("granular_scopes", []):
            if g.get("scope") in ("pages_show_list", "pages_manage_posts", "pages_read_engagement"):
                ids += [str(i) for i in g.get("target_ids", [])]
        return list(dict.fromkeys(ids))

    def page_by_id(self, page_id: str, user_token: str) -> dict | None:
        try:
            return self._call("GET", _graph(f"/{page_id}"), params={
                "fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": user_token})
        except (MetaError, httpx.HTTPError):
            return None

    def whoami(self, user_token: str) -> dict:
        """Account name + granted permissions: explains an empty page list. Never returns tokens."""
        out = {"name": "", "granted": [], "declined": []}
        try:
            out["name"] = self._call("GET", _graph("/me"), params={"fields": "name", "access_token": user_token}).get("name", "")
            perms = self._call("GET", _graph("/me/permissions"), params={"access_token": user_token}).get("data", [])
            out["granted"] = [x["permission"] for x in perms if x.get("status") == "granted"]
            out["declined"] = [x["permission"] for x in perms if x.get("status") != "granted"]
        except (MetaError, httpx.HTTPError):
            pass
        return out

    def check_token(self, token: str) -> None:
        """Raises MetaError (with its code) when the token no longer works."""
        self._call("GET", _graph("/me"), params={"fields": "id", "access_token": token})

    def post_photo(self, page_id: str, token: str, image: bytes, caption: str) -> dict:
        return self._call("POST", _graph(f"/{page_id}/photos"), data={"caption": caption, "access_token": token},
                          files={"source": ("post.png", image, "image/png")})

    def host_image(self, page_id: str, token: str, jpeg: bytes) -> tuple[str, str]:
        """Upload as an *unpublished* Page photo (not shown on the Page) and return (photo_id, public CDN URL).
        Lets Instagram fetch the image without exposing this server to the internet."""
        photo_id = self._call("POST", _graph(f"/{page_id}/photos"),
                              data={"published": "false", "access_token": token},
                              files={"source": ("post.jpg", jpeg, "image/jpeg")})["id"]
        images = self._call("GET", _graph(f"/{photo_id}"),
                            params={"fields": "images", "access_token": token}).get("images") or []
        if not images:
            raise MetaError("facebook did not return a URL for the uploaded image")
        return photo_id, max(images, key=lambda i: i.get("width", 0))["source"]

    def delete_object(self, object_id: str, token: str) -> None:
        try:
            self._call("DELETE", _graph(f"/{object_id}"), params={"access_token": token})
        except (MetaError, httpx.HTTPError):
            pass

    def post_text(self, page_id: str, token: str, message: str) -> dict:
        return self._call("POST", _graph(f"/{page_id}/feed"), data={"message": message, "access_token": token})

    def ig_create(self, ig_id: str, token: str, image_url: str, caption: str) -> str:
        return self._call("POST", _graph(f"/{ig_id}/media"),
                          data={"image_url": image_url, "caption": caption, "access_token": token})["id"]

    def post_video(self, page_id: str, token: str, video: bytes, description: str) -> dict:
        url = f"https://graph-video.facebook.com/{settings.meta_graph_version}/{page_id}/videos"
        return self._call("POST", url, data={"description": description, "access_token": token},
                          files={"source": ("video.mp4", video, "video/mp4")}, timeout=600)

    def ig_create_reel(self, ig_id: str, token: str, caption: str, video_url: str | None = None,
                       cover_url: str | None = None) -> dict:
        """Reels container. Without video_url it is a resumable upload: send the bytes with ig_upload."""
        data = {"media_type": "REELS", "caption": caption, "share_to_feed": "true", "access_token": token}
        if cover_url:
            data["cover_url"] = cover_url
        if video_url:
            data["video_url"] = video_url
        else:
            data["upload_type"] = "resumable"
        return self._call("POST", _graph(f"/{ig_id}/media"), data=data)

    def ig_upload(self, container_id: str, token: str, video: bytes, uri: str | None = None) -> None:
        url = uri or f"https://rupload.facebook.com/ig-api-upload/{settings.meta_graph_version}/{container_id}"
        self._call("POST", url, content=video, timeout=600, headers={
            "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(video))})

    def ig_status(self, container_id: str, token: str) -> str:
        return self._call("GET", _graph(f"/{container_id}"),
                          params={"fields": "status_code", "access_token": token}).get("status_code", "")

    def ig_publish(self, ig_id: str, token: str, container_id: str) -> str:
        return self._call("POST", _graph(f"/{ig_id}/media_publish"),
                          data={"creation_id": container_id, "access_token": token})["id"]

    def ig_permalink(self, media_id: str, token: str) -> str | None:
        try:
            return self._call("GET", _graph(f"/{media_id}"),
                              params={"fields": "permalink", "access_token": token}).get("permalink")
        except MetaError:
            return None


    # ---------- comments ----------
    def comments(self, platform: str, object_id: str, token: str, limit: int = 50) -> list[dict]:
        """Latest top-level comments on one post, as {id, text, author_id, author_name, at (ISO)}."""
        if platform == "instagram":
            d = self._call("GET", _graph(f"/{object_id}/comments"), params={
                "fields": "id,text,timestamp,username,from", "limit": limit, "access_token": token})
            return [{"id": c["id"], "text": c.get("text", ""), "at": c.get("timestamp"),
                     "author_id": str((c.get("from") or {}).get("id") or ""),
                     "author_name": c.get("username") or (c.get("from") or {}).get("username") or ""}
                    for c in d.get("data", []) if c.get("id")]
        d = self._call("GET", _graph(f"/{object_id}/comments"), params={
            "fields": "id,message,created_time,from", "filter": "toplevel", "order": "reverse_chronological",
            "limit": limit, "access_token": token})
        return [{"id": c["id"], "text": c.get("message", ""), "at": c.get("created_time"),
                 "author_id": str((c.get("from") or {}).get("id") or ""),
                 "author_name": (c.get("from") or {}).get("name") or ""}
                for c in d.get("data", []) if c.get("id")]

    def reply_comment(self, platform: str, comment_id: str, token: str, text: str) -> str:
        """A public answer under the comment; returns the reply's id."""
        path = f"/{comment_id}/replies" if platform == "instagram" else f"/{comment_id}/comments"
        return self._call("POST", _graph(path), data={"message": text, "access_token": token}).get("id", "")

    def comment_on_post(self, platform: str, object_id: str, token: str, text: str) -> str:
        """The page's own top-level comment on one of its posts; returns the comment's id."""
        return self._call("POST", _graph(f"/{object_id}/comments"),
                          data={"message": text, "access_token": token}).get("id", "")

    def private_reply(self, page_id: str, token: str, comment_id: str, text: str) -> str:
        """Meta's "private reply": one private message to the person who wrote the comment (Facebook and
        Instagram both go through the Page), allowed once per comment and within 7 days of it."""
        d = self._call("POST", _graph(f"/{page_id}/messages"), params={"access_token": token},
                       json={"recipient": {"comment_id": comment_id}, "message": {"text": text}})
        return d.get("message_id", "") or d.get("recipient_id", "")

    def conversations(self, page_id: str, token: str, platform: str = "facebook",
                      limit: int = 25) -> list[dict]:
        """Recent Page inbox threads as {participants:[{id,name}], messages:[{id,text,from_id,at}]}.
        Used to read a WhatsApp number someone replied with after a «تجربة» private reply.
        Instagram threads come through the same Page with platform=instagram."""
        params = {"fields": "participants,messages.limit(10){id,message,from,created_time}",
                  "limit": limit, "access_token": token}
        if platform == "instagram":
            params["platform"] = "instagram"
        d = self._call("GET", _graph(f"/{page_id}/conversations"), params=params)
        out = []
        for conv in d.get("data", []):
            parts = [{"id": str(x.get("id") or ""), "name": x.get("name") or x.get("username") or ""}
                     for x in ((conv.get("participants") or {}).get("data") or [])]
            msgs = [{"id": m.get("id") or "", "text": m.get("message") or "",
                     "from_id": str((m.get("from") or {}).get("id") or ""),
                     "at": m.get("created_time")}
                    for m in ((conv.get("messages") or {}).get("data") or [])]
            out.append({"id": conv.get("id") or "", "participants": parts, "messages": msgs})
        return out

    def send_message(self, page_id: str, token: str, recipient_id: str, text: str) -> str:
        """A normal Messenger/Instagram message to someone who wrote to the Page
        (inside Meta's 24-hour window after their message)."""
        d = self._call("POST", _graph(f"/{page_id}/messages"), params={"access_token": token},
                       json={"recipient": {"id": recipient_id}, "message": {"text": text},
                             "messaging_type": "RESPONSE"})
        return d.get("message_id", "") or d.get("recipient_id", "")

    # ---------- results (the learning loop) ----------
    def _insights(self, path: str, token: str, mapping: dict[str, str], extra: dict | None = None) -> dict:
        """{our_name: value} for the metrics Meta returns. Metric names change between API versions and media
        types, and one unknown name fails the whole request: then each metric is asked for alone."""
        def parse(data: dict) -> dict:
            out = {}
            for row in data.get("data", []):
                name = row.get("name")
                val = (row.get("values") or [{}])[0].get("value") if row.get("values") else (row.get("total_value") or {}).get("value")
                if name in mapping and isinstance(val, (int, float)):
                    out[mapping[name]] = val
            return out

        params = {"access_token": token, **(extra or {})}
        try:
            return parse(self._call("GET", _graph(path), params={**params, "metric": ",".join(mapping)}))
        except MetaError as exc:
            if exc.code in AUTH_CODES or len(mapping) == 1:
                raise
        out = {}
        for name in mapping:
            try:
                out |= parse(self._call("GET", _graph(path), params={**params, "metric": name}))
            except MetaError as exc:
                if exc.code in AUTH_CODES:
                    raise
        return out

    def ig_media_stats(self, media_id: str, token: str) -> dict:
        d = self._call("GET", _graph(f"/{media_id}"), params={"fields": "like_count,comments_count,media_product_type",
                                                              "access_token": token})
        out = {"likes": d.get("like_count"), "comments": d.get("comments_count")}
        mapping = {"reach": "reach", "saved": "saves", "shares": "shares", "views": "views"}
        if d.get("media_product_type") == "REELS":
            mapping["ig_reels_avg_watch_time"] = "avg_watch_ms"
        return out | self._insights(f"/{media_id}/insights", token, mapping)

    def followers(self, platform: str, account_id: str, token: str) -> int | None:
        """Followers of the Page / Instagram account: tells a reach problem (small audience) from a content one."""
        fields = "followers_count" if platform == "instagram" else "followers_count,fan_count"
        d = self._call("GET", _graph(f"/{account_id}"), params={"fields": fields, "access_token": token})
        value = d.get("followers_count", d.get("fan_count"))
        return int(value) if isinstance(value, (int, float)) else None

    # Meta retired post_impressions_unique / total_video_impressions_unique (Nov 2025 - June 2026): reach of a Page
    # post is now post_total_media_view_unique and its views post_media_view. One retired name in a request fails
    # the whole request, so only current names are asked for.
    POST_METRICS = {"post_total_media_view_unique": "reach", "post_media_view": "views", "post_clicks": "clicks"}

    def fb_post_stats(self, post_id: str, token: str) -> dict:
        d = self._call("GET", _graph(f"/{post_id}"), params={
            "fields": "shares,comments.summary(true).limit(0),reactions.summary(true).limit(0)", "access_token": token})
        out = {"likes": ((d.get("reactions") or {}).get("summary") or {}).get("total_count"),
               "comments": ((d.get("comments") or {}).get("summary") or {}).get("total_count"),
               "shares": (d.get("shares") or {}).get("count", 0)}
        try:
            out |= self._insights(f"/{post_id}/insights", token, self.POST_METRICS)
        except MetaError as exc:  # needs read_insights; likes/comments/shares are still worth keeping
            out["error"] = f"({exc.code}) {exc}" if exc.code else str(exc)
        return out

    # Videos posted to a Page are Reels now: their insights use reel names. Asked for without `metric`, Meta returns
    # every metric that exists for that video, so no retired or wrong name can fail the request.
    VIDEO_METRICS = {"fb_reels_total_plays": "views", "blue_reels_play_count": "views", "total_video_views": "views",
                     "post_video_avg_time_watched": "avg_watch_ms", "total_video_avg_time_watched": "avg_watch_ms",
                     "total_video_complete_views": "complete_views"}

    def fb_video_stats(self, video_id: str, token: str, page_id: str | None = None) -> dict:
        d = self._call("GET", _graph(f"/{video_id}"), params={
            "fields": "post_id,post_views,likes.summary(true).limit(0),comments.summary(true).limit(0)",
            "access_token": token})
        out = {"likes": ((d.get("likes") or {}).get("summary") or {}).get("total_count"),
               "comments": ((d.get("comments") or {}).get("summary") or {}).get("total_count")}
        try:
            rows = self._call("GET", _graph(f"/{video_id}/video_insights"), params={"access_token": token})
            # the first name in VIDEO_METRICS wins, whatever order Meta lists them in
            for name, ours in self.VIDEO_METRICS.items():
                for row in rows.get("data", []):
                    val = (row.get("values") or [{}])[0].get("value")
                    if row.get("name") == name and isinstance(val, (int, float)) and ours not in out:
                        out[ours] = val
        except MetaError as exc:
            out["error"] = f"({exc.code}) {exc}" if exc.code else str(exc)
        if out.get("views") is None and isinstance(d.get("post_views"), (int, float)):
            out["views"] = d["post_views"]
        # reach of a video comes from the Page post that carries it ("<page>_<post>")
        post_id = str(d.get("post_id") or "") or (video_id if page_id else "")
        if post_id and page_id and "_" not in post_id:
            post_id = f"{page_id}_{post_id}"
        if post_id:
            try:
                post = self._insights(f"/{post_id}/insights", token, self.POST_METRICS)
            except MetaError as exc:
                out.setdefault("error", f"({exc.code}) {exc}" if exc.code else str(exc))
            else:
                if "reach" in post:
                    out["reach"] = post["reach"]
                if out.get("views") is None and "views" in post:
                    out["views"] = post["views"]
                if post:
                    out.pop("error", None)
        return out

    def token_scopes(self, token: str) -> list[str]:
        """Permissions a (Page) token carries, from Meta's debug_token. Never returns the token."""
        d = self._call("GET", _graph("/debug_token"), params={
            "input_token": token, "access_token": f"{settings.meta_app_id}|{settings.meta_app_secret}"})
        return list((d.get("data") or {}).get("scopes") or [])


# ---------- provider ----------
AUTH_CODES = {190, 102, 10, 200}  # expired/invalid token or missing permission


class MetaProvider:
    supports_video = True

    def __init__(self, conn: SocialConnection, session: Session, client: MetaClient | None = None,
                 ig_wait_s: float = 30.0, video_wait_s: float = 300.0):
        self.conn, self.session, self.client = conn, session, client or MetaClient()
        self.ig_wait_s, self.video_wait_s = ig_wait_s, video_wait_s
        self.name = conn.platform

    def publish(self, payload: PublishPayload) -> PublishResult:
        token = decrypt(self.conn.token_enc)
        try:
            if self.conn.platform == "facebook":
                return self._facebook(token, payload)
            return self._instagram(token, payload)
        except MetaError as exc:
            if exc.code in AUTH_CODES:
                self.conn.status = "expired"
                self.conn.last_error = f"({exc.code}) {exc}"[:500]
                raise PermanentPublishError(f"يحتاج ربط {self.conn.platform} إلى إعادة ({exc.code}): {exc}") from exc
            raise

    def _facebook(self, token: str, p: PublishPayload) -> PublishResult:
        if p.video:
            vid = self.client.post_video(self.conn.account_id, token, p.video, p.caption).get("id")
            return PublishResult("published", vid,
                                 f"https://www.facebook.com/{self.conn.account_id}/videos/{vid}" if vid else None)
        res = (self.client.post_photo(self.conn.account_id, token, p.image, p.caption) if p.image
               else self.client.post_text(self.conn.account_id, token, p.caption))
        post_id = res.get("post_id") or res.get("id")
        return PublishResult("published", post_id, f"https://www.facebook.com/{post_id}" if post_id else None)

    def _instagram(self, token: str, p: PublishPayload) -> PublishResult:
        if p.video:
            return self._instagram_reel(token, p)
        if not p.image or p.item_id is None:
            raise PermanentPublishError("إنستغرام يحتاج صورة؛ ولّد التصميم أولًا")
        hosted = None
        if settings.public_base_url:
            from app.security.links import signed_url

            url = signed_url(settings.public_base_url, p.item_id, "design",
                             {"format": "jpeg", "platform": "instagram_feed"})
        else:
            page_id = self._linked_page_id()
            if not page_id:
                raise PermanentPublishError("إنستغرام يحتاج رابطًا عامًا للصورة: اربط صفحة فيسبوك (أعد الربط بحساب Meta) أو اضبط PUBLIC_BASE_URL")
            hosted, url = self.client.host_image(page_id, token, instagram_jpeg(p.image))
        try:
            return self._ig_publish(token, url, p.caption)
        finally:
            if hosted:
                self.client.delete_object(hosted, token)

    def _instagram_reel(self, token: str, p: PublishPayload) -> PublishResult:
        if settings.public_base_url and p.item_id:
            from app.security.links import signed_url

            base = settings.public_base_url
            cover = signed_url(base, p.item_id, "design", {"format": "jpeg", "platform": "reel_cover"})                 if p.has_cover else None
            container = self.client.ig_create_reel(self.conn.account_id, token, p.caption,
                                                   signed_url(base, p.item_id, "video"), cover)["id"]
        else:
            created = self.client.ig_create_reel(self.conn.account_id, token, p.caption)
            container = created["id"]
            try:
                self.client.ig_upload(container, token, p.video, created.get("uri"))
            except MetaError as exc:
                if exc.code in AUTH_CODES:
                    raise
                raise PermanentPublishError(
                    f"رفض إنستغرام رفع الفيديو مباشرة ({exc}). الحل: اضبط PUBLIC_BASE_URL (رابط عام للخادم) ثم أعد المحاولة") from exc
        return self._finish(token, container, self.video_wait_s, 3.0, "الفيديو")

    def _linked_page_id(self) -> str | None:
        fb = self.session.scalar(select(SocialConnection).where(
            SocialConnection.project_id == self.conn.project_id, SocialConnection.platform == "facebook"))
        return fb.account_id if fb else None

    def _ig_publish(self, token: str, url: str, caption: str) -> PublishResult:
        container = self.client.ig_create(self.conn.account_id, token, url, caption)
        return self._finish(token, container, self.ig_wait_s, 1.5, "الصورة")

    def _finish(self, token: str, container: str, wait_s: float, every_s: float, what: str) -> PublishResult:
        """Wait until Instagram has processed the container, then publish it."""
        deadline = time.monotonic() + wait_s
        while True:
            status = self.client.ig_status(container, token)
            if status == "FINISHED":
                break
            if status in ("ERROR", "EXPIRED"):
                raise PermanentPublishError(f"إنستغرام رفض {what} ({status})")
            if time.monotonic() > deadline:
                raise MetaError("instagram media processing timed out")
            time.sleep(every_s)
        media_id = self.client.ig_publish(self.conn.account_id, token, container)
        return PublishResult("published", media_id, self.client.ig_permalink(media_id, token))


def provider_for(session: Session, project_id: uuid.UUID, platform: str) -> MetaProvider | None:
    conn = session.scalar(select(SocialConnection).where(
        SocialConnection.project_id == project_id, SocialConnection.platform == platform,
        SocialConnection.status == "active"))
    return MetaProvider(conn, session) if conn else None


# ---------- connect flow helpers ----------
def pending_payload(pages: list[dict]) -> str:
    """Encrypt page tokens for temporary storage until the user chooses a page."""
    return encrypt(json.dumps(pages, ensure_ascii=False))


def save_selection(session: Session, project_id: uuid.UUID, page: dict) -> list[SocialConnection]:
    """Create/replace the project's Facebook connection (and Instagram if the page has one linked)."""
    out = []
    targets = [("facebook", page["id"], page.get("name", ""), page["access_token"])]
    ig = page.get("instagram_business_account")
    if ig:
        targets.append(("instagram", ig["id"], ig.get("username", ""), page["access_token"]))  # IG uses the page token
    for platform, account_id, name, token in targets:
        conn = session.scalar(select(SocialConnection).where(
            SocialConnection.project_id == project_id, SocialConnection.platform == platform))
        if conn is None:
            conn = SocialConnection(project_id=project_id, platform=platform, account_id=account_id,
                                    account_name=name, token_enc=encrypt(token))
            session.add(conn)
        else:
            conn.account_id, conn.account_name, conn.token_enc, conn.status = account_id, name, encrypt(token), "active"
            conn.last_error = None
        out.append(conn)
    return out
