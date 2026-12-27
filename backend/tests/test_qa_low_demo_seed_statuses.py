"""QA low #3: the demo seed's job statuses must carry the same rules a real new shop gets, so
testers on demo data see e.g. the "must be paid" gate on Delivered (statuses.ensure_seeded)."""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import OrderStatus, Organisation

RULES = ("name", "status_group", "is_default", "triggers_invoice", "triggers_notification",
         "triggers_payment", "is_terminal", "locks_edits", "require_comment", "require_payment",
         "require_checklist")


async def _work_order_rules(db, org_id):
    rows = (await db.execute(select(OrderStatus).where(
        OrderStatus.org_id == org_id, OrderStatus.record_type == "work_order",
        OrderStatus.is_estimate.is_(False)))).scalars().all()
    return {s.key: {f: getattr(s, f) for f in RULES} for s in rows}


@pytest.mark.asyncio
async def test_demo_seed_statuses_match_a_new_shop(db, monkeypatch, tmp_path):
    import scripts.seed as seed
    from scripts import demo_credentials as dc
    monkeypatch.setattr(dc, "DEMO_FILE", tmp_path / ".env.demo")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "demo-admin-test-pw")
    monkeypatch.setenv("DEMO_STAFF_PASSWORD", "demo-staff-test-pw")
    monkeypatch.setattr(seed, "AsyncSessionLocal", async_sessionmaker(db.bind, expire_on_commit=False))
    await seed.seed_demo_data()
    demo = (await db.execute(select(Organisation).where(Organisation.name == "Fix-It Pro Repairs"))).scalar_one()

    from backend.routers.statuses import ensure_seeded
    fresh = Organisation(name="Brand new shop")
    db.add(fresh)
    await db.commit()
    await ensure_seeded(db, fresh.id)

    demo_rules, new_rules = await _work_order_rules(db, demo.id), await _work_order_rules(db, fresh.id)
    assert demo_rules["delivered"]["require_payment"] is True
    assert demo_rules == new_rules
