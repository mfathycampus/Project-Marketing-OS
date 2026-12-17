"""Campaign-generation evals: does a prompt or model change make the content better or worse?

Runs every brief in evals/briefs.json through the real generator (in a throwaway in-memory database, never
the live one), then scores the output with the same checks the reviewer sees on the cards:

    python -m app.ai.evals                       # the configured provider and the current prompt
    python -m app.ai.evals --prompt campaign.v6  # compare with an older prompt version
    python -m app.ai.evals --only moeen --out report.json

Scores (higher is better unless noted):
  valid          share of briefs that produced a campaign passing validation (after at most one repair)
  first_try      share valid without a repair round
  clean_items    share of posts with no quality error
  cta            share of posts with a call to action
  template_mix   distinct templates / posts, per campaign (1 = all different)
  dup_headlines  share of posts whose headline repeats another in the campaign (lower is better)
  forbidden      posts using a forbidden brand word (must be 0)
  cost_usd       what the run cost
"""
import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

BRIEFS = Path(__file__).resolve().parents[2] / "evals" / "briefs.json"


def _project(session, spec: dict):
    from app.models import AudienceProfile, BrandProfile, BrandRule, Product, Project

    p = Project(name=spec["brand"]["name"])
    session.add(p)
    session.flush()
    session.add(BrandProfile(project_id=p.id, **spec["brand"]))
    session.add(AudienceProfile(project_id=p.id, **spec.get("audience", {})))
    for prod in spec.get("products", []):
        session.add(Product(project_id=p.id, **prod))
    for rule in spec.get("rules", []):
        session.add(BrandRule(project_id=p.id, **rule))
    session.commit()
    return p


def score_campaign(session, campaign) -> dict:
    from app.content.quality import campaign_report, check_item

    items = list(campaign.items)
    reports = [check_item(session, it, {}) for it in items]
    codes = Counter(i["code"] for r in reports for i in r["issues"])
    templates = {(it.design or {}).get("template_key") for it in items}
    return {
        "posts": len(items),
        "clean": sum(r["ok"] for r in reports),
        "cta": sum(bool((it.cta or "").strip()) for it in items),
        "template_mix": round(len(templates) / max(len(items), 1), 2),
        "dup_headlines": codes.get("duplicate_headline", 0),
        "forbidden": codes.get("forbidden_word", 0),
        "issues": dict(codes),
        "variety_warning": bool(campaign_report(session, campaign.id)["issues"]),
        "headlines": [it.headline for it in items],
    }


def run(llm=None, prompt: str = "campaign.v10", only: str = "", briefs_file: Path = BRIEFS) -> dict:
    from app import db
    from app.ai.costs import run_cost
    from app.ai.orchestrator import AIOrchestrator
    from app.ai.provider import get_provider
    from app.ai.schemas import CampaignRequest
    from app.models import AIRun

    data = json.loads(Path(briefs_file).read_text(encoding="utf-8"))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    db.Base.metadata.create_all(engine)
    maker = sessionmaker(engine, expire_on_commit=False)
    llm = llm or get_provider()
    rows = []
    with maker() as session:
        projects = {k: _project(session, v) for k, v in data["brands"].items()}
        for b in data["briefs"]:
            if only and only not in b["id"]:
                continue
            req = CampaignRequest(objective=b["objective"], post_count=b["post_count"], platforms=b["platforms"],
                                  brief=b["brief"], video_count=b.get("video_count", 0), duration_days=b.get("days", 7))
            row = {"id": b["id"], "brand": b["brand"]}
            t0 = time.time()
            try:
                c = AIOrchestrator(session, llm).generate_campaign(projects[b["brand"]].id, req, prompt=prompt)
                row.update(ok=True, **score_campaign(session, c))
            except Exception as exc:  # noqa: BLE001 - an eval records failures, it does not stop on them
                session.rollback()
                row.update(ok=False, error=f"{type(exc).__name__}: {exc}"[:300])
            row["seconds"] = round(time.time() - t0, 1)
            runs = session.scalars(select(AIRun).order_by(AIRun.created_at.desc())).first()
            row["attempts"] = getattr(runs, "attempts", None)
            rows.append(row)
        cost = sum(run_cost(r.model, r.input_tokens, r.output_tokens, r.cache_read_tokens, r.cache_write_tokens)
                   for r in session.scalars(select(AIRun)))
    ok = [r for r in rows if r["ok"]]
    posts = sum(r["posts"] for r in ok) or 1
    summary = {
        "prompt": prompt, "model": getattr(llm, "model", "?"), "briefs": len(rows),
        "valid": round(len(ok) / max(len(rows), 1), 2),
        "first_try": round(sum(r.get("attempts") == 1 for r in ok) / max(len(rows), 1), 2),
        "clean_items": round(sum(r["clean"] for r in ok) / posts, 2),
        "cta": round(sum(r["cta"] for r in ok) / posts, 2),
        "template_mix": round(sum(r["template_mix"] for r in ok) / max(len(ok), 1), 2),
        "dup_headlines": round(sum(r["dup_headlines"] for r in ok) / posts, 2),
        "forbidden": sum(r["forbidden"] for r in ok),
        "cost_usd": round(cost, 3),
        "top_issues": Counter({k: v for r in ok for k, v in r["issues"].items()}).most_common(6),
    }
    return {"summary": summary, "rows": rows}


def _print(report: dict) -> None:
    s = report["summary"]
    print(f"\nPrompt {s['prompt']} · model {s['model']} · {s['briefs']} briefs · cost ${s['cost_usd']}")
    for k in ("valid", "first_try", "clean_items", "cta", "template_mix", "dup_headlines", "forbidden"):
        print(f"  {k:<14} {s[k]}")
    if s["top_issues"]:
        print("  top issues     " + ", ".join(f"{k}×{v}" for k, v in s["top_issues"]))
    for r in report["rows"]:
        mark = "✓" if r["ok"] else "✗"
        extra = f"{r['clean']}/{r['posts']} clean, mix {r['template_mix']}" if r["ok"] else r["error"]
        print(f"  {mark} {r['id']:<22} {extra}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prompt", default="campaign.v10")
    ap.add_argument("--only", default="", help="run briefs whose id contains this text")
    ap.add_argument("--out", default="", help="write the full JSON report here")
    args = ap.parse_args(argv)
    report = run(prompt=args.prompt, only=args.only)
    _print(report)
    if args.out:
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report["summary"]["valid"] >= 0.8 and report["summary"]["forbidden"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
