"""Markdown (model output) -> Telegram HTML. Escape first, convert after.
Tables become key:value lines (2-col) or aligned <pre> (multi-col narrow).
Underscores inside identifiers/paths never become italics."""
import html
import re

_CODE_BLOCK = re.compile(r"```(?:\w+)?\n?(.*?)```", re.S)
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
_BOLD = re.compile(r"\*\*([^*\n]+)\*\*|__([^_\n]+)__")
_ITALIC_STAR = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")
_ITALIC_UNDER = re.compile(r"(?<![\w/])_([^_\n]+)_(?![\w])")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.M)
_BULLET = re.compile(r"^(\s*)[-*]\s+", re.M)


def _is_table_row(line):
    s = line.strip()
    return s.startswith("|") and s.endswith("|") and s.count("|") >= 3


def _is_separator(line):
    s = line.strip().strip("|")
    return bool(s) and all(re.fullmatch(r":?-{2,}:?", c.strip())
                           for c in s.split("|"))


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _render_table(rows):
    """rows: list of cell lists, first is header."""
    if not rows:
        return ""
    header, body = rows[0], rows[1:]
    if len(header) == 2:
        lines = []
        for r in body:
            if len(r) >= 2:
                lines.append(f"• <b>{r[0].strip(chr(42))}</b>: {r[1]}")
        return "\n".join(lines)
    widths = [max(len(r[i]) if i < len(r) else 0 for r in rows)
              for i in range(len(header))]
    total = sum(widths) + 2 * (len(header) - 1)
    if total <= 42:
        out = []
        for r in rows:
            out.append("  ".join((r[i] if i < len(r) else "").ljust(widths[i])
                                  for i in range(len(header))).rstrip())
        return "<pre>" + "\n".join(out) + "</pre>"
    # too wide for phone: header:value pairs per row
    blocks = []
    for r in body:
        pairs = [f"<b>{header[i]}</b>: {r[i]}" for i in range(min(len(header), len(r)))]
        blocks.append("• " + ", ".join(pairs))
    return "\n".join(blocks)


def _convert_tables(text):
    lines = text.split("\n")
    out, i = [], 0
    while i < len(lines):
        if _is_table_row(lines[i]) and i + 1 < len(lines) and _is_separator(lines[i + 1]):
            rows = [_cells(lines[i])]
            i += 2
            while i < len(lines) and _is_table_row(lines[i]):
                rows.append(_cells(lines[i]))
                i += 1
            out.append(_render_table(rows))
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def to_telegram_html(text: str) -> str:
    if not text:
        return ""
    # stash code blocks / inline code before escaping+conversion
    stash = []

    def keep(html_text):
        stash.append(html_text)
        return f"\x00{len(stash)-1}\x00"

    text = _CODE_BLOCK.sub(lambda m: keep(
        "<pre>" + html.escape(m.group(1).rstrip("\n")) + "</pre>"), text)
    text = _INLINE_CODE.sub(lambda m: keep(
        "<code>" + html.escape(m.group(1)) + "</code>"), text)

    text = html.escape(text, quote=False)
    text = _convert_tables(text)
    text = _LINK.sub(lambda m: f'<a href="{html.escape(m.group(2), quote=True)}">{m.group(1)}</a>', text)
    text = _HEADING.sub(r"<b>\1</b>", text)
    text = _BOLD.sub(lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = _ITALIC_STAR.sub(r"<i>\1</i>", text)
    text = _ITALIC_UNDER.sub(r"<i>\1</i>", text)
    text = _BULLET.sub(r"\1• ", text)
    # restore stashed code
    text = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)
    return text


def strip_markdown(text: str) -> str:
    text = _CODE_BLOCK.sub(r"\1", text)
    text = _INLINE_CODE.sub(r"\1", text)
    text = _LINK.sub(r"\1 (\2)", text)
    text = re.sub(r"\*\*([^*]+)\*\*|__([^_]+)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"\1", text)
    text = re.sub(r"^#{1,6}\s+", "", text, flags=re.M)
    lines = []
    for line in text.split("\n"):
        if _is_separator(line):
            continue
        if _is_table_row(line):
            lines.append(" | ".join(_cells(line)))
        else:
            lines.append(line)
    return "\n".join(lines)
