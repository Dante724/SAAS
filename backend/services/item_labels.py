"""The small label for a customer's item: 50 x 30 mm, one of its numbers as a QR code or a barcode, the
number in letters, the shop and what the item is. Scanning it opens the item. One label per page."""
from html import escape

from backend.db.asset_numbers import LABELS
from backend.services import codes

# A 203 dpi label printer lays down 8 dots per mm. A bar must be at least two dots (0.25 mm) wide to
# print and scan reliably, and whole dots so no bar is drawn wider than another. What needs more
# than the label's width at that size has no barcode here, only a QR code.
BAR_MM, WIDTH_MM = 0.25, 50

CSS = ("@page{size:50mm 30mm;margin:0}html,body{margin:0;padding:0}*{box-sizing:border-box}"
       ".lab{width:50mm;height:30mm;overflow:hidden;font-family:Arial,sans-serif;color:#000;background:#fff;"
       "display:flex;align-items:center;gap:2mm;padding:2mm;page-break-after:always;break-after:page}"
       ".lab:last-child{page-break-after:auto;break-after:auto}"
       ".q{flex:0 0 21mm}.q svg{display:block;width:21mm;height:21mm}.t{min-width:0;flex:1}"
       ".s{font-size:6.5pt;line-height:1.2;max-height:2.4em;overflow:hidden}"
       ".l{font-size:6pt;margin-top:1.2mm}.n{font-weight:700;line-height:1.15;word-break:break-all}"
       ".bar{flex-direction:column;justify-content:center;gap:1mm;padding:1.5mm 0;text-align:center}"
       ".bar svg{display:block;height:12mm}.bar .s{max-height:1.2em;max-width:46mm;white-space:nowrap;text-overflow:ellipsis}")


def kind_of(item) -> str:
    """Which of its numbers the item's label shows."""
    return next((k for k in ("serial", "vin", "hin", "imei") if getattr(item, k)), "serial")


def bar_width_mm(value: str) -> float | None:
    """How wide the barcode prints, or None when it doesn't fit the label at a width that scans."""
    modules = codes.code128_modules(value)
    return modules * BAR_MM if modules and modules * BAR_MM <= WIDTH_MM else None


def label(shop: str | None, item, kind: str, code: str = "qr") -> str:
    """One label. A number that is too long for a barcode is never drawn as one: ask bar_width_mm first."""
    value = getattr(item, kind)
    name = escape(" ".join(x for x in (item.brand, item.model) if x) or item.asset_type or "")
    shop = escape(shop or "")
    if code == "bar":
        width = bar_width_mm(value)
        if width is None:
            raise ValueError("too long for a barcode on this label")
        svg = codes.code128_svg(value, height=96, caption=False).replace(
            "<svg ", f"<svg style='width:{width:g}mm' preserveAspectRatio='none' ", 1)
        return (f"<div class='lab bar'><div class='s'>{shop}</div>{svg}"
                f"<div class='n' style='font-size:{10 if len(value) <= 20 else 7}pt'>{escape(value)}</div>"
                f"<div class='s'>{name}</div></div>")
    title = "Item number" if kind == "serial" and item.is_generated_serial else LABELS[kind]
    size = 11 if len(value) <= 12 else 9 if len(value) <= 20 else 7
    return (f"<div class='lab'><div class='q'>{codes.qr_svg(value)}</div><div class='t'><div class='s'>{shop}</div>"
            f"<div class='l'>{title}</div><div class='n' style='font-size:{size}pt'>{escape(value)}</div>"
            f"<div class='s'>{name}</div></div></div>")


def page(labels: list[str]) -> str:
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head><body>{''.join(labels)}</body></html>"
