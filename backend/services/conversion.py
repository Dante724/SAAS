"""Build 76 — Product ↔ Asset conversion.

A **Product** is shop-owned catalog/inventory. An **Asset** (Device) is a physical
item being tracked/serviced, owned by a customer, supplier, or the company. They
are deliberately *not* merged: conversion moves an item between the two worlds and
writes an **immutable conversion document** recording exactly what happened.

Rules (Orderry):
  * Product → Asset only for **serialized** products, and only for a specific stock
    unit with a unique serial — the serial is what proves the physical item matches
    inventory.
  * A unit sitting on an **open work order** cannot be converted; close the order or
    remove the line first.
  * Converting a company-owned unit **removes it from available inventory**.
  * Conversion documents are never deleted. Reversal = the opposite conversion,
    which writes a second document and links the two.
"""
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import (
    AssetProductConversion,
    Device,
    Order,
    OrderItem,
    OrderStatus,
    Part,
    SerializedItem,
)
from backend.services.wording import humanize

OPEN_UNIT_STATUSES = ("allocated_to_order",)


async def _is_on_open_order(db: AsyncSession, org_id: str, unit: SerializedItem) -> bool:
    """True when the unit is attached to a work order that isn't closed/archived."""
    if not unit.order_id:
        return False
    order = (await db.execute(select(Order).where(Order.id == unit.order_id))).scalar_one_or_none()
    if not order or order.archived:
        return False
    terminal = (await db.execute(select(OrderStatus.is_terminal).where(
        OrderStatus.org_id == org_id, OrderStatus.key == order.status))).scalars().first()
    return not bool(terminal)


async def prefill_product_to_asset(db: AsyncSession, org_id: str, unit_id: str) -> dict:
    """Everything the convert-to-asset form should show, pre-filled from the unit."""
    unit, part = await _load_unit(db, org_id, unit_id)
    return {
        "serialized_item_id": unit.id,
        "part_id": part.id,
        "product_name": part.name,
        "owner_type": "company",                 # a stock unit is shop-owned
        "template_key": part.template_key,
        "asset_group_id": part.asset_group_id,
        "brand": part.asset_brand or part.brand,
        "model": part.asset_model or part.name,
        "serial": unit.serial_number,
        "condition": "used",
        "location_id": unit.location_id,
        "purchase_price": float(unit.unit_cost or 0),
        "image_data": part.image_data,
    }


async def _load_unit(db: AsyncSession, org_id: str, unit_id: str):
    unit = (await db.execute(select(SerializedItem).where(
        SerializedItem.id == unit_id, SerializedItem.org_id == org_id))).scalar_one_or_none()
    if not unit:
        raise HTTPException(404, "Stock unit not found")
    part = (await db.execute(select(Part).where(Part.id == unit.part_id))).scalar_one_or_none()
    if not part:
        raise HTTPException(404, "Product not found")
    return unit, part


