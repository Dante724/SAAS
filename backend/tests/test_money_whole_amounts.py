"""Owner, 22 Dec 2026: one money format everywhere. Whole amounts never print .00 (₹9,400);
cents/paise show only when there are some (₹12.50). The app screens already do this; printouts,
customer messages and invoices are built on the server and must match."""
from backend.routers.documents import _money
from backend.services.currency import format_money


def test_whole_amounts_drop_zeros():
    assert format_money(1200, "₹", "INR") == "₹1,200"
    assert format_money(0, "$", "USD") == "$0"
    assert format_money(5, "AED", "AED") == "AED 5"
    assert format_money(1500, "¥", "JPY") == "¥1,500"


def test_cents_show_only_when_there_are_some():
    assert format_money(229.5, "$", "USD") == "$229.50"
    assert format_money(1234567.891, "€", "EUR") == "€1,234,567.89"
    assert format_money(0.004, "$", "USD") == "$0"          # rounds to a whole amount


def test_printout_numbers_match():
    assert _money(1200) == "1,200"
    assert _money(12.5) == "12.50"
    assert _money(None) == "0"
