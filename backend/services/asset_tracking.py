"""Settings › Industry › Asset tracking (organisations.enable_asset_tracking).

Off means the shop keeps no customer items (house calls, tailoring, consulting): nobody is asked
for one, a new job, booking or check-in never needs or makes one, and the app hides them. Nothing
is deleted: a job that already has an item keeps it, and switching on again brings everything back.
"""
from typing import Optional

from sqlalchemy import select

# Built-in form fields about the item, by form: not on the form while the shop keeps no items.
ITEM_FIELDS = {"order": frozenset({"asset"}), "lead": frozenset({"device", "serial"})}


def on(org) -> bool:
    return getattr(org, "enable_asset_tracking", True) is not False


async def tracks_items(db, org_id: Optional[str]) -> bool:
    from backend.models import Organisation
    return (await db.execute(select(Organisation.enable_asset_tracking).where(
        Organisation.id == org_id))).scalar_one_or_none() is not False


def without_item(data) -> None:
    """Forget the new-item details on a job being created (an older form or an app may still send them)."""
    for name, field in type(data).model_fields.items():
        if name.startswith("asset_"):
            setattr(data, name, field.default)


def item_text(*parts) -> str:
    """What the customer called their item, as a line for the job's own text."""
    named = " ".join(str(p).strip() for p in parts if p and str(p).strip())
    return f"Item: {named}" if named else ""
