"""Spreadsheet export/import hygiene (CSV/XLSX formula injection, CWE-1236).

Client names, notes, product names and directory values are typed by staff — and, through the
portal and booking widget, by customers. Exported verbatim, a cell like `=HYPERLINK(...)` or
`@SUM(...)` runs as a formula when the accountant opens the file (openpyxl even stores a string
starting with "=" as a real formula). `safe_cell` neutralises such text with a leading
apostrophe; `unguard_cell` strips it again on import so exports round-trip.
"""
import re

_TRIGGERS = ("=", "+", "-", "@", "\t", "\r", "\n")
# Phone numbers and signed amounts ("+91 98200 11223", "-12.50") start with a trigger but
# can't call a function, so they're left readable.
_PLAIN_NUMBER = re.compile(r"[+-]?[\d\s().,-]+")


def safe_cell(v):
    if not isinstance(v, str) or not v or not v.startswith(_TRIGGERS):
        return v
    if _PLAIN_NUMBER.fullmatch(v):
        return v
    return "'" + v


def safe_row(row):
    return [safe_cell(v) for v in row]


def unguard_cell(v):
    if isinstance(v, str) and len(v) > 1 and v[0] == "'" and v[1:].startswith(_TRIGGERS):
        return v[1:]
    return v


# ── Import limits (audit L4) ──────────────────────────────────────────────────
# Every importer does per-row queries, so an unbounded file pinned a worker for minutes, and
# an .xlsx is a zip: a few hundred KB can inflate to gigabytes inside openpyxl.
MAX_IMPORT_ROWS = 10_000
MAX_XLSX_BYTES = 5 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED = 50 * 1024 * 1024


# Rows a file may make us walk, blank ones included (audit L4 again). An .xlsx stores only the
# rows that have something in them, and openpyxl fills every row missing in between, so a 5 KB
# file with one cell on row 1,048,576 made the importer walk (and keep) a million empty rows on
# the event loop. Data must sit in the first MAX_SHEET_ROWS rows; at most MAX_ROWS_READ rows that
# are really in the file (empty or formatted ones too) are read; rows missing from an .xlsx are
# skipped without being counted, and the walk never goes past Excel's own last row.
MAX_SHEET_ROWS = 100_000
MAX_ROWS_READ = 2 * MAX_SHEET_ROWS
EXCEL_MAX_ROWS = 1_048_576
PARSE_WORKERS = 2          # spreadsheets parsed at once, off the event loop (parse_off_loop)


def too_many_rows(n: int) -> str:
    return f"Too many rows ({n:,}); import at most {MAX_IMPORT_ROWS:,} at a time"


def data_too_far_down(n: int) -> str:
    return (f"The sheet has data on row {n:,}; imports read the first {MAX_SHEET_ROWS:,} rows. "
            "Delete the empty rows above it and try again")


def too_many_empty_rows() -> str:
    return (f"The file has more than {MAX_ROWS_READ:,} rows, counting empty or formatted ones. "
            "Delete the empty rows below your data and try again")


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def data_rows(rows):
    """(sheet row number, row) for each row with a value in it, refusing (413) a file whose data
    goes past MAX_SHEET_ROWS, that has more than MAX_IMPORT_ROWS filled rows after the first, or
    that makes us read more than MAX_ROWS_READ rows. Blank rows are dropped, never kept.

    ``rows`` is a csv.reader or an xlsx sheet's ``iter_rows(values_only=True, max_col=...,
    max_row=EXCEL_MAX_ROWS)`` (see xlsx_data_rows). openpyxl yields one shared empty tuple for every
    row missing from the file; those are skipped at no cost and don't count as read."""
    from fastapi import HTTPException
    read = filled = 0
    gap = None
    for n, row in enumerate(rows, 1):
        if row is gap:
            continue
        read += 1
        if read > MAX_ROWS_READ:
            raise HTTPException(413, too_many_empty_rows())
        if all(_blank(v) for v in row):
            gap = row
            continue
        if n > MAX_SHEET_ROWS:
            raise HTTPException(413, data_too_far_down(n))
        filled += 1
        if filled > MAX_IMPORT_ROWS + 1:
            raise HTTPException(413, too_many_rows(filled - 1))
        yield n, row


def xlsx_data_rows(ws, max_col: int):
    """data_rows for an openpyxl read-only sheet: values only, at most ``max_col`` columns, and never
    past Excel's last row whatever the file's own dimension tag says."""
    return data_rows(ws.iter_rows(values_only=True, max_col=max_col, max_row=EXCEL_MAX_ROWS))


def assert_pasted_csv_size(text: str) -> None:
    """A CSV pasted into a form: refuse more lines than any import reads, before parsing."""
    from fastapi import HTTPException
    if text.count("\n") > MAX_ROWS_READ:
        raise HTTPException(413, too_many_empty_rows())


_parse_pool = None


async def parse_off_loop(fn, *args):
    """Run a spreadsheet parse in a small thread pool (PARSE_WORKERS at once), so one big file
    doesn't stop every other request while it is read; further parses wait their turn."""
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    global _parse_pool
    if _parse_pool is None:
        _parse_pool = ThreadPoolExecutor(max_workers=PARSE_WORKERS, thread_name_prefix="sheet-parse")
    return await asyncio.get_running_loop().run_in_executor(_parse_pool, fn, *args)


def open_xlsx(raw: bytes):
    """openpyxl workbook from untrusted bytes, refusing oversized files and zip bombs."""
    import io
    import zipfile

    import openpyxl
    from fastapi import HTTPException

    if len(raw) > MAX_XLSX_BYTES:
        raise HTTPException(413, f"File too large (max {MAX_XLSX_BYTES // (1024 * 1024)} MB)")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNCOMPRESSED:
                raise HTTPException(413, "Spreadsheet expands too large to import")
    except zipfile.BadZipFile:
        raise HTTPException(422, "Not an .xlsx file")
    try:
        return openpyxl.load_workbook(io.BytesIO(raw), read_only=True)
    except Exception:
        raise HTTPException(422, "Could not read the spreadsheet")
