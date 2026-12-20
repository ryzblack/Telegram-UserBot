"""Render Markdown as independently valid Telegram HTML messages."""

from html import escape

from markdown_it import MarkdownIt


MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("strikethrough")
TAGS = {"strong": "b", "em": "i", "s": "s", "heading": "b", "blockquote": "blockquote"}


def _runs(tokens, styles=()):
    """Yield visible text with its active Telegram tags, keeping raw HTML inert."""
    counters = []
    stack = []
    for index, token in enumerate(tokens):
        kind = token.type
        if kind == "inline":
            yield from _runs(token.children, styles)
        elif kind in ("ordered_list_open", "bullet_list_open"):
            counters.append(token.attrs.get("start", 1) if kind == "ordered_list_open" else None)
        elif kind == "list_item_open":
            number = counters[-1]
            marker = "• " if number is None else f"{number}. "
            if number is not None:
                counters[-1] += 1
            yield "  " * (len(counters) - 1) + marker, styles
        elif kind in ("ordered_list_close", "bullet_list_close"):
            counters.pop()
            if not counters:
                yield "\n", ()
        elif kind == "paragraph_close":
            if index + 1 < len(tokens) and tokens[index + 1].type == "blockquote_close":
                continue
            yield "\n" if token.hidden or counters else "\n\n", styles
        elif kind in ("softbreak", "hardbreak"):
            yield "\n", styles
        elif kind in ("code_block", "fence"):
            language = token.info.split()[0] if token.info.strip() else ""
            tag = f'pre language="{escape(language)}"' if language else "pre"
            yield token.content.rstrip("\n"), (tag,)
            yield "\n\n", ()
        elif kind == "code_inline":
            yield token.content, ("code",)
        elif kind == "hr":
            yield "────────\n\n", ()
        elif kind == "image":
            yield token.content, styles
        elif kind.rsplit("_", 1)[0] in TAGS or kind in ("link_open", "link_close"):
            if token.nesting == 1:
                stack.append(styles)
                tag = TAGS.get(kind.removesuffix("_open"))
                if kind == "link_open":
                    href = token.attrGet("href") or ""
                    if href.lower().startswith(("https://", "http://", "mailto:")):
                        tag = f'a href="{escape(href)}"'
                if tag and tag not in styles:
                    styles += (tag,)
            else:
                styles = stack.pop()
                if kind in ("heading_close", "blockquote_close"):
                    yield "\n\n", styles
        elif token.content:
            yield token.content, styles


def _transition(before, after):
    common = 0
    for old, new in zip(before, after):
        if old != new:
            break
        common += 1
    closing = "".join(f"</{tag.split()[0]}>" for tag in reversed(before[common:]))
    return closing + "".join(f"<{tag}>" for tag in after[common:])


def render_answer(markdown, limit=1600):
    if limit < 1:
        raise ValueError("limit must be positive")
    chunks = []
    parts = []
    active = ()
    size = 0
    for text, styles in _runs(MARKDOWN.parse(markdown)):
        while text:
            if size == limit:
                chunks.append("".join(parts) + _transition(active, ()))
                parts, active, size = [], (), 0
            remaining = limit - size
            cut = min(remaining, len(text))
            if cut < len(text) and styles != ("code",) and not any(tag.startswith("pre") for tag in styles):
                split = max(text.rfind("\n", 0, cut), text.rfind(" ", 0, cut))
                if split >= cut // 2:
                    cut = split + 1
            parts.extend((_transition(active, styles), escape(text[:cut])))
            active = styles
            size += cut
            text = text[cut:]
            if text:
                size = limit
    if parts:
        chunks.append("".join(parts) + _transition(active, ()))
    return [chunk.strip() for chunk in chunks if chunk.strip()]
