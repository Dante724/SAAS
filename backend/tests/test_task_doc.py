"""Tasks upgrade — the ProseMirror/TipTap doc contract (the riskiest piece: test FIRST).

Three pure functions, no DB:
  validate_doc(doc)  -> None, or raises HTTPException(422, {"field": "description_doc", "reason": ...})
  doc_to_text(doc)   -> plain-text shadow (feeds Task.description: list/notification previews + search)
  doc_to_html(doc)   -> sanitized HTML (rendered through nh3 as an independent defence layer)

validate-and-REJECT at write time (never silently strip), AND sanitize at render time. Link marks
allow only http/https/mailto/tel. A doc that somehow passed a loosened validator must still come
out inert after render. Covers the §7 adversarial corpus.
"""
import json

import pytest
from fastapi import HTTPException

from backend.services.task_doc import doc_to_html, doc_to_text, validate_doc


def _doc(*content):
    return {"type": "doc", "content": list(content)}


def _p(*content):
    return {"type": "paragraph", "content": list(content)}


def _t(text, *marks):
    node = {"type": "text", "text": text}
    if marks:
        node["marks"] = [m if isinstance(m, dict) else {"type": m} for m in marks]
    return node


def _link(href):
    return {"type": "link", "attrs": {"href": href}}


# ── good corpus: validate returns None, and the doc round-trips through JSON unchanged ──────────
GOOD = {
    "empty": _doc(),
    "single paragraph": _doc(_p(_t("Replace the screen"))),
    "heading 2": _doc({"type": "heading", "attrs": {"level": 2}, "content": [_t("Steps")]}),
    "heading 3": _doc({"type": "heading", "attrs": {"level": 3}, "content": [_t("Sub")]}),
    "bullet list": _doc({"type": "bulletList", "content": [
        {"type": "listItem", "content": [_p(_t("One"))]},
        {"type": "listItem", "content": [_p(_t("Two"))]}]}),
    "ordered list": _doc({"type": "orderedList", "content": [
        {"type": "listItem", "content": [_p(_t("First"))]}]}),
    "task list": _doc({"type": "taskList", "content": [
        {"type": "taskItem", "attrs": {"checked": True}, "content": [_p(_t("done"))]},
        {"type": "taskItem", "attrs": {"checked": False}, "content": [_p(_t("todo"))]}]}),
    "blockquote": _doc({"type": "blockquote", "content": [_p(_t("quoted"))]}),
    "code block": _doc({"type": "codeBlock", "content": [_t("rm -rf /")]}),
    "hard break": _doc(_p(_t("a"), {"type": "hardBreak"}, _t("b"))),
    "table": _doc({"type": "table", "content": [
        {"type": "tableRow", "content": [
            {"type": "tableHeader", "content": [_p(_t("H"))]},
            {"type": "tableCell", "content": [_p(_t("C"))]}]}]}),
    "all marks": _doc(_p(
        _t("b", "bold"), _t("i", "italic"), _t("s", "strike"), _t("c", "code"),
        _t("http", _link("http://a.test")), _t("https", _link("https://a.test")),
        _t("mail", _link("mailto:a@b.test")), _t("tel", _link("tel:+15551234")))),
    "legal nesting": _doc({"type": "blockquote", "content": [
        {"type": "bulletList", "content": [{"type": "listItem", "content": [_p(_t("deep"))]}]}]}),
}


@pytest.mark.parametrize("name", list(GOOD))
def test_good_docs_pass_and_round_trip(name):
    doc = GOOD[name]
    assert validate_doc(doc) is None
    # byte-identical after a JSON round trip (validation must not mutate the doc)
    assert json.loads(json.dumps(doc)) == doc


