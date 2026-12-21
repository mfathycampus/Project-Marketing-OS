"""Comment reading/replying for YouTube, TikTok and LinkedIn (the platforms with no private reply).

UNVERIFIED against the live platforms: written from each platform's public API docs and tested with
mocked HTTP only. Each needs its own connected account before it can run at all:
- YouTube: OAuth token with scope youtube.force-ssl on the channel (Data API v3 commentThreads/comments).
- TikTok: TikTok API for Business token with comment.list + comment.list.manage; account_id = business_id.
- LinkedIn: Community Management API token (r_organization_social + w_organization_social);
  account_id = organization id. Publications must carry the post URN as external_id.
The code itself is never posted publicly on these platforms; comments.py replies with a one-time
claim link instead (see app/claim_codes.py).
"""
import httpx

from app.config import settings

YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
TIKTOK_API = "https://business-api.tiktok.com/open_api/v1.3"
LINKEDIN_API = "https://api.linkedin.com/rest"


class PlatformCommentError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _check(r: httpx.Response) -> dict:
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        msg = (data.get("error", {}) or {}).get("message") if isinstance(data.get("error"), dict) else data.get("message")
        raise PlatformCommentError(f"{msg or r.text}"[:400], r.status_code)
    return data


class PlatformCommentsClient:
    """Same row shape as MetaClient.comments: [{id, text, author_name, author_id, at}]."""

    def __init__(self, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=30)

    # ---------- reading ----------
    def comments(self, platform: str, object_id: str, token: str, account_id: str = "", limit: int = 50) -> list[dict]:
        if platform == "youtube":
            return self._youtube_comments(object_id, token, limit)
        if platform == "tiktok":
            return self._tiktok_comments(object_id, token, account_id, limit)
        if platform == "linkedin":
            return self._linkedin_comments(object_id, token, limit)
        raise PlatformCommentError(f"no comment client for {platform}")

    def _youtube_comments(self, video_id: str, token: str, limit: int) -> list[dict]:
        r = self.http.get(f"{YOUTUBE_API}/commentThreads",
                          headers={"Authorization": f"Bearer {token}"},
                          params={"part": "snippet", "videoId": video_id, "maxResults": min(limit, 100),
                                  "order": "time", "textFormat": "plainText"})
        data = _check(r)
        rows = []
        for item in data.get("items", []):
            top = (item.get("snippet") or {}).get("topLevelComment") or {}
            sn = top.get("snippet") or {}
            rows.append({"id": top.get("id") or item.get("id", ""), "text": sn.get("textDisplay", ""),
                         "author_name": sn.get("authorDisplayName", ""),
                         "author_id": ((sn.get("authorChannelId") or {}).get("value", "")),
                         "at": sn.get("publishedAt")})
        return rows

    def _tiktok_comments(self, video_id: str, token: str, business_id: str, limit: int) -> list[dict]:
        r = self.http.get(f"{TIKTOK_API}/business/comment/list/",
                          headers={"Access-Token": token},
                          params={"business_id": business_id, "video_id": video_id, "max_count": min(limit, 100),
                                  "include_replies": "false"})
        data = _check(r)
        if data.get("code") not in (0, None):
            raise PlatformCommentError(f"TikTok: {data.get('message', data.get('code'))}"[:400])
        rows = []
        for c in (data.get("data") or {}).get("comments", []):
            rows.append({"id": str(c.get("comment_id", "")), "text": c.get("text", ""),
                         "author_name": c.get("username", ""), "author_id": str(c.get("user_id", "")),
                         "at": c.get("create_time")})
        return rows

    def _linkedin_comments(self, post_urn: str, token: str, limit: int) -> list[dict]:
        from urllib.parse import quote
        r = self.http.get(f"{LINKEDIN_API}/socialActions/{quote(post_urn, safe='')}/comments",
                          headers=self._linkedin_headers(token), params={"count": min(limit, 100)})
        data = _check(r)
        rows = []
        for el in data.get("elements", []):
            actor = el.get("actor", "")
            rows.append({"id": el.get("id", ""), "text": (el.get("message") or {}).get("text", ""),
                         "author_name": "", "author_id": actor,
                         "at": el.get("created", {}).get("time") if isinstance(el.get("created"), dict) else None})
        return rows

    # ---------- replying (public; never contains the code itself) ----------
    def reply_comment(self, platform: str, comment_id: str, token: str, text: str, account_id: str = "",
                      object_id: str = "") -> str:
        if platform == "youtube":
            r = self.http.post(f"{YOUTUBE_API}/comments", headers={"Authorization": f"Bearer {token}"},
                               params={"part": "snippet"},
                               json={"snippet": {"parentId": comment_id, "textOriginal": text}})
            return _check(r).get("id", "")
        if platform == "tiktok":
            r = self.http.post(f"{TIKTOK_API}/business/comment/reply/create/",
                               headers={"Access-Token": token, "Content-Type": "application/json"},
                               json={"business_id": account_id, "video_id": object_id,
                                     "comment_id": comment_id, "text": text})
            data = _check(r)
            if data.get("code") not in (0, None):
                raise PlatformCommentError(f"TikTok: {data.get('message', data.get('code'))}"[:400])
            return str((data.get("data") or {}).get("comment_id", ""))
        if platform == "linkedin":
            from urllib.parse import quote
            # comment_id carries the post URN for a top-level reply target stored by comments.py
            r = self.http.post(f"{LINKEDIN_API}/socialActions/{quote(comment_id, safe='')}/comments",
                               headers=self._linkedin_headers(token),
                               json={"actor": f"urn:li:organization:{account_id}",
                                     "message": {"text": text}})
            data = _check(r)
            return data.get("id", "") or r.headers.get("x-restli-id", "")
        raise PlatformCommentError(f"no comment client for {platform}")

    @staticmethod
    def _linkedin_headers(token: str) -> dict:
        return {"Authorization": f"Bearer {token}", "LinkedIn-Version": settings.linkedin_api_version,
                "X-Restli-Protocol-Version": "2.0.0"}
