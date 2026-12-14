"""Reading an uploaded spreadsheet walks a bounded number of rows, keeps only the filled ones, and
runs off the event loop.

An .xlsx stores only rows with something in them; openpyxl fills every missing row in between, and
the importer used to walk and keep all of them. A 5 KB file with one cell on row 1,048,576 took
tens of seconds of CPU on the event loop (every shop waited); a CSV of blank lines did the same.
Files are built here, in code: nothing binary is committed.
"""
import asyncio
import io
import threading
import time
import zipfile

import openpyxl
import pytest
from fastapi import HTTPException

from backend.core import spreadsheet
from backend.services import import_cells

pytestmark = pytest.mark.asyncio

_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def _xlsx_xml(rows_xml: str, dim: str = "A1:A1") -> bytes:
    """A minimal .xlsx whose one sheet is exactly ``rows_xml`` (rows Excel left out stay out)."""
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-'
            'officedocument.spreadsheetml.worksheet+xml"/></Types>'),
        "_rels/.rels": (f'<?xml version="1.0"?><Relationships xmlns="{_PKG}"><Relationship Id="rId1" '
                        f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        "xl/workbook.xml": (f'<?xml version="1.0"?><workbook xmlns="{_NS}" xmlns:r="{_REL}"><sheets>'
                            '<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>'),
        "xl/_rels/workbook.xml.rels": (f'<?xml version="1.0"?><Relationships xmlns="{_PKG}"><Relationship '
                                       f'Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
                                       '</Relationships>'),
        "xl/worksheets/sheet1.xml": (f'<?xml version="1.0"?><worksheet xmlns="{_NS}"><dimension ref="{dim}"/>'
                                     f'<sheetData>{rows_xml}</sheetData></worksheet>'),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    return buf.getvalue()


def _cell(ref: str, text: str) -> str:
    return f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>'


def _row(n: int, *cells: str) -> str:
    return f'<row r="{n}">{"".join(cells)}</row>'


def _formatted_blank_rows(start: int, stop: int) -> str:
    """Rows that are in the file but empty (styled cells): what trailing formatting leaves."""
    return "".join(f'<row r="{i}"><c r="A{i}" s="0"/><c r="D{i}" s="0"/></row>' for i in range(start, stop))


def _far_cell(row: int = spreadsheet.EXCEL_MAX_ROWS, dim: str = "A1:A2") -> bytes:
    return _xlsx_xml(_row(1, _cell("A1", "Name")) + _row(row, _cell(f"A{row}", "x")), dim=dim)


def _refused(raw: bytes, name: str, budget: float = 5.0) -> str:
    t = time.monotonic()
    with pytest.raises(HTTPException) as e:
        import_cells.read_sheet(raw, name)
    assert time.monotonic() - t < budget
    assert e.value.status_code == 413
    return e.value.detail


# ── Hostile files are refused, fast ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("dim", ["A1:A2", "A1:XFD1048576", None])
async def test_one_cell_on_a_far_row_is_refused_quickly(dim):
    raw = _far_cell(dim=dim or "")
    assert len(raw) < 2000
    assert "row 1,048,576" in _refused(raw, "x.xlsx")


async def test_a_dimension_tag_claiming_more_rows_than_excel_has_is_not_walked():
    raw = _xlsx_xml(_row(1, _cell("A1", "Name")) + _row(2, _cell("A2", "Widget")), dim="A1:A99999999")
    t = time.monotonic()
    headers, rows, numbers = import_cells.read_sheet(raw, "x.xlsx")
    assert time.monotonic() - t < 5.0
    assert (headers, rows, numbers) == (["Name"], [["Widget"]], [2])


async def test_a_csv_of_blank_lines_is_refused_quickly():
    raw = b"Name\n" + b"\n" * (spreadsheet.MAX_ROWS_READ + 10) + b"x\n"
    assert "counting empty" in _refused(raw, "x.csv")


async def test_a_csv_with_data_past_the_row_limit_is_refused():
    raw = b"Name\n" + b",\n" * spreadsheet.MAX_SHEET_ROWS + b"x\n"
    assert f"row {spreadsheet.MAX_SHEET_ROWS + 2:,}" in _refused(raw, "x.csv")


async def test_too_many_rows_in_the_file_counting_formatted_ones_is_refused(monkeypatch):
    # The real limit is 200,000 rows (about a second to parse); a smaller one checks the same rule
    # without making the suite parse that many rows under coverage tracing.
    monkeypatch.setattr(spreadsheet, "MAX_SHEET_ROWS", 1_000)
    monkeypatch.setattr(spreadsheet, "MAX_ROWS_READ", 2_000)
    raw = _xlsx_xml(_row(1, _cell("A1", "Name")) + _formatted_blank_rows(2, spreadsheet.MAX_ROWS_READ + 5))
    assert "more than 2,000 rows, counting empty" in _refused(raw, "x.xlsx")


# ── Normal files still read, with the right sheet row numbers ──────────────────────────────────
async def test_blank_rows_and_trailing_formatting_are_fine(monkeypatch):
    monkeypatch.setattr(spreadsheet, "MAX_SHEET_ROWS", 5_000)       # same rule, smaller file
    monkeypatch.setattr(spreadsheet, "MAX_ROWS_READ", 10_000)
    rows = (_row(1, _cell("A1", "Name"), _cell("B1", "SKU"))
            + _row(2, _cell("A2", "Widget"))
            + _formatted_blank_rows(3, 5)
            + _row(5, _cell("B5", "S-5"))
            + _row(spreadsheet.MAX_SHEET_ROWS, _cell(f"A{spreadsheet.MAX_SHEET_ROWS}", "Last"))
            + _formatted_blank_rows(spreadsheet.MAX_SHEET_ROWS + 1, spreadsheet.MAX_SHEET_ROWS + 3_000))
    headers, data, numbers = import_cells.read_sheet(_xlsx_xml(rows, dim="A1:D8000"), "x.xlsx")
    assert headers == ["Name", "SKU"]
    assert data == [["Widget", ""], ["", "S-5"], ["Last", ""]]
    assert numbers == [2, 5, spreadsheet.MAX_SHEET_ROWS]


async def test_trailing_formatting_past_excels_last_row_in_an_openpyxl_file():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Name", "Qty"])
    ws.append(["A", 1])
    ws.append([])
    ws.append(["B", 2])
    ws["C60000"].number_format = "0.00"            # formatting far below the data
    buf = io.BytesIO()
    wb.save(buf)
    headers, data, numbers = import_cells.read_sheet(buf.getvalue(), "x.xlsx")
    assert headers == ["Name", "Qty"] and data == [["A", "1"], ["B", "2"]] and numbers == [2, 4]


async def test_csv_blank_lines_keep_row_numbers_and_trailing_separators_are_fine():
    raw = b"Name,Qty\n\nA,1\n,,\nB,2\n" + b",,\n" * 5000
    headers, data, numbers = import_cells.read_sheet(raw, "x.csv")
    assert headers == ["Name", "Qty"] and data == [["A", "1"], ["B", "2"]] and numbers == [3, 5]


async def test_the_filled_row_limit_still_applies():
    raw = ("Name\n" + "".join(f"P{i}\n" for i in range(spreadsheet.MAX_IMPORT_ROWS + 1))).encode()
    assert "Too many rows (10,001)" in _refused(raw, "x.csv")
    ok = ("Name\n" + "".join(f"P{i}\n" for i in range(spreadsheet.MAX_IMPORT_ROWS))).encode()
    assert len(import_cells.read_sheet(ok, "x.csv")[1]) == spreadsheet.MAX_IMPORT_ROWS


# ── Through the routes ─────────────────────────────────────────────────────────────────────────
async def test_the_import_centre_refuses_a_hostile_file(client, tenant):
    t = time.monotonic()
    r = await client.post("/api/imports/parse", headers=tenant, params={"kind": "products"},
                          files={"file": ("x.xlsx", _far_cell(), "application/octet-stream")})
    assert r.status_code == 413 and "row 1,048,576" in r.json()["detail"]
    assert time.monotonic() - t < 10.0


async def test_the_product_import_refuses_a_hostile_file_and_still_imports(client, tenant):
    t = time.monotonic()
    r = await client.post("/api/catalog/products/import", headers=tenant,
                          files={"file": ("x.xlsx", _far_cell(dim="A1:XFD2"), "application/octet-stream")})
    assert r.status_code == 413 and "row 1,048,576" in r.json()["detail"]
    assert time.monotonic() - t < 10.0
    rows = (_row(1, _cell("A1", "Name"), _cell("B1", "SKU")) + _row(2, _cell("A2", "Bounded widget"))
            + _row(4, _cell("A4", "Second"), _cell("B4", "SKU-4")) + _row(6, _cell("B6", "orphan")))
    r = await client.post("/api/catalog/products/import", headers=tenant,
                          files={"file": ("p.xlsx", _xlsx_xml(rows), "application/octet-stream")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2 and body["errors"] == [{"row": 6, "message": "Name is empty"}]


@pytest.mark.parametrize("path,body", [
    ("/api/directories/{id}/import", "csv"),
    ("/api/settings/asset-directory/import", "csv"),
])
async def test_pasted_csv_with_too_many_lines_is_refused(client, tenant, path, body):
    text = "value\n" + "\n" * (spreadsheet.MAX_ROWS_READ + 1)
    if "{id}" in path:
        d = await client.post("/api/directories", headers=tenant, json={"name": "Colours", "key": "colours"})
        assert d.status_code in (200, 201), d.text
        path = path.format(id=d.json()["id"])
        payload = {"csv": text}
    else:
        payload = {"template_key": "phone", "csv": "brand\n" + text}
    r = await client.post(path, headers=tenant, json=payload)
    assert r.status_code == 413 and "counting empty" in r.json()["detail"]


# ── Off the event loop, a few at a time ────────────────────────────────────────────────────────
async def test_other_requests_are_answered_while_a_file_is_parsing(client, tenant, monkeypatch):
    from backend.routers import imports
    started, release = threading.Event(), threading.Event()
    real = imports.read_sheet_ex

    def slow_parse(raw, name):
        started.set()
        release.wait(10)               # a long parse (on the event loop, this would freeze it)
        return real(raw, name)

    monkeypatch.setattr(imports, "read_sheet_ex", slow_parse)
    data = ("Name\n" + "".join(f"P{i}\n" for i in range(5000))).encode()
    parsing = asyncio.create_task(client.post(
        "/api/imports/parse", headers=tenant, params={"kind": "products"},
        files={"file": ("big.csv", data, "text/csv")}))
    for _ in range(200):
        if started.is_set():
            break
        await asyncio.sleep(0.01)
    assert started.is_set()
    t = time.monotonic()
    other = await asyncio.wait_for(client.get("/api/auth/me", headers=tenant), 5)
    assert other.status_code == 200 and time.monotonic() - t < 5.0
    assert not parsing.done()
    release.set()
    r = await asyncio.wait_for(parsing, 10)
    assert r.status_code == 200 and r.json()["total"] == 5000


async def test_parses_run_a_few_at_a_time():
    running, peak, lock = 0, 0, threading.Lock()
    gate = threading.Event()

    def parse(_):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        gate.wait(5)
        with lock:
            running -= 1
        return True

    jobs = [asyncio.ensure_future(spreadsheet.parse_off_loop(parse, i)) for i in range(spreadsheet.PARSE_WORKERS + 3)]
    await asyncio.sleep(0.3)
    assert running == spreadsheet.PARSE_WORKERS
    gate.set()
    assert all(await asyncio.gather(*jobs))
    assert peak == spreadsheet.PARSE_WORKERS
