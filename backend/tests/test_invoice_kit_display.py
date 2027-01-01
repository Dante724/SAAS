"""An invoice's own kit choice: as set on the job (the default), or every item on its own line."""
import re

import pytest
from sqlalchemy import select

from backend.models import Invoice
from backend.services.permissions import new_role_permissions
from backend.tests import kit_helpers as k
from backend.tests.test_batch4_perms import _me, _staff

KIT, ITEMS = {"Screen Replacement"}, {"Screen", "Fitting"}


async def _job(client, h, mode="one_line", billed=True):
    location = await k.loc(client, h)
    screen = await k.part(client, h, location, "Screen", 90, 40)
    fitting = await k.service(client, h, "Fitting", 60)
    kit = await k.kit(client, h, [{"ref_type": "product", "ref_id": screen, "qty": 1},
                                  {"ref_type": "service", "ref_id": fitting, "qty": 1}], print_mode=mode)
    oid, cid = await k.job(client, h, location)
    await k.add_kit(client, h, oid, kit["id"])
    return oid, cid, await k.invoice(client, h, oid, cid) if billed else None


async def _patch(client, h, iid, **body):
    return await client.patch(f"/api/finance/invoices/{iid}", headers=h, json=body)


def _names(lines):
    return {ln["description"].split(" (")[0] for ln in lines}


@pytest.mark.asyncio
async def test_the_choice_changes_every_copy_but_never_the_amounts(client, tenant, db):
    from backend.services.invoicing import build_invoice_pdf, display_lines
    oid, _cid, iid = await _job(client, tenant)
    before = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()
    assert (before["bundle_display"], before["has_folded_kits"], _names(before["lines"])) == ("grouped", True, KIT)
    after = (await _patch(client, tenant, iid, bundle_display="ungrouped")).json()
    assert (after["bundle_display"], after["has_folded_kits"], _names(after["lines"])) == ("ungrouped", True, ITEMS)
    assert [after[f] for f in ("subtotal", "tax", "total", "balance_due")] == \
        [before[f] for f in ("subtotal", "tax", "total", "balance_due")]
    assert sum(ln["total"] for ln in after["lines"]) == sum(ln["total"] for ln in before["lines"])
    inv = (await db.execute(select(Invoice).where(Invoice.id == iid))).scalar_one()
    assert _names(await display_lines(db, inv)) == ITEMS
    assert (await build_invoice_pdf(db, inv, org_name="Shop"))[:4] == b"%PDF"
    assert {ln["bundle_print_mode"] for ln in await k.lines(client, tenant, oid)} == {"one_line"}   # the job is untouched
    back = (await _patch(client, tenant, iid, bundle_display="grouped")).json()
    assert _names(back["lines"]) == KIT


@pytest.mark.asyncio
async def test_no_choice_when_the_kit_already_prints_item_by_item(client, tenant):
    _oid, _cid, iid = await _job(client, tenant, mode="itemized")
    inv = (await client.get(f"/api/finance/invoices/{iid}", headers=tenant)).json()
    assert inv["has_folded_kits"] is False and _names(inv["lines"]) == ITEMS


@pytest.mark.asyncio
async def test_simplified_and_one_line_stay_as_they_are(client, tenant):
    _oid, _cid, iid = await _job(client, tenant)
    await _patch(client, tenant, iid, bundle_display="ungrouped")
    for mode in ("simplified", "one_line"):
        inv = (await _patch(client, tenant, iid, display_mode=mode)).json()
        assert len(inv["lines"]) == 1 and inv["bundle_display"] == "ungrouped"


