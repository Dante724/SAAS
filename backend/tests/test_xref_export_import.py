"""Cross-references in product export/import: a Cross-references column (last, so old files still
import), replace semantics on import (the cell is the whole set), blank = leave alone, per-entry
warnings that don't block the row's other fields, the CSV-injection guard kept, and the org toggle
dark = the column and wording vanish from both ends."""
import io

import openpyxl
import pytest
from sqlalchemy import select

from backend.models import AuditLog

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _mk(client, h, name, **extra):
    r = await client.post("/api/catalog/products", json={"name": name, **extra}, headers=h)
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def _rows(body):
    ws = openpyxl.load_workbook(io.BytesIO(body)).active
    return [[c.value for c in row] for row in ws.iter_rows()]


def _xlsx(rows):
    wb = openpyxl.Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def _import(client, h, rows):
    return await client.post("/api/catalog/products/import", headers=h,
                             files={"file": ("p.xlsx", _xlsx(rows), MIME)})


async def _get(client, h, pid):
    return (await client.get(f"/api/catalog/products/{pid}", headers=h)).json()["product"]


async def test_export_appends_cross_references_column(client, tenant):
    await _mk(client, tenant, "Brake pad", cross_refs=["0123-ABC", "OEM.9"])
    r = await client.get("/api/catalog/products/export", headers=tenant)
    rows = _rows(r.content)
    assert rows[0][-1] == "Cross-references"       # last column, so old files without it still import
    assert rows[1][-1] == "0123-ABC; OEM.9"


async def test_export_keeps_csv_injection_guard(client, tenant):
    await _mk(client, tenant, "Evil part", cross_refs=["=cmd|' /C calc'!A1"])
    r = await client.get("/api/catalog/products/export", headers=tenant)
    cell = _rows(r.content)[1][-1]
    assert cell.startswith("'"), f"a leading = must be neutralized, got {cell!r}"


async def test_import_replace_and_blank_skip(client, tenant):
    pid = await _mk(client, tenant, "P1", cross_refs=["OLD-1"])
    r = await _import(client, tenant, [["Name", "Cross-references"], ["P1", "NEW-1; NEW-2"]])
    assert r.status_code == 200, r.text
    assert set((await _get(client, tenant, pid))["cross_refs"]) == {"NEW-1", "NEW-2"}   # replaced
    # a blank cell leaves the existing set alone
    await _import(client, tenant, [["Name", "Cross-references"], ["P1", ""]])
    assert set((await _get(client, tenant, pid))["cross_refs"]) == {"NEW-1", "NEW-2"}


async def test_import_without_column_leaves_refs_untouched(client, tenant):
    pid = await _mk(client, tenant, "P2", cross_refs=["KEEP-1"])
    await _import(client, tenant, [["Name", "SKU"], ["P2", "SKU-P2"]])      # no Cross-references column
    assert (await _get(client, tenant, pid))["cross_refs"] == ["KEEP-1"]


async def test_import_invalid_entry_warns_but_row_imports(client, tenant):
    pid = await _mk(client, tenant, "P3")
    r = await _import(client, tenant, [["Name", "Cross-references"], ["P3", "ok1; ab; ok2"]])
    assert r.status_code == 200, r.text
    body = r.json()
    assert set((await _get(client, tenant, pid))["cross_refs"]) == {"ok1", "ok2"}   # bad entry dropped
    assert any("ab" in w.get("message", "") for w in body.get("warnings", [])), body


async def test_import_audit_per_changed_product(client, tenant, db):
    pid = await _mk(client, tenant, "P4")
    await _import(client, tenant, [["Name", "Cross-references"], ["P4", "IMP-1"]])
    rows = (await db.execute(select(AuditLog).where(
        AuditLog.action == "product.cross_refs.updated", AuditLog.entity_id == pid))).scalars().all()
    assert rows, "import must audit a product whose cross-refs changed"


async def test_toggle_off_drops_export_column(client, tenant):
    await _mk(client, tenant, "P5", cross_refs=["X-1"])
    await client.put("/api/staff/inventory-settings", json={"enable_cross_refs": False}, headers=tenant)
    rows = _rows((await client.get("/api/catalog/products/export", headers=tenant)).content)
    assert "Cross-references" not in rows[0], "no cross-ref wording in the export header when off"
