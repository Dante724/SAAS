"""Phase E — Customer Feedback.
Three rating systems (5-point, like/dislike, NPS). A status trigger creates a
pending Feedback row (see orders.change_status); the customer submits via a
public token page. Settings define the system + per-band answer messages.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from backend.db.database import get_db
from backend.db.tenancy import set_tenant
from backend.services.dates import parse_date
from backend.models import Feedback, FeedbackSettings, Order, OrderStatus
from backend.services.auth import get_current_employee, Employee, require_perm
from backend.services.role_limits import report_allowed
from backend.services.money import q2
from backend.services.dates import now_utc

router = APIRouter(prefix="/api/feedback", tags=["feedback"])


def _ser_settings(s: FeedbackSettings) -> dict:
    return {
        "id": s.id, "system": s.system, "trigger_status_id": s.trigger_status_id,
        "heading": s.heading, "subheading": s.subheading, "question": s.question,
        "clarify_question": s.clarify_question, "bands": s.bands or {}, "active": s.active,
        "google_review_url": getattr(s, "google_review_url", None),
    }


@router.get("/settings")
async def get_settings(
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    s = (await db.execute(select(FeedbackSettings).where(FeedbackSettings.org_id == current.org_id))).scalar_one_or_none()
    if not s:
        return {"settings": None}
    return {"settings": _ser_settings(s)}


class SettingsIn(BaseModel):
    system: str = "five_point"          # five_point|like|nps
    trigger_status_id: Optional[str] = None
    heading: str = "How did we do?"
    subheading: Optional[str] = None
    question: str = "How would you rate your experience?"
    clarify_question: Optional[str] = "Tell us more"
    bands: dict = {}                    # {"low": "...", "mid": "...", "high": "..."}
    active: bool = False
    google_review_url: Optional[str] = None


@router.put("/settings")
async def save_settings(
    data: SettingsIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_manage_settings")),
):
    if data.trigger_status_id:
        # Only this shop's statuses (or the shared defaults) can trigger a feedback request.
        ok = (await db.execute(select(OrderStatus.id).where(
            OrderStatus.id == data.trigger_status_id,
            or_(OrderStatus.org_id == current.org_id, OrderStatus.org_id.is_(None))))).scalar_one_or_none()
        if not ok:
            raise HTTPException(404, "That status isn't one of this shop's statuses")
    s = (await db.execute(select(FeedbackSettings).where(FeedbackSettings.org_id == current.org_id))).scalar_one_or_none()
    if not s:
        s = FeedbackSettings(org_id=current.org_id)
        db.add(s)
    s.system = data.system
    s.trigger_status_id = data.trigger_status_id
    s.heading = data.heading
    s.subheading = data.subheading
    s.question = data.question
    s.clarify_question = data.clarify_question
    s.bands = data.bands
    s.active = data.active
    url = (data.google_review_url or "").strip() or None
    if url and not url.lower().startswith(("https://", "http://")):
        # shown as a button on the customer's public page: never a javascript: link
        raise HTTPException(422, "Enter a web address starting with https://")
    s.google_review_url = url
    await db.commit()
    return {"ok": True}


@router.get("/list", dependencies=[Depends(report_allowed("feedback"))])   # rp01: Reports › Feedback
async def list_feedback(
    date_from: Optional[str] = None,          # ratings sent on these shop days
    date_to: Optional[str] = None,
    location_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    from backend.services import home, scoping
    from backend.services.dates import report_edge
    places = await home.places_for(db, current, location_id)
    mine = home.feedback_conds(await scoping.scope_for(db, current), current.org_id, places)
    tz = await home.clock(db, current.org_id, places)
    df = report_edge(date_from, tz, end=False) if date_from else None
    dt = report_edge(date_to, tz, end=True) if date_to else None
    when = [*([Feedback.submitted_at >= df] if df else []), *([Feedback.submitted_at <= dt] if dt else [])]
    rows = (await db.execute(select(Feedback).where(Feedback.org_id == current.org_id, *mine, *when)
        .order_by(Feedback.created_at.desc()).limit(200))).scalars().all()
    from backend.services.batching import names_by_id
    orders = await names_by_id(db, Order.id, Order.order_number, [f.order_id for f in rows],
                               org_col=Order.org_id, org_id=current.org_id)
    submitted = [f for f in rows if f.submitted_at]
    # NPS calc (if any nps responses)
    nps_resp = [f for f in submitted if f.system == "nps" and f.rating is not None]
    nps = None
    if nps_resp:
        promoters = sum(1 for f in nps_resp if f.rating >= 9)
        detractors = sum(1 for f in nps_resp if f.rating <= 6)
        nps = round((promoters - detractors) / len(nps_resp) * 100)
    # 5-point average
    five = [f for f in submitted if f.system == "five_point" and f.rating is not None]
    avg5 = q2(sum(f.rating for f in five) / len(five)) if five else None
    if when:      # a chosen window: over every rating in it, not only the 200 listed
        got = await home.rating(db, current.org_id, mine, df, dt) or {}
        nps, avg5 = got.get("nps"), got.get("average")
    return {
        "items": [{"id": f.id, "order_number": orders.get(f.order_id, "—"), "system": f.system,
                   "rating": f.rating, "comment": f.comment,
                   "submitted_at": f.submitted_at.isoformat() if f.submitted_at else None,
                   "pending": f.submitted_at is None} for f in rows],
        "nps": nps, "avg_five_point": avg5,
        "response_rate": round(len(submitted) / len(rows) * 100) if rows else 0,
    }


# ── Public submission (no auth) ──

@router.get("/public/{token}")
async def public_form(token: str, db: AsyncSession = Depends(get_db)):
    fb = (await db.execute(select(Feedback).where(Feedback.token == token))).scalar_one_or_none()
    if not fb:
        raise HTTPException(404, "Feedback link not found")
    set_tenant(db, fb.org_id)   # the rest of this public request only sees this shop
    s = (await db.execute(select(FeedbackSettings).where(FeedbackSettings.org_id == fb.org_id))).scalar_one_or_none()
    # A suspended shop takes no feedback (services/org_live): the page says so up front instead
    # of letting the customer write a review that would be refused on submit.
    from backend.services.org_live import PUBLIC_OFF_MESSAGE, org_id_is_live
    accepting = await org_id_is_live(db, fb.org_id)
    return {
        "accepting": accepting,
        "message": None if accepting else PUBLIC_OFF_MESSAGE,
        "system": fb.system,
        "already_submitted": fb.submitted_at is not None,
        "rating": fb.rating,
        "heading": s.heading if s else "How did we do?",
        "subheading": s.subheading if s else None,
        "question": s.question if s else "How would you rate your experience?",
        "clarify_question": s.clarify_question if s else "Tell us more",
        "bands": (s.bands if s else {}) or {},
    }


class SubmitIn(BaseModel):
    rating: int = Field(ge=-1, le=10)          # per rating system: check_rating
    comment: Optional[str] = Field(None, max_length=2000)


# PR A: the ratings each system takes. The track page sends 1-5 stars, 1 (Good) / -1 (Not great),
# or 0-10; older like/dislike rows may hold 0 for "dislike".
RANGES = {"five_point": (1, 5), "like": (-1, 1), "nps": (0, 10)}
ALREADY_RATED = "Thanks, we already have your feedback for this job."


def check_rating(system: Optional[str], rating: int) -> None:
    lo, hi = RANGES.get(system or "five_point", RANGES["five_point"])
    if not lo <= rating <= hi:
        if system == "like":
            raise HTTPException(422, "Please choose Good or Not great.")
        raise HTTPException(422, f"Please choose a rating from {lo} to {hi}.")


def in_range(system: Optional[str], rating) -> bool:
    lo, hi = RANGES.get(system or "five_point", RANGES["five_point"])
    return rating is not None and lo <= rating <= hi


async def lock_feedback(db: AsyncSession, org_id: str) -> None:
    """One rating at a time per shop: a no-op UPDATE of the shop's feedback settings (a row lock on
    Postgres, the write lock on SQLite), so a second post sees the first one's rating."""
    await db.execute(update(FeedbackSettings).where(FeedbackSettings.org_id == org_id)
                     .values(system=FeedbackSettings.system).execution_options(synchronize_session=False))


