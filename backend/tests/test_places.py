import json

import httpx
import pytest

from app import places
from app.config import settings


def place(pid, name, reviews=10, rating=4.5, status="OPERATIONAL", phone="010 0000 0000"):
    return {"id": pid, "displayName": {"text": name}, "formattedAddress": "Cairo", "rating": rating,
            "userRatingCount": reviews, "businessStatus": status, "nationalPhoneNumber": phone,
            "googleMapsUri": f"https://maps.google.com/?cid={pid}", "location": {"latitude": 30.0, "longitude": 31.2}}


def fake_google(pages_by_query):
    """pages_by_query: {textQuery: [page1_places, page2_places, ...]}; records every request body."""
    seen = []

    def handler(req: httpx.Request):
        assert req.headers["X-Goog-Api-Key"] == "test-key"
        assert "places.nationalPhoneNumber" in req.headers["X-Goog-FieldMask"]
        body = json.loads(req.content)
        seen.append(body)
        pages = pages_by_query.get(body["textQuery"], [[]])
        i = int(body.get("pageToken", "0"))
        out = {"places": pages[i]}
        if i + 1 < len(pages):
            out["nextPageToken"] = str(i + 1)
        return httpx.Response(200, json=out)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(settings, "google_places_api_key", "test-key")


def test_search_pages_merges_and_filters(key):
    client, seen = fake_google({
        "كافيه في مدينة نصر": [[place("a", "Cafe A", 50)], [place("b", "Cafe B", 5, rating=3.0)]],
        "مطاعم في مدينة نصر": [[place("a", "Cafe A", 50), place("c", "Closed", 99, status="CLOSED_PERMANENTLY")]],
    })
    res = places.search(["cafes", "restaurants"], ["مدينة نصر"], client=client)
    assert [p["id"] for p in res.places] == ["a", "b"]  # merged duplicate, closed dropped, most reviews first
    assert res.places[0]["category"] == "كافيهات، مطاعم"
    assert res.requests == 3 and res.queries == 2
    assert seen[0]["includedType"] == "cafe" and seen[0]["regionCode"] == "EG"
    assert places.search(["cafes"], ["مدينة نصر"], min_rating=4, client=client).places[0]["id"] == "a"


def test_free_text_category_and_csv(key):
    client, seen = fake_google({"بادل في المعادي": [[place("p", "Padel, Club")]]})
    res = places.search(["بادل"], ["المعادي"], client=client)
    assert "includedType" not in seen[0]
    text = places.to_csv(res.places)
    assert text.startswith("﻿الاسم,") and '"Padel, Club"' in text


def test_errors(monkeypatch, key):
    with pytest.raises(places.PlacesError):
        places.search(["cafes"] * 41, ["x"])
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": {"message": "API not enabled"}})))
    with pytest.raises(places.PlacesError, match="API not enabled"):
        places.search(["cafes"], ["x"], client=client)
    monkeypatch.setattr(settings, "google_places_api_key", "")
    with pytest.raises(places.PlacesError, match="set-google-places"):
        places.search(["cafes"], ["x"])


def test_api(client, monkeypatch):
    r = client.get("/api/v1/places/categories")
    assert r.status_code == 200 and any(c["key"] == "kids_play" for c in r.json()["categories"])
    monkeypatch.setattr(settings, "google_places_api_key", "")
    assert client.post("/api/v1/places/search", json={"categories": ["cafes"], "areas": ["x"]}).status_code == 422
    monkeypatch.setattr(places, "search", lambda *a, **k: places.SearchResult(places=[{"id": "z"}], queries=1, requests=1))
    r = client.post("/api/v1/places/search", json={"categories": ["cafes"], "areas": ["x"]})
    assert r.status_code == 200 and r.json()["places"] == [{"id": "z"}]