async def product_to_asset(db: AsyncSession, org_id: str, employee_id: str, *,
                           unit_id: str, owner_type: str = "company",
                           client_id: Optional[str] = None,
                           template_key: Optional[str] = None,
                           asset_group_id: Optional[str] = None,
                           brand: Optional[str] = None, model: Optional[str] = None,
                           condition: Optional[str] = None,
                           custom_data: Optional[dict] = None,
                           notes: Optional[str] = None) -> tuple[Device, AssetProductConversion]:
    unit, part = await _load_unit(db, org_id, unit_id)

    # ── guards ────────────────────────────────────────────────────────────────
    if not part.serialized:
        raise HTTPException(
            400, "Only serialized products can become assets — a unique serial number is "
                 "what proves the physical item matches inventory.")
    if not unit.serial_number:
        raise HTTPException(400, "This stock unit has no serial number")
    if unit.converted_asset_id:
        raise HTTPException(409, "This unit has already been converted to an asset")
    if unit.status in ("sold", "written_off"):
        raise HTTPException(409, f"This unit is {humanize(unit.status)} and can't be converted")
    if await _is_on_open_order(db, org_id, unit):
        raise HTTPException(
            409, "This product is on an open work order. Close the order or remove the "
                 "product from it before converting.")
    if owner_type == "client" and not client_id:
        raise HTTPException(400, "A customer-owned asset needs client_id")

    # ── create the asset ──────────────────────────────────────────────────────
    ident = unit.serial_number
    tkey = template_key or part.template_key
    device = Device(
        org_id=org_id,
        client_id=client_id if owner_type == "client" else None,
        owner_type=owner_type,
        location_id=unit.location_id,
        asset_status="in_stock" if owner_type == "company" else "in_use",
        purchase_price=float(unit.unit_cost or 0),
        template_key=tkey,
        asset_group_id=asset_group_id or part.asset_group_id,
        brand=brand or part.asset_brand or part.brand,
        model=model or part.asset_model or part.name,
        serial=ident,
        condition=condition,
        custom_data=custom_data or {},
    )
    db.add(device)
    await db.flush()

    # ── inventory effect: a company unit leaves available stock ───────────────
    owner_before = "company"
    if unit.location_id:
        from backend.services import stock_rows, stock_writeoff
        have, _held = await stock_rows.totals(db, part.id, unit.location_id)
        if have >= 1:     # out of the unit's own bin and cost layer, with a movement (audit Q1)
            try:
                await stock_writeoff.write_off(
                    db, part=part, location_id=unit.location_id, qty=1, created_by_id=employee_id,
                    movement_type="convert_to_asset", ref_type="asset", ref_id=device.id,
                    bin_id=unit.bin_id, batch_id=unit.batch_id)
            except HTTPException as e:
                if e.status_code != 409:      # e.g. 403 out of the person's warehouses (SEC-04)
                    raise
                # 409: taken concurrently — never below zero, as before
    unit.status = "converted_to_asset"
    unit.converted_asset_id = device.id
    from backend.services import serial_log
    serial_log.record(db, unit, "converted", ref_type="asset", ref_id=device.id, label="Turned into an asset")

    conv = AssetProductConversion(
        org_id=org_id, direction="product_to_asset", part_id=part.id,
        serialized_item_id=unit.id, device_id=device.id,
        owner_before=owner_before, owner_after=owner_type,
        template_key=tkey, asset_group_id=device.asset_group_id,
        serial_identifier=ident, created_by_id=employee_id,
        metadata_json={
            "product_name": part.name, "sku": part.sku,
            "brand": device.brand, "model": device.model,
            "unit_cost": float(unit.unit_cost or 0), "notes": notes,
        })
    db.add(conv)
    await db.flush()

    # a conversion in the opposite direction closes the loop on an earlier one
    await _link_reversal(db, org_id, conv, ident)
    await db.commit()
    await db.refresh(device)
    await db.refresh(conv)
    return device, conv


async def prefill_asset_to_product(db: AsyncSession, org_id: str, device_id: str) -> dict:
    """Pre-fill the convert-to-product form, and surface likely duplicates so the
    user links an existing product instead of creating a second one."""
    device = await _load_device(db, org_id, device_id)
    name = " ".join(x for x in [device.brand, device.model] if x) or "Converted asset"
    ident = device.serial or device.imei or device.vin or device.hin

    matches = []
    if device.brand or device.model:
        q = select(Part).where(Part.org_id == org_id, Part.active == True)  # noqa: E712
        for p in (await db.execute(q)).scalars().all():
            hay = f"{p.name} {p.brand or ''} {p.asset_brand or ''} {p.asset_model or ''}".lower()
            if device.model and device.model.lower() in hay:
                matches.append({"id": p.id, "name": p.name, "sku": p.sku,
                                "sell_price": p.sell_price, "serialized": p.serialized})
    return {
        "device_id": device.id,
        "product_name": name,
        "template_key": device.template_key,
        "asset_group_id": device.asset_group_id,
        "brand": device.brand, "model": device.model,
        "serial_identifier": ident,
        # the serial must NOT silently become the SKU — the user opts in
        "suggested_sku": None,
        "cost_price": float(device.purchase_price or 0),
        "sell_price": float(device.sale_price or 0),
        "owner_type": device.owner_type,
        "possible_duplicates": matches[:5],
    }


