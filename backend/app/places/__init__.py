"""Entertainment places (restaurants, cafes, parks, play areas...) from Google Places API (New) -> a lead list.

Uses the official API (Text Search), not page scraping: scraping Google Maps breaks Google's terms and gets
blocked. One query returns at most 60 places (3 pages of 20), so a search runs every category x area pair
and merges the results by place id.
"""
from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field

import httpx

from app.config import settings

log = logging.getLogger("places")

SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELDS = ",".join("places." + f for f in (
    "id", "displayName", "formattedAddress", "location", "primaryType", "primaryTypeDisplayName",
    "nationalPhoneNumber", "internationalPhoneNumber", "websiteUri", "googleMapsUri", "rating",
    "userRatingCount", "priceLevel", "businessStatus", "regularOpeningHours.weekdayDescriptions",
)) + ",nextPageToken"

# key -> (Arabic label, words searched, Google place type that narrows the search or None)
CATEGORIES: dict[str, tuple[str, str, str | None]] = {
    "restaurants": ("مطاعم", "مطاعم", "restaurant"),
    "cafes": ("كافيهات", "كافيه", "cafe"),
    "parks": ("منتزهات وحدائق", "حديقة منتزه", "park"),
    "kids_play": ("أماكن ألعاب أطفال", "ألعاب أطفال", None),
    "amusement_parks": ("ملاهي ومدن ألعاب", "ملاهي مدينة ألعاب", "amusement_park"),
    "entertainment_centers": ("مراكز ترفيه", "مركز ترفيهي", "amusement_center"),
    "bowling": ("بولينج", "بولينج", "bowling_alley"),
    "cinemas": ("سينمات", "سينما", "movie_theater"),
    "malls": ("مولات", "مول", "shopping_mall"),
    "gaming": ("بلايستيشن وألعاب إلكترونية", "بلايستيشن جيمنج", None),
    "escape_rooms": ("غرف الهروب", "escape room غرفة هروب", None),
    "karting": ("كارتينج", "كارتينج", None),
    "zoos": ("حدائق حيوان وأكواريوم", "حديقة حيوان أكواريوم", None),
}
PRICE = {"PRICE_LEVEL_FREE": "مجاني", "PRICE_LEVEL_INEXPENSIVE": "$", "PRICE_LEVEL_MODERATE": "$$",
         "PRICE_LEVEL_EXPENSIVE": "$$$", "PRICE_LEVEL_VERY_EXPENSIVE": "$$$$"}
STATUS = {"OPERATIONAL": "يعمل", "CLOSED_TEMPORARILY": "مغلق مؤقتًا", "CLOSED_PERMANENTLY": "مغلق نهائيًا"}
MAX_QUERIES = 40  # category x area pairs per search (each costs up to 3 requests)


class PlacesError(Exception):
    pass


@dataclass
class SearchResult:
    places: list[dict] = field(default_factory=list)
    queries: int = 0
    requests: int = 0
    errors: list[str] = field(default_factory=list)


def configured() -> bool:
    return bool(settings.google_places_api_key)


def _row(p: dict, category: str, area: str) -> dict:
    loc = p.get("location") or {}
    return {
        "id": p.get("id", ""),
        "name": (p.get("displayName") or {}).get("text", ""),
        "category": category,
        "type": (p.get("primaryTypeDisplayName") or {}).get("text", "") or p.get("primaryType", ""),
        "area": area,
        "address": p.get("formattedAddress", ""),
        "phone": p.get("nationalPhoneNumber", ""),
        "phone_intl": p.get("internationalPhoneNumber", ""),
        "website": p.get("websiteUri", ""),
        "rating": p.get("rating"),
        "reviews": p.get("userRatingCount") or 0,
        "price": PRICE.get(p.get("priceLevel", ""), ""),
        "status": STATUS.get(p.get("businessStatus", ""), p.get("businessStatus", "")),
        "hours": " | ".join((p.get("regularOpeningHours") or {}).get("weekdayDescriptions") or []),
        "lat": loc.get("latitude"),
        "lng": loc.get("longitude"),
        "maps_url": p.get("googleMapsUri", ""),
    }


