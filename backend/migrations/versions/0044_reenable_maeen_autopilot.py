"""D-456 repair: re-apply Maeen autopilot enable; 0043 did not reflect in the live UI at 15:20.

The autopilot was still disabled in production, so it generated nothing even
though the performance brake already capped it at three posts a week. This
migration turns on the existing worker for the Maeen project only. Generated
items still go through approval before scheduling; Muse supervises that queue.
"""
import json
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

PROJECT_ID = "e4b0567b-02be-4a07-9ebf-80e58922c924"
GUIDANCE = (
    "إشراف Muse. بيتا فقط: لا أسعار ولا بيع ولا اشترك الآن. الشعار «غِب، وشرحك حاضر» "
    "يظهر في كل منشور وفي نهاية كل فيديو مع لوجو معين الحقيقي. بداية متغيرة، محتوى واحد "
    "واضح، ودعوة تجربة واحدة. الهاشتاقات: #معين #غب_وشرحك_حاضر + هاشتاق موضوع واحد، "
    "واختم بسؤال. لا ادعاء كمال أو صفر تسريب أو خاصية غير مثبتة، واذكر مراجعة اللقطات "
    "بشريًا عند الكلام عن التمويه. الكابشن نفسه بلا وعد كود أو تجربة آلي؛ التعليق الإلزامي "
    "برابط https://getmaeen.com/ وخطة 30 دقيقة كل شهر يُضاف ويُتحقق منه حيًا بعد النشر "
    "على المنصات المناسبة، ولا وعد تجربة آلي على TikTok أو LinkedIn. لا تكرر جدولة ملء "
    "المنصات القائمة، ولا تنشر خارج الجدول المعتمد."
)


def upgrade():
    bind = op.get_bind()
    project = bind.execute(
        sa.text("SELECT id FROM projects WHERE id = :project_id AND status = 'active'"),
        {"project_id": PROJECT_ID},
    ).first()
    if project is None:
        return

    values = {
        "project_id": PROJECT_ID,
        "enabled": True,
        "posts_per_day": 1,
        "platforms": json.dumps(["instagram", "facebook", "tiktok", "linkedin"]),
        "horizon_days": 14,
        "batch_days": 7,
        "videos_per_week": 2,
        "media_mix": "auto",
        "post_times": json.dumps(["19:00"]),
        "review_lead_days": 2,
        "guidance": GUIDANCE,
        "brake": "auto",
        "updated_at": datetime.now(timezone.utc),
    }
    existing = bind.execute(
        sa.text("SELECT id FROM autopilot_settings WHERE project_id = :project_id"),
        {"project_id": PROJECT_ID},
    ).first()
    if existing:
        bind.execute(
            sa.text(
                """
                UPDATE autopilot_settings
                SET enabled = :enabled,
                    posts_per_day = :posts_per_day,
                    platforms = :platforms,
                    horizon_days = :horizon_days,
                    batch_days = :batch_days,
                    videos_per_week = :videos_per_week,
                    media_mix = :media_mix,
                    post_times = :post_times,
                    review_lead_days = :review_lead_days,
                    guidance = :guidance,
                    brake = :brake,
                    updated_at = :updated_at
                WHERE project_id = :project_id
                """
            ),
            values,
        )
    else:
        now = values["updated_at"]
        bind.execute(
            sa.text(
                """
                INSERT INTO autopilot_settings (
                    id, created_at, updated_at, project_id, enabled, posts_per_day,
                    platforms, horizon_days, batch_days, videos_per_week, media_mix,
                    post_times, review_lead_days, guidance, last_run_at, last_status,
                    last_error, notified_pending, brake, health
                ) VALUES (
                    :id, :created_at, :updated_at, :project_id, :enabled, :posts_per_day,
                    :platforms, :horizon_days, :batch_days, :videos_per_week, :media_mix,
                    :post_times, :review_lead_days, :guidance, NULL, '', NULL, 0, :brake, '{}'
                )
                """
            ),
            values | {"id": str(uuid.uuid4()), "created_at": now},
        )


def downgrade():
    # Deliberately do not disable a live operating setting on rollback.
    pass