async def _load_device(db: AsyncSession, org_id: str, device_id: str, *, lock: bool = False) -> Device:
    from backend.models import Client
    q = select(Device).where(Device.id == device_id)
    if lock:     # two conversions at once: the second waits, then sees the item is already converted
        q = q.with_for_update().execution_options(populate_existing=True)
    device = (await db.execute(q)).scalar_one_or_none()
    if not device:
        raise HTTPException(404, "Asset not found")
    # tenant check: assets carry org_id; rows not yet backfilled fall back to the owning
    # client's org. A row with neither can't be proven ours, so it is not found.
    owner_org = device.org_id
    if not owner_org and device.client_id:
        owner_org = (await db.execute(select(Client.org_id).where(
            Client.id == device.client_id))).scalar_one_or_none()
    if owner_org != org_id:
        raise HTTPException(404, "Asset not found")
    return device


async def _pay_for_item(db: AsyncSession, current, client_id: str, device_id: str, what: str,
                        price: float, account_id: Optional[str]) -> None:
    """The shop buys a customer's item: the price comes out of a cashbox now, or is added to the
    customer's balance as credit they can spend."""
    from backend.services.ledger import post_contact_ledger
    from backend.services.money import add_to_column, q2
    from backend.services.auth import assert_perm, has_perm
    from backend.services.revenue import BUYBACK_REF
    if not account_id:
        await assert_perm(db, current, "can_make_client_payments")     # as adding credit by hand
        await post_contact_ledger(db, current.org_id, client_id, "buyback", -price, note=f"Bought: {what}",
                                  ref_type=BUYBACK_REF, ref_id=device_id, created_by_id=current.id)
        return
    from backend.models import Account
    from backend.routers.cash import assert_account_action, post_transaction
    from backend.services import refunds
    from backend.services.currency import group_amount
    await assert_perm(db, current, "can_create_expenses")
    acc = (await db.execute(select(Account).where(
        Account.id == account_id, Account.org_id == current.org_id))).scalar_one_or_none()
    if acc is None:
        raise HTTPException(404, "Cashbox not found")
    assert_account_action(acc, "expense")
    try:
        await refunds.require_drawer(db, current.org_id, acc, None)
    except HTTPException as e:
        raise HTTPException(e.status_code, "Open the cash drawer first, then pay for the item.")
    await add_to_column(db, acc, "balance", 0)       # locks the cashbox, so the check below holds
    if q2(float(acc.balance or 0) - price) < 0 and not await has_perm(db, current, "can_manage_accounts"):
        raise HTTPException(409, f"“{acc.name}” holds only {group_amount(float(acc.balance or 0))}; "
                                 f"paying {group_amount(price)} would take it below zero. "
                                 "Add funds first, or ask someone who manages the accounts.")
    await post_transaction(db, current.org_id, acc.id, "expense", -price, comment=f"Bought: {what}",
                           ref_type=BUYBACK_REF, ref_id=device_id, employee_id=current.id)


async def assert_not_on_open_job(db: AsyncSession, org_id: str, device_id: str) -> None:
    """409 while an open job (as its item, or one of several) still has this item. Selling it on or
    writing it off waits for the job to close (as Orderry)."""
    open_order = (await db.execute(select(Order).where(
        Order.org_id == org_id,
        (Order.device_id == device_id) | Order.id.in_(
            select(OrderItem.order_id).where(OrderItem.asset_id == device_id)),
        Order.archived == False))).scalars().all()  # noqa: E712
    for o in open_order:
        terminal = (await db.execute(select(OrderStatus.is_terminal).where(
            OrderStatus.org_id == org_id, OrderStatus.key == o.status))).scalars().first()
        if not terminal:
            raise HTTPException(
                409, f"This asset is on open work order {o.order_number}. Close it first.")


async def _left_with_customer(db: AsyncSession, org_id: str, ident: str, actor_id: Optional[str]) -> None:
    """A unit the shop fitted or sold on a job stays "on the job" after the job closes, which reads as
    still in stock. The shop is buying that very item back, so the old unit is history: sold."""
    from backend.services import serial_log
    from backend.services.serial_intake import matches
    for u in (await db.execute(select(SerializedItem).join(Order, Order.id == SerializedItem.order_id).where(
            SerializedItem.org_id == org_id, SerializedItem.status == "allocated_to_order",
            matches(SerializedItem.serial_number, ident),
            Order.closed_at.isnot(None)))).scalars().all():
        u.status = "sold"          # keeps its order_id: the job no longer has it to give back
        serial_log.record(db, u, "sold", ref_type="order", ref_id=u.order_id,
                          label="Left with the customer, then bought back", actor_id=actor_id)
    await db.flush()