async def of_current_customer(db: AsyncSession, order_id: str) -> list:
    """Conditions leaving out what an earlier customer of this job rated."""
    from backend.services.job_customer import changed_at
    since = await changed_at(db, order_id)
    return [Feedback.created_at > since] if since else []


async def already_rated(db: AsyncSession, order_id: Optional[str]) -> bool:
    """Once per job and customer: any submitted rating for this order, from either route."""
    if not order_id:
        return False
    return (await db.execute(select(Feedback.id).where(
        Feedback.order_id == order_id, Feedback.submitted_at.isnot(None),
        *await of_current_customer(db, order_id)).limit(1))).first() is not None


def _band_message(system: str, rating: int, bands: dict) -> str:
    """Return the answer-to-score message for the rating band (Orderry)."""
    if not bands:
        return "Thank you for your feedback!"
    if system == "nps":
        if rating <= 6: return bands.get("low", "Thanks — we'll be in touch to improve.")
        if rating <= 8: return bands.get("mid", "Thanks! What could we improve?")
        return bands.get("high", "Thank you! We'd love a public review.")
    if system == "five_point":
        if rating <= 3: return bands.get("low", "Sorry to hear that — we'll reach out.")
        if rating == 4: return bands.get("mid", "Thanks! How can we earn a 5?")
        return bands.get("high", "Thank you! We'd love a public review.")
    # like/dislike
    return bands.get("high", "Thanks for your feedback!") if rating >= 1 else bands.get("low", "Sorry — we'll do better.")


