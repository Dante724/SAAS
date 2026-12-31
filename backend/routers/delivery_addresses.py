"""Delivery addresses — up to 10 addresses per contact (G9)."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.db.database import get_db
from backend.models import DeliveryAddress, Employee
from backend.services.auth import record_scope, require_perm
from backend.services.dates import now_utc
from backend.services.scoping import require_client

router = APIRouter(prefix="/api/clients/{client_id}/delivery-addresses", tags=["delivery-addresses"],
                   dependencies=[Depends(record_scope)])

MAX_ADDRESSES = 10


class AddressIn(BaseModel):
    label: str = Field("", max_length=100)
    street: Optional[str] = Field(None, max_length=200)
    city: Optional[str] = Field(None, max_length=120)
    region: Optional[str] = Field(None, max_length=120)
    postcode: Optional[str] = Field(None, max_length=20)
    country: Optional[str] = Field(None, max_length=2)
    is_default: bool = False
    delivery_method: Optional[str] = Field(None, max_length=30)


def _ser(a: DeliveryAddress) -> dict:
    return {
        "id": a.id, "label": a.label, "street": a.street,
        "city": a.city, "region": a.region, "postcode": a.postcode,
        "country": a.country, "is_default": a.is_default,
        "delivery_method": a.delivery_method,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


@router.get("")
async def list_addresses(
    client_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_view_client_info")),
):
    await require_client(db, current, client_id)
    rows = (await db.execute(
        select(DeliveryAddress).where(
            DeliveryAddress.org_id == current.org_id,
            DeliveryAddress.client_id == client_id,
        ).order_by(DeliveryAddress.is_default.desc(), DeliveryAddress.created_at)
    )).scalars().all()
    return {"items": [_ser(r) for r in rows]}


@router.post("", status_code=201)
async def create_address(
    client_id: str,
    data: AddressIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    await require_client(db, current, client_id)
    count = (await db.execute(
        select(func.count()).where(
            DeliveryAddress.org_id == current.org_id,
            DeliveryAddress.client_id == client_id,
        )
    )).scalar() or 0
    if count >= MAX_ADDRESSES:
        raise HTTPException(422, f"Maximum {MAX_ADDRESSES} delivery addresses per contact")
    if data.is_default:
        await _clear_default(db, current.org_id, client_id)
    a = DeliveryAddress(
        org_id=current.org_id, client_id=client_id,
        label=data.label, street=data.street, city=data.city,
        region=data.region, postcode=data.postcode, country=data.country,
        is_default=data.is_default, delivery_method=data.delivery_method,
        created_at=now_utc(),
    )
    db.add(a)
    await db.commit()
    await db.refresh(a)
    return _ser(a)


@router.patch("/{address_id}")
async def update_address(
    client_id: str,
    address_id: str,
    data: AddressIn,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    a = (await db.execute(
        select(DeliveryAddress).where(
            DeliveryAddress.id == address_id,
            DeliveryAddress.org_id == current.org_id,
            DeliveryAddress.client_id == client_id,
        )
    )).scalar_one_or_none()
    if not a:
        raise HTTPException(404, "Address not found")
    if data.is_default and not a.is_default:
        await _clear_default(db, current.org_id, client_id)
    for f in ("label", "street", "city", "region", "postcode", "country", "is_default", "delivery_method"):
        setattr(a, f, getattr(data, f))
    await db.commit()
    await db.refresh(a)
    return _ser(a)


@router.delete("/{address_id}")
async def delete_address(
    client_id: str,
    address_id: str,
    db: AsyncSession = Depends(get_db),
    current: Employee = Depends(require_perm("can_create_clients")),
):
    a = (await db.execute(
        select(DeliveryAddress).where(
            DeliveryAddress.id == address_id,
            DeliveryAddress.org_id == current.org_id,
            DeliveryAddress.client_id == client_id,
        )
    )).scalar_one_or_none()
    if not a:
        raise HTTPException(404, "Address not found")
    await db.delete(a)
    await db.commit()
    return {"ok": True}


async def _clear_default(db: AsyncSession, org_id: str, client_id: str):
    rows = (await db.execute(
        select(DeliveryAddress).where(
            DeliveryAddress.org_id == org_id,
            DeliveryAddress.client_id == client_id,
            DeliveryAddress.is_default == True,
        )
    )).scalars().all()
    for r in rows:
        r.is_default = False