async def asset_to_product(db: AsyncSession, current, *,
                           device_id: str, part_id: Optional[str] = None,
                           name: Optional[str] = None, sku: Optional[str] = None,
                           category: Optional[str] = None,
                           cost_price: Optional[float] = None, sell_price: float = 0,
                           create_stock_unit: bool = False,
                           location_id: Optional[str] = None,
                           notes: Optional[str] = None,
                           pay_account_id: Optional[str] = None) -> tuple[Part, AssetProductConversion]:
    """Turn an item into a product. A customer's own item is bought from them first (as Orderry: the
    customer is the supplier, at a price): the price is required, it is paid from a cashbox or added
    to their balance, the item becomes the shop's, and it always lands in stock."""
    org_id, employee_id = current.org_id, current.id
    device = await _load_device(db, org_id, device_id, lock=True)
    if device.converted_to_part_id:
        raise HTTPException(409, "This asset has already been converted to a product")
    if device.asset_status == "written_off":
        raise HTTPException(409, "This item was written off, so it can't become a product.")
    seller_id = device.client_id if (device.owner_type or "client") != "company" else None
    if seller_id:
        if cost_price is None:
            raise HTTPException(422, "This item belongs to a customer. Enter the price the shop pays them for it "
                                     "(0 if they gave it away).")
        create_stock_unit = True
    elif pay_account_id:
        raise HTTPException(422, "The shop already owns this item, so there's nobody to pay for it.")

    # the asset is being serviced: don't sell it out from under the job
    await assert_not_on_open_job(db, org_id, device.id)

    ident = device.serial or device.imei or device.vin or device.hin
    if seller_id and not ident:
        raise HTTPException(422, "Give this item a serial number first, so it can be sold as one unit.")
    owner_before = device.owner_type or "client"

    # Build 117: snapshot the asset's complete service history into the conversion's audit
    # trail so nothing is lost when it becomes a product. The device row itself is kept
    # (converted_to_part_id links them), so the orders/notes/attachments remain reachable;
    # this snapshot records what existed at conversion time for a self-documenting trail.
    hist_orders = (await db.execute(select(Order).where(
        Order.org_id == org_id, Order.device_id == device.id))).scalars().all()
    history_snapshot = {
        "work_orders": [{"id": o.id, "order_number": o.order_number, "status": o.status}
                        for o in hist_orders],
        "work_order_count": len(hist_orders),
        "owner_client_id": device.client_id,
        "serial": device.serial, "imei": device.imei,
        "vin": device.vin, "hin": device.hin,
        "purchase_price": float(device.purchase_price or 0),
        "device_notes": getattr(device, "notes", None),
    }

    # what the shop pays the customer is the cost, 0 included; its own item falls back to its price
    cost = float(cost_price) if seller_id else float(cost_price or device.purchase_price or 0)

    # link an existing product (dedupe) or create a new one
    if part_id:
        part = (await db.execute(select(Part).where(
            Part.id == part_id, Part.org_id == org_id))).scalar_one_or_none()
        if not part:
            raise HTTPException(404, "Product to link not found")
        created = False
    else:
        part = Part(
            org_id=org_id,
            name=name or " ".join(x for x in [device.brand, device.model] if x) or "Converted asset",
            sku=sku,                      # never auto-filled from the serial
            brand=device.brand,
            category=category,
            cost_price=cost,
            sell_price=sell_price or float(device.sale_price or 0),
            serialized=True,              # it has a unique identity
            template_key=device.template_key,
            asset_group_id=device.asset_group_id,
            asset_brand=device.brand,
            asset_model=device.model,
            compatibility_json={"from_asset": device.id},
        )
        db.add(part)
        await db.flush()
        created = True

    # optionally bring it into stock as a serialized unit (company-owned inventory)
    unit = None
    if create_stock_unit and ident:
        loc = location_id or device.location_id
        if not loc and seller_id:
            from backend.models import Location
            loc = (await db.execute(select(Location.id).where(Location.org_id == org_id)
                                    .order_by(Location.id).limit(1))).scalar_one_or_none()
        unit_cost = cost
        if seller_id:
            await _left_with_customer(db, org_id, ident, employee_id)
        if loc:
            # Audit INV-07: received like any stock — a movement naming the asset, a cost layer at the
            # unit's cost and the serial unit on that layer — through the one stock-inflow engine.
            from backend.services import stock_posting
            out: dict = {}
            await stock_posting.apply_receipt_line(
                db, org_id=org_id, part=part, location_id=loc, qty=1, unit_cost=unit_cost,
                created_by_id=employee_id, ref_type="asset", ref_id=device.id, serials=[ident],
                cost_known=True, out=out)
            await db.flush()
            unit = (await db.execute(select(SerializedItem).where(
                SerializedItem.batch_id == out["batch"].id))).scalar_one()
        else:     # nowhere to put it: the unit is recorded, with no stock to go with it (as before)
            unit = SerializedItem(org_id=org_id, part_id=part.id, serial_number=ident,
                                  unit_cost=unit_cost, status="in_stock")
            db.add(unit)
            await db.flush()
            from backend.services import serial_log
            serial_log.record(db, unit, "received", ref_type="asset", ref_id=device.id, label="From an asset")

    if seller_id:
        from backend.models import AssetMovement
        if cost > 0:
            await _pay_for_item(db, current, seller_id, device.id, part.name, cost, pay_account_id)
        device.owner_type, device.client_id, device.purchase_price = "company", None, cost
        db.add(AssetMovement(org_id=org_id, asset_id=device.id, event_type="transfer", from_zone="Customer",
                             to_zone="Company", note="Bought from the customer", created_by_id=employee_id))
    device.converted_to_part_id = part.id
    device.asset_status = "for_sale" if create_stock_unit else device.asset_status

    conv = AssetProductConversion(
        org_id=org_id, direction="asset_to_product", part_id=part.id,
        serialized_item_id=unit.id if unit else None, device_id=device.id,
        owner_before=owner_before, owner_after="company",
        template_key=device.template_key, asset_group_id=device.asset_group_id,
        serial_identifier=ident, created_by_id=employee_id,
        metadata_json={
            "product_name": part.name, "linked_existing": not created,
            "stock_unit_created": bool(unit), "notes": notes,
            **({"bought_from": seller_id, "purchase_price": cost, "paid_from": pay_account_id if cost > 0 else None}
               if seller_id else {}),
            "history": history_snapshot,          # Build 117: full service history preserved
        })
    db.add(conv)
    await db.flush()
    await _link_reversal(db, org_id, conv, ident)
    await db.commit()
    await db.refresh(part)
    await db.refresh(conv)
    return part, conv


