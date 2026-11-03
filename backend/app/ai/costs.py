"""What the AI costs, per project and month, and the monthly cap.

Prices are USD per million tokens (input, output, cache read, cache write). Unknown or free models
(the free provider chain, the fake provider) cost 0. Adjust PRICES when Anthropic's prices change."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

PRICES = {  # family -> (input, output, cache read, cache write)
    "opus": (15.0, 75.0, 1.5, 18.75),
    "sonnet": (3.0, 15.0, 0.3, 3.75),
    "haiku": (1.0, 5.0, 0.1, 1.25),
}


def price_of(model: str) -> tuple[float, float, float, float]:
    m = (model or "").lower()
    if "claude" not in m and not any(f in m for f in PRICES):
        return (0.0, 0.0, 0.0, 0.0)
    return next((p for f, p in PRICES.items() if f in m), PRICES["sonnet"])


def run_cost(model: str, inp: int, out: int, cache_read: int, cache_write: int) -> float:
    pi, po, pr, pw = price_of(model)
    return (inp * pi + out * po + cache_read * pr + cache_write * pw) / 1_000_000


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_cost(session: Session, project_id: uuid.UUID | None = None, now: datetime | None = None) -> float:
    from app.models import AIRun

    q = select(AIRun.model, func.sum(AIRun.input_tokens), func.sum(AIRun.output_tokens),
               func.sum(AIRun.cache_read_tokens), func.sum(AIRun.cache_write_tokens)) \
        .where(AIRun.created_at >= month_start(now)).group_by(AIRun.model)
    if project_id is not None:
        q = q.where(AIRun.project_id == project_id)
    return round(sum(run_cost(m, a or 0, b or 0, c or 0, d or 0) for m, a, b, c, d in session.execute(q)), 4)


def budget_of(session: Session, project_id: uuid.UUID) -> float:
    from app.config import settings
    from app.models import Project

    p = session.get(Project, project_id)
    return p.ai_budget_usd if p is not None and p.ai_budget_usd is not None else settings.ai_monthly_budget_usd


class BudgetExceeded(RuntimeError):
    pass


def check_budget(session: Session, project_id: uuid.UUID) -> None:
    """Raise when the project's AI spend this month reached its cap; warn once at 80%. Cap 0 = no cap."""
    budget = budget_of(session, project_id)
    if budget <= 0:
        return
    spent = month_cost(session, project_id)
    month = month_start().strftime("%Y-%m")
    if spent >= budget:
        _warn(session, project_id, f"budget100:{month}", "high", f"وصلت تكلفة الذكاء الاصطناعي للسقف الشهري ({budget:g}$)",
              f"المصروف هذا الشهر {spent:.2f}$. توقف التوليد حتى بداية الشهر القادم.",
              "ارفع السقف من «حالة النظام» إن أردت المتابعة.")
        raise BudgetExceeded(f"تجاوز المشروع سقف تكلفة الذكاء الاصطناعي الشهري ({spent:.2f}$ من {budget:g}$). "
                             "ارفع السقف من «حالة النظام» أو انتظر بداية الشهر.")
    if spent >= 0.8 * budget:
        _warn(session, project_id, f"budget80:{month}", "medium", "تكلفة الذكاء الاصطناعي تجاوزت 80% من السقف الشهري",
              f"المصروف {spent:.2f}$ من {budget:g}$.", "راجع «حالة النظام»؛ عند بلوغ السقف يتوقف التوليد.")


def _warn(session, project_id, fp, severity, title, reason, action):
    try:
        from app.publishing.monitor import raise_alert
        raise_alert(session, project_id, fp, severity, "ai_budget", title, reason, action, link="")
    except Exception:  # noqa: BLE001
        pass