# ── bad corpus: each raises 422 with field "description_doc" (never silently stripped) ──────────
BAD = {
    "heading level 1": _doc({"type": "heading", "attrs": {"level": 1}, "content": [_t("x")]}),
    "heading level 4": _doc({"type": "heading", "attrs": {"level": 4}, "content": [_t("x")]}),
    "image node": _doc({"type": "image", "attrs": {"src": "http://a.test/x.png"}}),
    "textStyle color mark": _doc(_p(_t("x", {"type": "textStyle", "attrs": {"color": "#f00"}}))),
    "unknown node": _doc({"type": "iframe", "content": []}),
    "unknown mark": _doc(_p(_t("x", "superscript"))),
    "javascript link": _doc(_p(_t("x", _link("javascript:alert(1)")))),
    "data link": _doc(_p(_t("x", _link("data:text/html,<script>1</script>")))),
    "vbscript link": _doc(_p(_t("x", _link("vbscript:msgbox(1)")))),
    "file link": _doc(_p(_t("x", _link("file:///etc/passwd")))),
    "protocol-relative link": _doc(_p(_t("x", _link("//evil.test")))),
    "crlf in mailto": _doc(_p(_t("x", _link("mailto:a@b.test\r\nbcc:c@d.test")))),
    "top not a doc": {"type": "paragraph", "content": []},
    "content not a list": {"type": "doc", "content": "nope"},
    "node missing type": _doc({"content": []}),
    "text missing text": _doc(_p({"type": "text"})),
    "marks not a list": _doc(_p({"type": "text", "text": "x", "marks": {"type": "bold"}})),
    "null byte in text": _doc(_p(_t("a\x00b"))),
    "lone surrogate in text": _doc(_p(_t("a\ud800b"))),
}


@pytest.mark.parametrize("name", list(BAD))
def test_bad_docs_are_rejected_422(name):
    with pytest.raises(HTTPException) as ei:
        validate_doc(BAD[name])
    assert ei.value.status_code == 422
    assert isinstance(ei.value.detail, dict)
    assert ei.value.detail.get("field") == "description_doc"
    assert ei.value.detail.get("reason")  # a human reason, never silent


def test_node_count_bomb_is_rejected():
    big = _doc(*[_p(_t(str(i))) for i in range(6000)])
    with pytest.raises(HTTPException) as ei:
        validate_doc(big)
    assert ei.value.status_code == 422


def test_oversized_doc_is_rejected_with_too_long():
    huge = _doc(_p(_t("x" * 300_000)))
    with pytest.raises(HTTPException) as ei:
        validate_doc(huge)
    assert ei.value.status_code == 422
    assert "too long" in ei.value.detail["reason"].lower()


# ── doc_to_text (plain-text shadow) ─────────────────────────────────────────────────────────────
def test_doc_to_text_walks_and_keeps_terms():
    doc = _doc(
        {"type": "heading", "attrs": {"level": 2}, "content": [_t("Screen repair")]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [_p(_t("Order glass"))]},
            {"type": "listItem", "content": [_p(_t("Fit it"))]}]})
    text = doc_to_text(doc)
    assert "Screen repair" in text
    assert "Order glass" in text and "Fit it" in text
    # list items on their own lines (so the LIKE search and notification body read naturally)
    assert "Order glass" in text.splitlines()
    assert "Fit it" in text.splitlines()


def test_doc_to_text_empty_is_blank_string_not_none():
    assert doc_to_text(_doc()) == ""
    assert isinstance(doc_to_text(_doc()), str)


# ── doc_to_html + nh3 render (defence-in-depth; independent of validate) ─────────────────────────
def test_rendered_html_of_adversarial_docs_is_inert():
    for name, doc in BAD.items():
        html = doc_to_html(doc)          # fed straight in, bypassing validate_doc on purpose
        low = html.lower()
        assert "<script" not in low, name
        assert "javascript:" not in low, name
        assert "onerror" not in low and "onclick" not in low and "onload" not in low, name
        assert "<style" not in low and "<img" not in low, name
        assert "<iframe" not in low, name


def test_rendered_html_keeps_only_allowed_link_schemes():
    ok = doc_to_html(_doc(_p(_t("x", _link("https://a.test")))))
    assert 'href="https://a.test"' in ok
    bad = doc_to_html(_doc(_p(_t("x", _link("javascript:alert(1)")))))
    assert "javascript:" not in bad.lower()


def test_rendered_html_escapes_code_block_as_text():
    html = doc_to_html(_doc({"type": "codeBlock", "content": [_t("<script>alert(1)</script>")]}))
    assert "<script" not in html.lower()
    assert "alert(1)" in html  # survives as visible text


def test_literal_script_in_text_is_valid_and_renders_escaped():
    # "Fix the <script> tag bug" is ordinary text, not a node to reject; it must render inert.
    doc = _doc(_p(_t("Fix the <script>alert(1)</script> bug")))
    assert validate_doc(doc) is None
    html = doc_to_html(doc)
    assert "<script" not in html.lower()
    assert "alert(1)" in html
