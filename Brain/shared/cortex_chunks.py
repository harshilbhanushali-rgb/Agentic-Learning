"""Split Cortex documentation pages into search chunks. Pure: no I/O, no model calls.

A chunk follows the page's own structure: sections are cut at markdown headings, small sections
are merged with their neighbours, and long ones are split at paragraph boundaries. A table or a
fenced code block is never split. Questions in an FAQ section are kept one per chunk, because a
CSM's question should meet a documented question, not a bundle of five.

Every chunk carries a breadcrumb (product > [kind] page > section). The kind tag marks release
notes, FAQ, support and API pages, so a dated announcement is never mistaken for current
reference documentation.

`chunk_key` is a hash of exactly what gets embedded apart from the model-written context
(breadcrumb + text). It is the unit of incremental work: a chunk whose key already exists keeps
its context and embedding; a chunk with a new key -- new text, or the same text under a renamed
heading -- is the only thing that costs a model call.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

MIN_WORDS = 80     # a section shorter than this is merged with its neighbour
MAX_WORDS = 400    # a chunk longer than this is split at paragraph boundaries

KIND_LABELS = {"release-notes": "Release notes", "faq": "FAQ", "support": "Support", "api": "API"}

_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\((?:[^()]|\([^)]*\))*\)")
_FENCE = re.compile(r"^\s*(```|~~~)")
_FAQ_HEADING = re.compile(r"faq|frequently asked|common questions", re.I)
_QUESTION = re.compile(r"^\*\*(.+?\?)\*\*\s*(.*)", re.S)


@dataclass(frozen=True)
class Chunk:
    project: str
    slug_path: str
    ordinal: int
    breadcrumb: str
    text: str
    chunk_type: str = "section"  # section | faq_question | api_endpoint -- not part of the key

    @property
    def key(self) -> str:
        return chunk_key(self.project, self.slug_path, self.breadcrumb, self.text)

    @property
    def words(self) -> int:
        return len(self.text.split())


@dataclass
class _Section:
    heads: list[str]
    text: str
    is_qa: bool = False  # one FAQ question: never merged with a neighbour


def chunk_key(project: str, slug_path: str, breadcrumb: str, text: str) -> str:
    raw = "\x1f".join((project, slug_path, breadcrumb, text))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _words(text: str) -> int:
    return len(text.split())


def _heading_text(h: str) -> str:
    """'✨ What's New' -> "What's New"; numbering such as '4.2:' is kept."""
    return re.sub(r"^[^\w(\[\"']+", "", _LINK.sub(r"\1", h)).strip()


def _clean(body: str) -> str:
    body = _IMAGE.sub(lambda m: f"[image: {m.group(1).strip()}]" if m.group(1).strip() else "", body)
    body = _LINK.sub(r"\1", body)
    return re.sub(r"\n{3,}", "\n\n", body).strip()


def _blocks(text: str) -> list[str]:
    """Paragraph-level blocks; a fenced code block or a table stays one block."""
    blocks, cur, in_fence = [], [], False
    for line in text.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            cur.append(line)
            continue
        if not in_fence and not line.strip():
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    merged: list[str] = []  # a table interrupted by nothing but blank lines is still one table
    for b in blocks:
        if merged and b.lstrip().startswith("|") and merged[-1].rstrip().endswith("|"):
            merged[-1] += "\n" + b
        else:
            merged.append(b)
    return merged


def _sections(body: str) -> list[_Section]:
    """Sections cut at headings outside code fences."""
    out: list[_Section] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        text = "\n".join(buf).strip()
        if text:
            out.append(_Section([t for _, t in path], text))
        buf.clear()

    for line in body.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
        m = None if in_fence else _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            path = [(lv, t) for lv, t in path if lv < level] + [(level, _heading_text(m.group(2)))]
        else:
            buf.append(line)
    flush()
    return out


def _split_faq(sec: _Section) -> list[_Section]:
    """An FAQ section written as **Question?** + answer paragraphs -> one section per question."""
    if not (sec.heads and _FAQ_HEADING.search(sec.heads[-1])):
        return [sec]
    items: list[tuple[str, list[str]]] = []
    intro: list[str] = []
    for block in _blocks(sec.text):
        m = _QUESTION.match(block.strip())
        if m:
            items.append((m.group(1).strip(), [m.group(2).strip()] if m.group(2).strip() else []))
        elif items:
            items[-1][1].append(block)
        else:
            intro.append(block)
    if len(items) < 2:
        return [sec]
    out = [_Section(sec.heads, "\n\n".join(intro))] if intro else []
    out += [_Section(sec.heads + [q], "\n\n".join([f"**{q}**"] + ans), is_qa=True) for q, ans in items]
    return out


