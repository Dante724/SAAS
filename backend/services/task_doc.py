"""The ProseMirror/TipTap document contract for a task's rich description.

`description_doc` (JSON) is the canonical description; `Task.description` (plain text) is a shadow
regenerated from it so list/notification previews and the `LIKE` search keep working.

Two independent defence layers (never one alone):
  1. validate_doc — reject-at-write-time against a tight node/mark allowlist. NEVER silently strip:
     a stripped-then-rendered doc is the dangerous case. Rejects out-of-allowlist nodes/marks,
     non-web link schemes, null bytes / lone surrogates (asyncpg would 500 on commit otherwise),
     and node-count / size bombs.
  2. doc_to_html + nh3 (services/html_clean.clean_task_doc_html) — sanitize-at-render-time, so even
     a doc that slips past a loosened validator renders inert.

The editor is deliberately small: H2/H3 (no H1), bold/italic/strike, inline code, bullet/ordered/
to-do lists, blockquote, code block, tables, hard breaks, and links. No image, no text colour/font.
"""
import html as _html
import json
from typing import Optional

from fastapi import HTTPException

from backend.services.html_clean import clean_task_doc_html

# Allowed block / inline nodes and the marks that may sit on a text node.
_BLOCK_NODES = {
    "paragraph", "heading", "bulletList", "orderedList", "listItem", "taskList", "taskItem",
    "blockquote", "codeBlock", "table", "tableRow", "tableCell", "tableHeader",
}
_LEAF_NODES = {"text", "hardBreak"}
_ALLOWED_NODES = _BLOCK_NODES | _LEAF_NODES
_ALLOWED_MARKS = {"bold", "italic", "strike", "code", "link"}
_LINK_SCHEMES = ("http://", "https://", "mailto:", "tel:")

_MAX_NODES = 5000
_MAX_BYTES = 256 * 1024   # 256 KB serialized


def _fail(reason: str) -> HTTPException:
    return HTTPException(422, {"field": "description_doc", "reason": reason})


def _check_text(value) -> str:
    if not isinstance(value, str):
        raise _fail("A text node must carry a 'text' string.")
    if "\x00" in value:
        raise _fail("The description can't contain a null character.")
    try:
        value.encode("utf-8")   # lone surrogates can't be stored (asyncpg/UTF-8 reject them)
    except UnicodeEncodeError:
        raise _fail("The description contains an invalid character.")
    return value


def _check_link(mark: dict) -> None:
    attrs = mark.get("attrs") or {}
    href = attrs.get("href")
    if not isinstance(href, str):
        raise _fail("A link needs a web address.")
    low = href.strip().lower()
    if not low.startswith(_LINK_SCHEMES):
        raise _fail("Links may only point to http, https, mailto or tel addresses.")
    if "\r" in href or "\n" in href:
        raise _fail("A link address can't contain line breaks.")


def _check_marks(marks) -> None:
    if not isinstance(marks, list):
        raise _fail("A text node's marks must be a list.")
    for mark in marks:
        if not isinstance(mark, dict) or mark.get("type") not in _ALLOWED_MARKS:
            got = mark.get("type") if isinstance(mark, dict) else mark
            raise _fail(f"That text style isn't allowed here: {got!r}.")
        if mark["type"] == "link":
            _check_link(mark)


def _walk(node, counter: list) -> None:
    if not isinstance(node, dict):
        raise _fail("Every part of the description must be an object.")
    counter[0] += 1
    if counter[0] > _MAX_NODES:
        raise _fail("The description is too long.")
    ntype = node.get("type")
    if ntype not in _ALLOWED_NODES:
        raise _fail(f"That content type isn't allowed here: {ntype!r}.")
    if ntype == "heading":
        level = (node.get("attrs") or {}).get("level")
        if level not in (2, 3):
            raise _fail("Only Heading 2 and Heading 3 are allowed.")
    if ntype == "text":
        _check_text(node.get("text"))
        if "marks" in node:
            _check_marks(node["marks"])
        return   # text nodes have no child content
    content = node.get("content")
    if content is not None:
        if not isinstance(content, list):
            raise _fail("A node's content must be a list.")
        for child in content:
            _walk(child, counter)


def validate_doc(doc) -> None:
    """Raise HTTPException(422, {field, reason}) for any out-of-allowlist content; else return None.
    Never mutates the doc and never strips — a bad doc is refused whole."""
    if not isinstance(doc, dict) or doc.get("type") != "doc":
        raise _fail("The description must be a document.")
    try:
        size = len(json.dumps(doc).encode("utf-8"))
    except (TypeError, ValueError):
        raise _fail("The description isn't valid.")
    if size > _MAX_BYTES:
        raise _fail("The description is too long.")
    content = doc.get("content", [])
    if not isinstance(content, list):
        raise _fail("A node's content must be a list.")
    counter = [0]
    for child in content:
        _walk(child, counter)


