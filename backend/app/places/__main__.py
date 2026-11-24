"""Command line: python -m app.places --areas "مدينة نصر,التجمع الخامس" --types cafes,restaurants --out places.csv"""
import argparse
import sys
from pathlib import Path

from app.places import CATEGORIES, PlacesError, search, to_csv


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Entertainment places from Google Places -> CSV")
    ap.add_argument("--types", default="restaurants,cafes,parks,kids_play",
                    help="comma separated: " + ", ".join(CATEGORIES) + " (or any free words)")
    ap.add_argument("--areas", required=True, help="comma separated areas/cities, e.g. 'مدينة نصر,المعادي'")
    ap.add_argument("--region", default="EG")
    ap.add_argument("--min-rating", type=float, default=0)
    ap.add_argument("--min-reviews", type=int, default=0)
    ap.add_argument("--out", default="places.csv")
    a = ap.parse_args(argv)
    try:
        res = search(a.types.split(","), a.areas.split(","), region=a.region,
                     min_rating=a.min_rating, min_reviews=a.min_reviews)
    except PlacesError as exc:
        print(exc, file=sys.stderr)
        return 1
    Path(a.out).write_text(to_csv(res.places), encoding="utf-8")
    print(f"{len(res.places)} places, {res.queries} searches, {res.requests} requests -> {a.out}")
    for e in res.errors:
        print("warning:", e, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