@pytest.mark.asyncio
async def test_only_roles_that_may_change_kit_printing(client, tenant, db):
    oid, cid, iid = await _job(client, tenant)
    org = (await _me(client, tenant))["org_id"]
    rights = {"can_edit_invoices": True, "can_edit_issued_invoices": True, "can_create_invoices": True, "can_view_finance": True}
    no, _, _ = await _staff(client, db, org, "no@x.co", perms=new_role_permissions("Manager", {**rights, "can_change_kit_print": False}))
    yes, _, _ = await _staff(client, db, org, "yes@x.co", perms=new_role_permissions("Manager", {**rights, "can_change_kit_print": True}))
    assert (await _patch(client, no, iid, bundle_display="ungrouped")).status_code == 403
    assert (await _patch(client, no, iid, display_mode="simplified")).status_code == 200     # what they could do before
    assert (await _patch(client, no, iid, bundle_display="grouped")).status_code == 200      # no change asked for
    made = await client.post("/api/finance/invoices", headers=no, json={
        "client_id": cid, "bundle_display": "ungrouped", "lines": [{"kind": "custom", "description": "x", "qty": 1, "unit_price": 1}]})
    assert made.status_code == 403
    assert (await _patch(client, yes, iid, bundle_display="ungrouped")).status_code == 200
    assert (await _patch(client, yes, iid, bundle_display="sideways")).status_code == 422


@pytest.mark.asyncio
async def test_another_shop_cannot_reach_it(client, tenant):
    _oid, _cid, iid = await _job(client, tenant)
    r = await client.post("/api/auth/register", json={"org_name": "Other", "name": "O", "email": "kd@y.co", "password": "Pw-1234567890"})
    other = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert (await _patch(client, other, iid, bundle_display="ungrouped")).status_code == 404


def _amount(text):
    return float(re.sub(r"[^0-9.]", "", text))


async def _printed(db, monkeypatch, iid, **how):
    """(line amounts, the subtotal) on the invoice's PDF."""
    from backend.services import invoicing, printing
    seen = {}
    monkeypatch.setattr(printing, "render_document", lambda **kw: seen.update(kw) or b"%PDF")
    inv = (await db.execute(select(Invoice).where(Invoice.id == iid).execution_options(populate_existing=True))).scalar_one()
    await invoicing.build_invoice_pdf(db, inv, org_name="Shop", **how)
    return [_amount(r[3]) for r in seen["rows"]], float(inv.subtotal)


@pytest.mark.asyncio
@pytest.mark.parametrize("rates", [(10, 10), (10, 20)])
async def test_printed_lines_leave_out_the_tax_either_way(client, tenant, db, monkeypatch, rates):
    oid, cid, _ = await _job(client, tenant, billed=False)
    for ln, rate in zip(await k.lines(client, tenant, oid), rates):
        r = await client.patch(f"/api/orders/{oid}/lines/{ln['id']}", headers=tenant, json={"tax_rate": rate, "tax_mode": "imposed"})
        assert r.status_code == 200, r.text
    iid = await k.invoice(client, tenant, oid, cid)
    for choice, count in (("grouped", 1), ("ungrouped", 2)):
        await _patch(client, tenant, iid, bundle_display=choice)
        amounts, subtotal = await _printed(db, monkeypatch, iid)
        assert len(amounts) == count and sum(amounts) == subtotal == 150
    for mode in ("simplified", "one_line"):
        await _patch(client, tenant, iid, display_mode=mode)
        amounts, subtotal = await _printed(db, monkeypatch, iid, itemised=True)
        assert len(amounts) == 2 and sum(amounts) == subtotal


@pytest.mark.asyncio
async def test_a_free_item_stays_free_on_the_e_invoice(client, tenant, db):
    from backend.services.einvoice import build_ubl
    oid, cid, _ = await _job(client, tenant, billed=False)
    fitting = next(ln for ln in await k.lines(client, tenant, oid) if "Fitting" in ln["description"])
    r = await client.patch(f"/api/orders/{oid}/lines/{fitting['id']}", headers=tenant, json={"discount": 100, "discount_type": "pct"})
    assert r.status_code == 200, r.text
    iid = await k.invoice(client, tenant, oid, cid)
    await _patch(client, tenant, iid, bundle_display="ungrouped")
    inv = (await db.execute(select(Invoice).where(Invoice.id == iid).execution_options(populate_existing=True))).scalar_one()
    doc, *lines = map(float, re.findall(r"<cbc:LineExtensionAmount[^>]*>([0-9.]+)", await build_ubl(db, inv.org_id, inv)))
    assert sorted(lines) == [0, 90] and doc == 90