# ── plain-text shadow ─────────────────────────────────────────────────────────────────────────
def _text_lines(node, lines: list, buf: list) -> None:
    """Depth-first: inline text accumulates into the current line; block nodes flush it."""
    if not isinstance(node, dict):
        return
    ntype = node.get("type")
    if ntype == "text":
        if isinstance(node.get("text"), str):
            buf.append(node["text"])
        return
    if ntype == "hardBreak":
        buf.append("\n")
        return
    is_block = ntype in _BLOCK_NODES
    for child in node.get("content") or []:
        _text_lines(child, lines, buf)
    if is_block and buf:
        lines.append("".join(buf).strip())
        buf.clear()


def doc_to_text(doc) -> str:
    """The plain-text shadow written to Task.description (search + notification bodies). Block nodes
    (paragraphs, list items, headings, cells) land on their own lines. Always a string, never None."""
    if not isinstance(doc, dict):
        return ""
    lines: list[str] = []
    buf: list[str] = []
    for child in doc.get("content") or []:
        _text_lines(child, lines, buf)
    if buf:
        lines.append("".join(buf).strip())
    return "\n".join(line for line in lines if line)


# ── HTML render (then nh3) ──────────────────────────────────────────────────────────────────────
_MARK_TAGS = {"bold": "strong", "italic": "em", "strike": "s", "code": "code"}


def _safe(text: str) -> str:
    """Drop characters that can't be stored/encoded (null byte, lone surrogates) so the render
    defence never crashes even on a doc that bypassed validate_doc."""
    text = text.replace("\x00", "")
    return text.encode("utf-8", "replace").decode("utf-8")


def _render_text(node) -> str:
    text = node.get("text")
    if not isinstance(text, str):
        return ""
    out = _html.escape(_safe(text))
    for mark in node.get("marks") or []:
        if not isinstance(mark, dict):
            continue
        mtype = mark.get("type")
        if mtype in _MARK_TAGS:
            tag = _MARK_TAGS[mtype]
            out = f"<{tag}>{out}</{tag}>"
        elif mtype == "link":
            href = (mark.get("attrs") or {}).get("href", "")
            # emit the href as-is; clean_task_doc_html drops any non-web scheme (belt and braces)
            out = f'<a href="{_html.escape(str(href), quote=True)}">{out}</a>'
    return out


def _render(node) -> str:
    if not isinstance(node, dict):
        return ""
    ntype = node.get("type")
    if ntype == "text":
        return _render_text(node)
    if ntype == "hardBreak":
        return "<br>"
    inner = "".join(_render(c) for c in node.get("content") or [])
    if ntype == "paragraph":
        return f"<p>{inner}</p>"
    if ntype == "heading":
        level = (node.get("attrs") or {}).get("level")
        tag = f"h{level}" if level in (2, 3) else "p"
        return f"<{tag}>{inner}</{tag}>"
    if ntype == "bulletList":
        return f"<ul>{inner}</ul>"
    if ntype == "orderedList":
        start = (node.get("attrs") or {}).get("start")
        attr = f' start="{int(start)}"' if isinstance(start, int) and start > 1 else ""
        return f"<ol{attr}>{inner}</ol>"
    if ntype == "listItem":
        return f"<li>{inner}</li>"
    if ntype == "taskList":
        return f'<ul data-type="taskList">{inner}</ul>'
    if ntype == "taskItem":
        checked = "true" if (node.get("attrs") or {}).get("checked") else "false"
        return f'<li data-type="taskItem" data-checked="{checked}">{inner}</li>'
    if ntype == "blockquote":
        return f"<blockquote>{inner}</blockquote>"
    if ntype == "codeBlock":
        return f"<pre><code>{inner}</code></pre>"
    if ntype == "table":
        return f"<table><tbody>{inner}</tbody></table>"
    if ntype == "tableRow":
        return f"<tr>{inner}</tr>"
    if ntype == "tableCell":
        return f"<td>{inner}</td>"
    if ntype == "tableHeader":
        return f"<th>{inner}</th>"
    # unknown node: keep any text content, emit no tag (nh3 would strip it anyway)
    return inner


def doc_to_html(doc) -> str:
    """Render the doc to HTML, then run it through nh3 (clean_task_doc_html) so the output is inert
    even for a doc that bypassed validate_doc. Returns "" for an empty/invalid doc."""
    if not isinstance(doc, dict):
        return ""
    raw = "".join(_render(c) for c in doc.get("content") or [])
    return clean_task_doc_html(raw)


def coerce_doc(value) -> Optional[dict]:
    """A description_doc from the wire: None stays None; a dict is validated; anything else is a 422."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail("The description must be a document.")
    validate_doc(value)
    return value
