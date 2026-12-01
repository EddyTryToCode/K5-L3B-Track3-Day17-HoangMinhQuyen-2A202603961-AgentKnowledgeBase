"""Part 2a — Chunking.

Two strategies so you can *measure* the difference in the benchmark:

  fixed    - sliding window of N characters (the naive baseline, provided)
  heading  - one chunk per markdown section, prefixed with a breadcrumb
             "Page title > H2 > H3" so a chunk still makes sense out of context (you write it)

Every chunk is a dict:
    {"id": "graph-nexus-features-pdf-export#3", "slug": ..., "title": ..., "section": ...,
     "breadcrumb": "PDF Export > Dependencies", "text": "PDF Export > Dependencies\n\nNone. ..."}
"""
from __future__ import annotations

import re

from .crawl import load_pages

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE = re.compile(r"^```")


def fixed_chunks(page: dict, size: int = 1200, overlap: int = 200) -> list[dict]:
    """Naive baseline: cut the page body every `size` characters with `overlap`."""
    body = page["markdown"]
    out, start, i = [], 0, 0
    while start < len(body):
        text = body[start:start + size]
        out.append(_chunk(page, i, page["title"], text))
        i += 1
        start += size - overlap
    return out


def heading_chunks(page: dict, max_chars: int = 2000) -> list[dict]:
    """One chunk per section, text prefixed with its breadcrumb.

    Rules:
      * A heading line (`## Foo`) starts a new section. Lines inside ``` code fences are
        never headings (code comments often start with '#').
      * The breadcrumb is the page title followed by the *current* H2/H3/... path, e.g.
        "Combos > Arrangements > Lens". The H1 is the page title, do not repeat it.
      * Skip sections whose body (without the breadcrumb) is empty.
      * If a section is longer than `max_chars`, split it on blank lines into pieces of at
        most ~max_chars, each piece keeping the same breadcrumb.
      * Chunk text = breadcrumb + "\\n\\n" + body. Use _chunk() to build the dict.
    """
    # Part 2 — TODO: walk the lines, track the heading path, flush a chunk per section
    title = page["title"]
    chunks: list[dict] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False

    def flush() -> None:
        body = "\n".join(buf).strip()
        buf.clear()
        if not body:
            return
        crumb = " > ".join([title] + [h for _, h in path])

        # Tách đoạn theo dòng trống NGOÀI code fence (không cắt đôi khối code)
        paras, lines, fence = [], [], False
        for ln in body.splitlines():
            if _FENCE.match(ln.lstrip()):
                fence = not fence
            if not fence and not ln.strip():
                if lines:
                    paras.append("\n".join(lines).strip())
                    lines = []
                continue
            lines.append(ln)
        if lines:
            paras.append("\n".join(lines).strip())

        # Gom đoạn tới ~max_chars. Ngân sách trừ phần breadcrumb + "\n\n" để cả chunk
        # (breadcrumb + body) không vượt max_chars.
        budget = max(200, max_chars - len(crumb) - 2)
        pieces, cur = [], ""
        for para in paras:
            for part in _split_long(para, budget):
                if cur and len(cur) + 2 + len(part) > budget:
                    pieces.append(cur)
                    cur = part
                else:
                    cur = f"{cur}\n\n{part}" if cur else part
        if cur:
            pieces.append(cur)

        for piece in pieces:
            chunks.append(_chunk(page, len(chunks), crumb, f"{crumb}\n\n{piece}"))

    for line in page["markdown"].splitlines():
        if _FENCE.match(line.lstrip()):
            in_fence = not in_fence
            buf.append(line)
            continue
        m = None if in_fence else _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            text = m.group(2).strip().rstrip("#").strip()
            if level == 1:
                path.clear()
            else:
                while path and path[-1][0] >= level:
                    path.pop()
                path.append((level, text))
            continue
        buf.append(line)

    flush()
    return chunks


def _split_long(para: str, budget: int) -> list[str]:
    """Cắt một đoạn dài hơn `budget` theo dòng. Nếu điểm cắt rơi vào giữa code fence thì đóng
    fence ở mảnh trước và mở lại (cùng dòng mở, ví dụ ```js) ở mảnh sau, để mỗi mảnh vẫn là
    markdown hợp lệ. Một dòng đơn lẻ dài hơn budget thì cắt cứng theo ký tự."""
    if len(para) <= budget:
        return [para]
    out: list[str] = []
    cur: list[str] = []
    size = 0
    opener: str | None = None          # dòng mở fence hiện tại, None nếu đang ở ngoài fence
    reserve = 8                        # chỗ cho "\n```" đóng fence khi phải cắt

    def emit() -> None:
        nonlocal cur, size
        if not cur:
            return
        if opener is not None:
            cur.append("```")
        out.append("\n".join(cur))
        cur = [opener] if opener is not None else []
        size = len(opener) + 1 if opener is not None else 0

    for line in para.split("\n"):
        limit = budget - (len(opener) + reserve if opener is not None else 0)
        while len(line) > limit:                       # dòng quá dài: cắt cứng
            emit()
            room = max(1, limit - size)
            cur.append(line[:room])
            size += room + 1
            line = line[room:]
            emit()
        if cur and size + len(line) + 1 > limit:
            emit()
        cur.append(line)
        size += len(line) + 1
        if _FENCE.match(line.lstrip()):
            opener = None if opener is not None else line.strip()
    if cur and not (opener is not None and len(cur) == 1):
        out.append("\n".join(cur))
    return [p for p in out if p.strip()]


def _chunk(page: dict, i: int, breadcrumb: str, text: str) -> dict:
    return {"id": f"{page['slug']}#{i}", "slug": page["slug"], "title": page["title"],
            "section": page.get("section", ""), "breadcrumb": breadcrumb, "text": text}


def build_chunks(strategy: str = "heading", pages: list[dict] | None = None) -> list[dict]:
    pages = pages if pages is not None else load_pages()
    fn = heading_chunks if strategy == "heading" else fixed_chunks
    return [c for p in pages for c in fn(p)]


if __name__ == "__main__":
    for strategy in ("fixed", "heading"):
        chunks = build_chunks(strategy)
        sizes = sorted(len(c["text"]) for c in chunks)
        print(f"{strategy:8s} {len(chunks):5d} chunks, median {sizes[len(sizes) // 2]} chars, max {sizes[-1]}")
    sample = [c for c in build_chunks("heading") if c["slug"].endswith("pdf-export")][:3]
    for c in sample:
        print("\n---", c["id"], "|", c["breadcrumb"], "\n", c["text"][:300])
