from datetime import datetime, timezone

from app.models import Campaign, ContentItem, Project, Publication


def _approved_scheduled(session):
    p = Project(name="معين", status="active", timezone="Asia/Riyadh")
    session.add(p); session.flush()
    c = Campaign(project_id=p.id, name="v6", objective="beta")
    session.add(c); session.flush()
    item = ContentItem(project_id=p.id, campaign_id=c.id, platform="instagram",
                       headline="سجّلني", caption="old", media_type="video",
                       design={"pinned_comment": "old"}, status="approved")
    session.add(item); session.flush()
    pub = Publication(project_id=p.id, content_item_id=item.id, platform="instagram",
                      provider="meta", status="scheduled",
                      scheduled_at=datetime(2026, 12, 27, 16, tzinfo=timezone.utc))
    session.add(pub); session.commit()
    return item, pub


def test_origin_caption_and_pinned_comment_patch_keeps_approval_and_schedule(client, session):
    item, pub = _approved_scheduled(session)
    pinned = ("حمّل معين من هنا: https://getmaeen.com/ واكتب «تجربة» في تعليق "
              "وأبعت لك كود النسخة التجريبية المجانية: 30 دقيقة معالجة بالذكاء الاصطناعي كل شهر.")
    r = client.patch(f"/api/v1/content-items/{item.id}",
                     json={"caption": "نسخة تجريبية مجانية", "pinned_comment": pinned})
    assert r.status_code == 200, r.text
    assert r.json()["caption"] == "نسخة تجريبية مجانية"
    assert r.json()["design"]["pinned_comment"] == pinned
    assert r.json()["status"] == "approved"
    session.refresh(pub)
    assert pub.status == "scheduled"


def test_approved_non_copy_edit_stays_locked(client, session):
    item, _ = _approved_scheduled(session)
    r = client.patch(f"/api/v1/content-items/{item.id}", json={"headline": "new"})
    assert r.status_code == 409
