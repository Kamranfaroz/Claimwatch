"""Shared stdlib Markdown block parser used by firewall, citation extractor, and LLM prompts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
_BLOCKQUOTE_LINE_RE = re.compile(r"^[ ]{0,3}>")


@dataclass(frozen=True)
class MarkdownSpan:
    kind: str  # yaml_frontmatter | fenced_code | blockquote | inline_code | html_comment
    start: int
    end: int
    start_line: int
    end_line: int
    text: str


@dataclass(frozen=True)
class ParsedMarkdown:
    original: str
    active_text: str
    inert_spans: tuple[MarkdownSpan, ...]
    inline_code_spans: tuple[MarkdownSpan, ...]
    has_unclosed_fence: bool = False
    unclosed_fence_line: int | None = None


@dataclass(frozen=True)
class _LineInfo:
    line_no: int
    start: int
    end: int
    body: str


def _split_lines_with_offsets(text: str) -> list[_LineInfo]:
    """Split text into lines keeping exact character offsets for LF and CRLF."""
    lines: list[_LineInfo] = []
    pos = 0
    line_no = 1
    n = len(text)
    while pos < n:
        nl = text.find("\n", pos)
        if nl == -1:
            body = text[pos:]
            if body.endswith("\r"):
                body = body[:-1]
            lines.append(_LineInfo(line_no=line_no, start=pos, end=n, body=body))
            break
        body_end = nl - 1 if (nl > pos and text[nl - 1] == "\r") else nl
        lines.append(_LineInfo(line_no=line_no, start=pos, end=nl + 1, body=text[pos:body_end]))
        pos = nl + 1
        line_no += 1
    return lines


def blank_spans(text: str, spans: Sequence[MarkdownSpan]) -> str:
    """Replace all non-newline characters inside spans with spaces, keeping line numbers identical."""
    if not spans or not text:
        return text
    buf = list(text)
    n = len(buf)
    for sp in spans:
        lo = max(0, sp.start)
        hi = min(n, sp.end)
        for i in range(lo, hi):
            if buf[i] not in ("\n", "\r"):
                buf[i] = " "
    return "".join(buf)


def _overlaps_any(start: int, end: int, ranges: Sequence[tuple[int, int]]) -> bool:
    for r_start, r_end in ranges:
        if start < r_end and end > r_start:
            return True
    return False


def _scan_inline_code(
    text: str,
    lines: list[_LineInfo],
    blocked_ranges: list[tuple[int, int]],
) -> list[MarkdownSpan]:
    """Find closed inline backtick code spans inside unblocked paragraph text."""
    # Identify blank-line offsets so an unclosed backtick cannot pair across paragraphs.
    line_idx_by_offset: list[int] = []
    for idx, li in enumerate(lines):
        for _ in range(li.start, li.end):
            line_idx_by_offset.append(idx)

    blank_line_indices = {idx for idx, li in enumerate(lines) if not li.body.strip()}

    spans: list[MarkdownSpan] = []
    n = len(text)
    # Pre-index the last backtick-run position per length so unclosed runs fail in O(1).
    last_run_by_len: dict[int, int] = {}
    scan_i = 0
    while scan_i < n:
        if text[scan_i] == "`":
            rlen = 0
            while scan_i + rlen < n and text[scan_i + rlen] == "`":
                rlen += 1
            last_run_by_len[rlen] = scan_i
            scan_i += rlen
        else:
            scan_i += 1

    i = 0
    while i < n:
        if text[i] != "`" or _overlaps_any(i, i + 1, blocked_ranges):
            i += 1
            continue

        tick_len = 0
        while i + tick_len < n and text[i + tick_len] == "`":
            tick_len += 1
        if last_run_by_len.get(tick_len, -1) <= i:
            i += tick_len
            continue

        open_line_idx = line_idx_by_offset[i] if i < len(line_idx_by_offset) else 0
        j = i + tick_len
        found_end: int | None = None
        while j < n:
            if j < len(line_idx_by_offset):
                cur_line_idx = line_idx_by_offset[j]
                if cur_line_idx in blank_line_indices and cur_line_idx > open_line_idx:
                    break
            if _overlaps_any(j, j + 1, blocked_ranges):
                break
            if text[j] == "`":
                close_len = 0
                while j + close_len < n and text[j + close_len] == "`":
                    close_len += 1
                if close_len == tick_len:
                    found_end = j + close_len
                    break
                j += close_len
                continue
            j += 1

        if found_end is not None:
            start_line = lines[open_line_idx].line_no if lines else 1
            end_idx = line_idx_by_offset[found_end - 1] if (found_end - 1) < len(line_idx_by_offset) else open_line_idx
            end_line = lines[end_idx].line_no if lines else start_line
            spans.append(
                MarkdownSpan(
                    kind="inline_code",
                    start=i,
                    end=found_end,
                    start_line=start_line,
                    end_line=end_line,
                    text=text[i:found_end],
                )
            )
            i = found_end
        else:
            i += tick_len

    return spans


def parse_markdown_blocks(text: str, *, include_html_comments: bool = False) -> ParsedMarkdown:
    """Parse YAML frontmatter, fenced code, blockquotes, inline code, and optional HTML comments."""
    if not text:
        return ParsedMarkdown(original=text, active_text=text, inert_spans=(), inline_code_spans=())

    lines = _split_lines_with_offsets(text)
    inert: list[MarkdownSpan] = []
    idx = 0
    total_lines = len(lines)
    has_unclosed_fence = False
    unclosed_fence_line: int | None = None

    # 1. Leading closed YAML frontmatter
    if total_lines >= 2:
        first_body = lines[0].body.lstrip("\ufeff").strip()
        if first_body == "---":
            close_idx: int | None = None
            for scan_idx in range(1, total_lines):
                candidate = lines[scan_idx].body.strip()
                if candidate in ("---", "..."):
                    close_idx = scan_idx
                    break
            if close_idx is not None:
                start_off = lines[0].start
                end_off = lines[close_idx].end
                inert.append(
                    MarkdownSpan(
                        kind="yaml_frontmatter",
                        start=start_off,
                        end=end_off,
                        start_line=lines[0].line_no,
                        end_line=lines[close_idx].line_no,
                        text=text[start_off:end_off],
                    )
                )
                idx = close_idx + 1

    # 2. Closed code fences and contiguous blockquotes
    while idx < total_lines:
        li = lines[idx]
        m_fence = _FENCE_OPEN_RE.match(li.body)
        if m_fence:
            fence_seq = m_fence.group(1)
            info = m_fence.group(2)
            # CommonMark: backtick info strings cannot contain backticks (that's inline code).
            if not (fence_seq[0] == "`" and "`" in info):
                close_re = re.compile(rf"^[ ]{{0,3}}{re.escape(fence_seq[0])}{{{len(fence_seq)},}}[ \t]*$")
                close_idx = None
                for scan_idx in range(idx + 1, total_lines):
                    if close_re.match(lines[scan_idx].body):
                        close_idx = scan_idx
                        break
                if close_idx is not None:
                    start_off = li.start
                    end_off = lines[close_idx].end
                    inert.append(
                        MarkdownSpan(
                            kind="fenced_code",
                            start=start_off,
                            end=end_off,
                            start_line=li.line_no,
                            end_line=lines[close_idx].line_no,
                            text=text[start_off:end_off],
                        )
                    )
                    idx = close_idx + 1
                    continue
                if not has_unclosed_fence:
                    has_unclosed_fence = True
                    unclosed_fence_line = li.line_no
                # Unclosed fence is NOT inert — advance one line cleanly.
                idx += 1
                continue

        if _BLOCKQUOTE_LINE_RE.match(li.body):
            start_idx = idx
            while idx + 1 < total_lines and _BLOCKQUOTE_LINE_RE.match(lines[idx + 1].body):
                idx += 1
            start_off = lines[start_idx].start
            end_off = lines[idx].end
            inert.append(
                MarkdownSpan(
                    kind="blockquote",
                    start=start_off,
                    end=end_off,
                    start_line=lines[start_idx].line_no,
                    end_line=lines[idx].line_no,
                    text=text[start_off:end_off],
                )
            )
            idx += 1
            continue

        idx += 1

    blocked = [(sp.start, sp.end) for sp in inert]

    # 3. Optional closed HTML comments outside inert spans
    if include_html_comments:
        pos = 0
        while True:
            open_pos = text.find("<!--", pos)
            if open_pos == -1:
                break
            close_pos = text.find("-->", open_pos + 4)
            if close_pos == -1:
                break
            end_pos = close_pos + 3
            if not _overlaps_any(open_pos, end_pos, blocked):
                start_ln = text.count("\n", 0, open_pos) + 1
                end_ln = text.count("\n", 0, end_pos) + 1
                inert.append(
                    MarkdownSpan(
                        kind="html_comment",
                        start=open_pos,
                        end=end_pos,
                        start_line=start_ln,
                        end_line=end_ln,
                        text=text[open_pos:end_pos],
                    )
                )
                blocked.append((open_pos, end_pos))
            pos = end_pos

    inert.sort(key=lambda sp: sp.start)
    inline_spans = _scan_inline_code(text, lines, blocked)
    active = blank_spans(text, inert)
    return ParsedMarkdown(
        original=text,
        active_text=active,
        inert_spans=tuple(inert),
        inline_code_spans=tuple(inline_spans),
        has_unclosed_fence=has_unclosed_fence,
        unclosed_fence_line=unclosed_fence_line,
    )