def _query(client: httpx.Client, text: str, place_type: str | None, region: str, language: str,
           max_pages: int, result: SearchResult) -> list[dict]:
    body: dict = {"textQuery": text, "languageCode": language, "regionCode": region, "pageSize": 20}
    if place_type:
        body["includedType"] = place_type
    out: list[dict] = []
    for _ in range(max_pages):
        r = client.post(SEARCH_URL, json=body, headers={
            "X-Goog-Api-Key": settings.google_places_api_key, "X-Goog-FieldMask": FIELDS})
        result.requests += 1
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", r.text)
            except ValueError:
                msg = r.text
            if r.status_code in (400, 401, 403) and not out and result.requests == 1:
                raise PlacesError(f"Google رفض الطلب ({r.status_code}): {msg[:300]}")
            if place_type and r.status_code == 400 and "includedType" in msg:  # type not supported: retry as text only
                body.pop("includedType", None)
                continue
            result.errors.append(f"{text}: {r.status_code} {msg[:200]}")
            break
        data = r.json()
        out.extend(data.get("places") or [])
        token = data.get("nextPageToken")
        if not token:
            break
        body = {**body, "pageToken": token}
    return out


def search(categories: list[str], areas: list[str], *, region: str = "EG", language: str = "ar",
           max_pages: int = 3, min_rating: float = 0, min_reviews: int = 0, skip_closed: bool = True,
           client: httpx.Client | None = None) -> SearchResult:
    if not configured():
        raise PlacesError("مفتاح Google Places غير مضبوط: شغّل set-google-places.bat (راجع docs/places-ar.md)")
    cats = [c for c in categories if c in CATEGORIES]
    custom = [c.strip() for c in categories if c not in CATEGORIES and c.strip()]  # free-text categories
    areas = [a.strip() for a in areas if a.strip()] or [""]
    pairs = [(c, a) for c in cats + custom for a in areas]
    if not pairs:
        raise PlacesError("اختر نوعًا واحدًا على الأقل")
    if len(pairs) > MAX_QUERIES:
        raise PlacesError(f"عدد الأنواع × المناطق = {len(pairs)}؛ الحد {MAX_QUERIES} في البحث الواحد")
    result = SearchResult()
    seen: dict[str, dict] = {}
    own = client is None
    client = client or httpx.Client(timeout=30)
    try:
        for cat, area in pairs:
            label, words, ptype = CATEGORIES.get(cat, (cat, cat, None))
            text = f"{words} في {area}" if area else words
            result.queries += 1
            for p in _query(client, text, ptype, region, language, max(1, min(3, max_pages)), result):
                row = _row(p, label, area)
                if not row["id"]:
                    continue
                if row["id"] in seen:  # found by another query: keep the first, note the extra category
                    prev = seen[row["id"]]
                    if label not in prev["category"].split("، "):
                        prev["category"] += "، " + label
                    continue
                seen[row["id"]] = row
    except httpx.HTTPError as exc:
        if not seen:
            raise PlacesError(f"تعذّر الاتصال بـ Google: {exc}") from exc
        result.errors.append(f"انقطع الاتصال: {exc}")
    finally:
        if own:
            client.close()
    rows = list(seen.values())
    if skip_closed:
        rows = [r for r in rows if r["status"] != STATUS["CLOSED_PERMANENTLY"]]
    rows = [r for r in rows if (r["rating"] or 0) >= min_rating and r["reviews"] >= min_reviews]
    rows.sort(key=lambda r: (-(r["reviews"] or 0), r["name"]))
    result.places = rows
    return result


CSV_COLUMNS = [("name", "الاسم"), ("category", "النوع"), ("type", "تصنيف جوجل"), ("area", "المنطقة"),
               ("address", "العنوان"), ("phone", "الهاتف"), ("phone_intl", "الهاتف الدولي"), ("website", "الموقع"),
               ("rating", "التقييم"), ("reviews", "عدد المراجعات"), ("price", "الأسعار"), ("status", "الحالة"),
               ("hours", "مواعيد العمل"), ("lat", "خط العرض"), ("lng", "خط الطول"), ("maps_url", "رابط الخريطة")]


def to_csv(rows: list[dict]) -> str:
    """UTF-8 with BOM so Excel shows Arabic correctly."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([h for _, h in CSV_COLUMNS])
    for r in rows:
        w.writerow(["" if r.get(k) is None else r.get(k) for k, _ in CSV_COLUMNS])
    return "﻿" + buf.getvalue()