def _common(a: list[str], b: list[str]) -> list[str]:
    out = []
    for x, y in zip(a, b):
        if x != y:
            break
        out.append(x)
    return out


def _join(first: _Section, second: _Section) -> _Section:
    """Merge two adjacent sections; the second's own heading stays visible as a line."""
    label = f"{second.heads[-1]}\n" if second.heads and second.heads != first.heads else ""
    return _Section(_common(first.heads, second.heads), f"{first.text}\n\n{label}{second.text}")


def _split_long(text: str) -> list[str]:
    if _words(text) <= MAX_WORDS:
        return [text]
    pieces, cur = [], []
    for block in _blocks(text):
        if cur and _words("\n\n".join(cur + [block])) > MAX_WORDS:
            pieces.append("\n\n".join(cur))
            cur = []
        cur.append(block)  # a single oversized table/code block stays whole
    if cur:
        pieces.append("\n\n".join(cur))
    return pieces


def render_spec(spec: dict) -> str:
    """An API endpoint's structured spec as readable text."""
    if not spec:
        return ""
    lines = [f"{str(spec.get('method', '')).upper()} {spec.get('path', '')}".strip()]
    for k in ("summary", "description"):
        if spec.get(k):
            lines.append(str(spec[k]).strip())
    params = spec.get("parameters") or []
    if params:
        lines.append("Parameters:")
        for p in params:
            if isinstance(p, dict):
                req = " (required)" if p.get("required") else ""
                lines.append(f"- {p.get('name')} [{p.get('in', '')}]{req}: {p.get('description', '')}".rstrip(": "))
    body = spec.get("requestBody")
    if body:
        lines.append("Request body: " + json.dumps(body, ensure_ascii=False)[:1500])
    responses = spec.get("responses")
    if isinstance(responses, dict) and responses:
        lines.append("Responses: " + ", ".join(
            f"{code} {(v or {}).get('description', '') if isinstance(v, dict) else ''}".strip()
            for code, v in responses.items()))
    return "\n".join(lines)


def page_chunks(page: dict, product_name: str | None = None) -> list[Chunk]:
    project, slug = page["project"], page["slugPath"]
    title = _heading_text(page.get("title") or slug)
    kind = KIND_LABELS.get(page.get("sectionType") or "")
    shown_title = f"[{kind}] {title}" if kind else title
    product = product_name or project
    body = _clean(page.get("body") or "")
    if page.get("nodeType") == "api_endpoint":
        body = "\n\n".join(x for x in (body, render_spec(page.get("spec") or {})) if x)
    if not body:
        return []

    sections: list[_Section] = []
    for sec in _sections(body):
        if sec.heads and sec.heads[0] == title:
            sec.heads = sec.heads[1:]  # an H1 repeating the page title adds nothing
        sections.extend(_split_faq(sec))

    merged: list[_Section] = []
    for sec in sections:
        prev = merged[-1] if merged else None
        if prev and not prev.is_qa and not sec.is_qa and _words(prev.text) < MIN_WORDS:
            merged[-1] = _join(prev, sec)
        else:
            merged.append(sec)
    if (len(merged) > 1 and _words(merged[-1].text) < MIN_WORDS
            and not merged[-1].is_qa and not merged[-2].is_qa):
        last = merged.pop()
        merged[-1] = _join(merged[-1], last)

    chunks, n = [], 0
    for sec in merged:
        crumb = " > ".join([product, shown_title] + sec.heads)
        for piece in _split_long(sec.text):
            if piece.strip():
                ctype = ("api_endpoint" if page.get("nodeType") == "api_endpoint"
                         else "faq_question" if sec.is_qa else "section")
                chunks.append(Chunk(project, slug, n, crumb, piece.strip(), ctype))
                n += 1
    seen, out = set(), []  # identical text under one breadcrumb on one page shares a key
    for c in chunks:
        if c.key not in seen:
            seen.add(c.key)
            out.append(c)
    return out


_GENERIC_FOLDERS = {"documentation", "docs", "api", "support"}


def feature_area(slug_path: str) -> str | None:
    """The folder a page sits in, e.g. documentation/features/set-goals-and-caps/goals-and-caps ->
    'set-goals-and-caps'. None when that folder is only a top-level bucket."""
    parts = slug_path.strip("/").split("/")
    if len(parts) < 2 or parts[-2] in _GENERIC_FOLDERS:
        return None
    return parts[-2]


def embedding_text(chunk_breadcrumb: str, context: str, text: str) -> str:
    """What is embedded: breadcrumb, then the model-written context, then the chunk."""
    return f"{chunk_breadcrumb}\n{context}\n\n{text}".strip()
