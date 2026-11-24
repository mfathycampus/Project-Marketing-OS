from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app import places

router = APIRouter(prefix="/places")


class PlacesSearch(BaseModel):
    categories: list[str] = Field(min_length=1, max_length=20)
    areas: list[str] = Field(default_factory=list, max_length=40)
    region: str = Field(default="EG", min_length=2, max_length=2)
    max_pages: int = Field(default=3, ge=1, le=3)
    min_rating: float = Field(default=0, ge=0, le=5)
    min_reviews: int = Field(default=0, ge=0)
    skip_closed: bool = True


@router.get("/categories")
def categories():
    return {"configured": places.configured(), "max_queries": places.MAX_QUERIES,
            "categories": [{"key": k, "label": v[0]} for k, v in places.CATEGORIES.items()]}


@router.post("/search")
async def search(body: PlacesSearch):
    areas = [a[:80] for a in body.areas]
    cats = [c[:60] for c in body.categories]
    try:
        res = await run_in_threadpool(places.search, cats, areas, region=body.region.upper(),
                                      max_pages=body.max_pages, min_rating=body.min_rating,
                                      min_reviews=body.min_reviews, skip_closed=body.skip_closed)
    except places.PlacesError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"places": res.places, "queries": res.queries, "requests": res.requests, "errors": res.errors}
