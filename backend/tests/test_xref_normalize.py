"""Cross-References — the shared normalize/parse/validate contract (pure unit).

These are the single highest-value tests: the design names normalization drift across the
storage, dedupe and search sites as the top bug (report risk R4). One function, imported
everywhere, must produce the same key for the same input. Written red before the service exists.
"""
import pytest

from backend.services import cross_refs as xr


# ── normalize: exact, lossy in the intended way ──────────────────────────────────────────────
def test_normalize_strips_separators_and_case():
    for v in ("ABC-123", "abc 123", "a.b.c/123", " ABC123 ", "A-B-C-1-2-3"):
        assert xr.normalize(v) == "abc123"


def test_normalize_keeps_leading_zeros():
    # Deliberate design choice: 0123 != 123 (likely regression target).
    assert xr.normalize("0123") != xr.normalize("123")
    assert xr.normalize("0123") == "0123"


def test_normalize_blank_is_empty():
    assert xr.normalize("   ") == ""
    assert xr.normalize("---") == ""
    assert xr.normalize("") == ""


# ── parse: split on ; and newline only, NOT comma ────────────────────────────────────────────
def test_parse_splits_semicolon_and_newline_not_comma():
    entries, warnings = xr.parse_and_validate("A123; B456\nC789")
    assert [v for v, _n in entries] == ["A123", "B456", "C789"]
    # comma is a literal char, kept inside one entry (it survives into norm too)
    entries, _w = xr.parse_and_validate("A1,B2")
    assert [v for v, _n in entries] == ["A1,B2"]


def test_parse_trims_and_drops_blanks():
    entries, _w = xr.parse_and_validate("A11;;  ; B22\n\n")
    assert [v for v, _n in entries] == ["A11", "B22"]


def test_parse_accepts_list_and_flattens():
    # the API may send a chips array; a pasted blob inside one element still splits
    entries, _w = xr.parse_and_validate(["A11", "B22; C33"])
    assert [v for v, _n in entries] == ["A11", "B22", "C33"]


# ── length bounds 3–64 (soft: bad dropped + warned, good kept) ───────────────────────────────
def test_length_bounds_drop_bad_keep_good():
    entries, warnings = xr.parse_and_validate(["ab", "ok1", "x" * 65, "y" * 64, "abc"])
    kept = [v for v, _n in entries]
    assert "ok1" in kept and "abc" in kept and ("y" * 64) in kept
    assert "ab" not in kept and ("x" * 65) not in kept
    # a warning names each dropped entry
    assert any("ab" in w for w in warnings)
    assert any("too long" in w.lower() for w in warnings)


# ── dedupe by norm, first wins (display form preserved) ──────────────────────────────────────
def test_dedupe_by_norm_first_wins():
    entries, warnings = xr.parse_and_validate("ABC-1; abc1; A B C 1")
    assert [v for v, _n in entries] == ["ABC-1"]          # first display kept
    assert len({n for _v, n in entries}) == 1
    assert any("duplicate" in w.lower() for w in warnings)


# ── 100-cap is a HARD block (nothing written) ────────────────────────────────────────────────
def test_over_cap_blocks_whole_set():
    many = [f"REF-{i:04d}" for i in range(101)]            # 101 distinct
    with pytest.raises(xr.CrossRefError) as exc:
        xr.parse_and_validate(many)
    assert "100" in str(exc.value) and "101" in str(exc.value)


def test_exactly_100_ok():
    many = [f"REF-{i:04d}" for i in range(100)]
    entries, _w = xr.parse_and_validate(many)
    assert len(entries) == 100