@router.post("/public/{token}")
async def submit_feedback(token: str, data: SubmitIn, db: AsyncSession = Depends(get_db)):
    fb = (await db.execute(select(Feedback).where(Feedback.token == token))).scalar_one_or_none()
    if not fb:
        raise HTTPException(404, "Feedback link not found")
    set_tenant(db, fb.org_id)   # the rest of this public request only sees this shop
    from backend.services.org_live import assert_public_live
    await assert_public_live(db, fb.org_id)       # suspended: 403 with a polite, neutral message
    if fb.submitted_at:
        raise HTTPException(409, "Feedback already submitted")
    check_rating(fb.system, data.rating)
    await lock_feedback(db, fb.org_id)
    if await already_rated(db, fb.order_id):   # PR A: once per job, whichever link was used
        raise HTTPException(409, ALREADY_RATED)
    fb.rating = data.rating
    fb.comment = data.comment
    fb.submitted_at = now_utc()
    s = (await db.execute(select(FeedbackSettings).where(FeedbackSettings.org_id == fb.org_id))).scalar_one_or_none()
    from backend.routers.feed import log_system_event
    await log_system_event(db, fb.org_id, "order", fb.order_id,
                           f"Customer left feedback: {data.rating}{' — ' + data.comment if data.comment else ''}")
    await db.commit()
    return {"ok": True, "message": _band_message(fb.system, data.rating, (s.bands if s else {}) or {})}


# ── Build 81: feedback report ────────────────────────────────────────────────
@router.get("/report")
async def feedback_report(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(get_current_employee),
):
    """Aggregate the feedback that has actually been submitted.

    Reports the average rating, the score distribution, and — for NPS — the real NPS
    figure (%promoters − %detractors), which is not the same thing as an average and
    can't be derived from one.
    """
    from datetime import datetime as _dtm

    q = select(Feedback).where(Feedback.org_id == current.org_id,
                               Feedback.submitted_at.isnot(None))
    if date_from:
        q = q.where(Feedback.submitted_at >= _dtm.combine(
            parse_date(date_from, "date_from"), _dtm.min.time()))
    if date_to:
        q = q.where(Feedback.submitted_at <= _dtm.combine(
            parse_date(date_to, "date_to"), _dtm.max.time()))
    rows = (await db.execute(q)).scalars().all()
    # PR A: a rating outside its system's range (stored before ratings were checked) is ignored
    rows = [r for r in rows if r.rating is None or in_range(r.system, r.rating)]

    total = len(rows)
    if not total:
        return {"total": 0, "average": None, "nps": None, "distribution": {},
                "promoters": 0, "passives": 0, "detractors": 0, "with_comment": 0}

    ratings = [r.rating for r in rows if r.rating is not None]
    avg = q2(sum(ratings) / len(ratings)) if ratings else None

    distribution: dict = {}
    for r in ratings:
        distribution[str(r)] = distribution.get(str(r), 0) + 1

    # NPS is only meaningful for 0–10 responses
    nps_rows = [r.rating for r in rows if r.system == "nps" and r.rating is not None]
    promoters = sum(1 for x in nps_rows if x >= 9)
    passives = sum(1 for x in nps_rows if 7 <= x <= 8)
    detractors = sum(1 for x in nps_rows if x <= 6)
    nps = None
    if nps_rows:
        nps = round((promoters - detractors) / len(nps_rows) * 100)

    return {
        "total": total,
        "average": avg,
        "nps": nps,
        "distribution": distribution,
        "promoters": promoters,
        "passives": passives,
        "detractors": detractors,
        "with_comment": sum(1 for r in rows if r.comment),
    }