async def _link_reversal(db: AsyncSession, org_id: str, conv: AssetProductConversion,
                         ident: Optional[str]) -> None:
    """If an earlier conversion in the opposite direction exists for the same serial,
    mark it reversed and point the two documents at each other. Neither document is
    deleted — the pair *is* the audit trail."""
    if not ident:
        return
    opposite = ("asset_to_product" if conv.direction == "product_to_asset"
                else "product_to_asset")
    prior = (await db.execute(select(AssetProductConversion).where(
        AssetProductConversion.org_id == org_id,
        AssetProductConversion.direction == opposite,
        AssetProductConversion.serial_identifier == ident,
        AssetProductConversion.status == "completed",
        AssetProductConversion.id != conv.id)
        .order_by(AssetProductConversion.created_at.desc()))).scalars().first()
    if prior:
        prior.status = "reversed"
        prior.reversed_by_id = conv.id
        md = dict(conv.metadata_json or {})
        md["reverses"] = prior.id
        conv.metadata_json = md


def serialize(c: AssetProductConversion) -> dict:
    return {
        "id": c.id, "direction": c.direction, "part_id": c.part_id,
        "serialized_item_id": c.serialized_item_id, "device_id": c.device_id,
        "owner_before": c.owner_before, "owner_after": c.owner_after,
        "template_key": c.template_key, "asset_group_id": c.asset_group_id,
        "serial_identifier": c.serial_identifier, "status": c.status,
        "reversed_by_id": c.reversed_by_id, "created_by_id": c.created_by_id,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "metadata": c.metadata_json or {},
    }


async def _atomic_add(db, obj, attr, delta, *, round_to=None):
    from backend.services.money import add_to_column
    return await add_to_column(db, obj, attr, delta, round_to=round_to)
