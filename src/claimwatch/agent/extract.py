"""Markdown citation extraction and in-place link healing helpers (pure stdlib scanner)."""

from __future__ import annotations

import bisect
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from claimwatch.safety.firewall import _matches_conflict, _matches_override
from claimwatch.safety.markdown_blocks import blank_spans, parse_markdown_blocks

_URI_SCHEME_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]{1,}:")
_INLINE_URL_RE = re.compile(r"(?:https?|ftp|file|javascript)://|javascript:", re.IGNORECASE)
SIDECAR_EXTENSIONS: frozenset[str] = frozenset({".txt", ".eml", ".html", ".json", ".csv"})
_REF_USE_RE = re.compile(r"(?<!!)\[([^\[\]\n]+)\]\[([^\[\]\n]*)\]")
_FOOTNOTE_USE_RE = re.compile(r"\[\^([^\[\]\n]+)\]")


@dataclass(frozen=True)
class ExtractedCitation:
    note_rel_path: str
    line_number: int
    claim: str
    url: str
    anchor_text: str
    kind: str  # inline | reference | bare
    raw_match: str


@dataclass(frozen=True)
class _ScannedSpan:
    kind: str  # inline | ref_def | autolink | bare
    line_number: int
    url: str
    url_start: int
    url_end: int
    outer_start: int
    outer_end: int
    label: str = ""


def _strip_comments_and_code(text: str, *, keep_frontmatter: bool = False) -> str:
    """Use the shared Markdown block parser to blank inert blocks and inline-code URLs/examples."""
    parsed = parse_markdown_blocks(text, include_html_comments=True)
    to_blank = [
        sp for sp in parsed.inert_spans if not (keep_frontmatter and sp.kind == "yaml_frontmatter")
    ]
    for sp in parsed.inline_code_spans:
        norm = unicodedata.normalize("NFKC", sp.text)
        if _INLINE_URL_RE.search(sp.text) or _matches_override(norm) or _matches_conflict(norm):
            to_blank.append(sp)
    return blank_spans(text, to_blank)


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _is_escaped(text: str, idx: int) -> bool:
    backslashes = 0
    pos = idx - 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return (backslashes % 2) == 1


def _skip_hws(text: str, pos: int) -> int:
    n = len(text)
    while pos < n and text[pos] in (" ", "\t"):
        pos += 1
    return pos


def _skip_opt_single_eol_and_hws(text: str, pos: int) -> int:
    pos = _skip_hws(text, pos)
    n = len(text)
    if pos < n and text[pos] == "\r":
        pos += 1
    if pos < n and text[pos] == "\n":
        pos += 1
        pos = _skip_hws(text, pos)
    return pos


def _parse_destination(text: str, pos: int, *, stop_on_close_paren: bool) -> tuple[str, int, int, int] | None:
    """Parse a CommonMark link destination (<dest> or bare dest with balanced parens)."""
    n = len(text)
    if pos >= n:
        return None
    if text[pos] == "<":
        url_start = pos + 1
        if text.find(">", url_start) == -1:
            return None
        i = url_start
        while i < n:
            ch = text[i]
            if ch in ("\n", "\r", "<"):
                return None
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == ">":
                dest = text[url_start:i].replace(r"\>", ">").replace(r"\<", "<").strip()
                if not dest:
                    return None
                return dest, url_start, i, i + 1
            i += 1
        return None

    url_start = pos
    if stop_on_close_paren and text.find(")", url_start) == -1:
        return None
    i = pos
    paren_depth = 0
    while i < n:
        ch = text[i]
        if ch in (" ", "\t", "\n", "\r"):
            break
        if ord(ch) < 32 or ord(ch) == 127:
            break
        if ch == "\\":
            if i + 1 < n and text[i + 1] not in ("\n", "\r"):
                i += 2
                continue
            break
        if ch == "(":
            if paren_depth >= 32:
                return None
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            if paren_depth > 0:
                paren_depth -= 1
                i += 1
                continue
            if stop_on_close_paren:
                break
            return None
        i += 1

    if paren_depth != 0 or i == url_start:
        return None
    raw_dest = text[url_start:i]
    dest = re.sub(r"\\([()\\])", r"\1", raw_dest).strip()
    if not dest:
        return None
    return dest, url_start, i, i


def _parse_title(text: str, pos: int) -> int | None:
    """Parse a quoted/parenthesized CommonMark link title; return end offset or None."""
    n = len(text)
    if pos >= n or text[pos] not in ('"', "'", "("):
        return None
    opener = text[pos]
    closer = ")" if opener == "(" else opener
    i = pos + 1
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if opener == "(" and ch == "(":
            return None
        if ch == "\n":
            # Reject blank lines inside a title
            j = i + 1
            if j < n and text[j] == "\r":
                j += 1
            while j < n and text[j] in (" ", "\t"):
                j += 1
            if j < n and text[j] == "\n":
                return None
        if ch == closer:
            return i + 1
        i += 1
    return None


def _overlaps(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    if not ranges:
        return False
    idx = bisect.bisect_right(ranges, (start, sys.maxsize))
    if idx > 0 and ranges[idx - 1][1] > start:
        return True
    if idx < len(ranges) and ranges[idx][0] < end:
        return True
    return False


def _add_blocked(ranges: list[tuple[int, int]], start: int, end: int) -> None:
    bisect.insort(ranges, (start, end))


def _precompute_bracket_pairs(text: str) -> dict[int, int]:
    """Match balanced [...] pairs per paragraph in a single O(n) pass."""
    pairs: dict[int, int] = {}
    stack: list[int] = []
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "\n":
            k = i + 1
            if k < n and text[k] == "\r":
                k += 1
            while k < n and text[k] in (" ", "\t"):
                k += 1
            if k < n and text[k] == "\n":
                stack.clear()
            i += 1
            continue
        if ch == "[":
            stack.append(i)
        elif ch == "]" and stack:
            pairs[stack.pop()] = i
        i += 1
    return pairs


def _scan_ref_defs(cleaned: str) -> list[_ScannedSpan]:
    """Scan CommonMark link reference and footnote definitions."""
    spans: list[_ScannedSpan] = []
    n = len(cleaned)
    pos = 0
    while pos < n:
        line_start = pos
        line_end = cleaned.find("\n", pos)
        next_pos = line_end + 1 if line_end != -1 else n

        i = line_start
        indent = 0
        while i < n and indent < 3 and cleaned[i] == " ":
            indent += 1
            i += 1
        if i >= n or cleaned[i] != "[":
            pos = next_pos
            continue

        # Read label inside [...]
        lbl_start = i + 1
        j = lbl_start
        found_close = False
        while j < n and (j - lbl_start) <= 999:
            ch = cleaned[j]
            if ch == "\\" and j + 1 < n:
                j += 2
                continue
            if ch == "[":
                break
            if ch == "]":
                found_close = True
                break
            if ch == "\n":
                k = j + 1
                while k < n and cleaned[k] in (" ", "\t", "\r"):
                    k += 1
                if k >= n or cleaned[k] == "\n":
                    break
            j += 1

        if not found_close:
            pos = next_pos
            continue
        label = cleaned[lbl_start:j].strip()
        if not label or j + 1 >= n or cleaned[j + 1] != ":":
            pos = next_pos
            continue

        dest_pos = _skip_opt_single_eol_and_hws(cleaned, j + 2)
        parsed_dest = _parse_destination(cleaned, dest_pos, stop_on_close_paren=False)
        if parsed_dest is None:
            pos = next_pos
            continue
        dest, url_start, url_end, after_dest = parsed_dest
        if not _URI_SCHEME_RE.match(dest):
            pos = next_pos
            continue

        # Optional title on same line or next line after whitespace
        outer_end = after_dest
        ws_after = _skip_hws(cleaned, after_dest)
        has_eol_before_title = False
        t_pos = ws_after
        if t_pos < n and cleaned[t_pos] in ("\r", "\n"):
            has_eol_before_title = True
            t_pos = _skip_opt_single_eol_and_hws(cleaned, t_pos)

        title_end: int | None = None
        if t_pos > after_dest and t_pos < n and cleaned[t_pos] in ('"', "'", "("):
            cand = _parse_title(cleaned, t_pos)
            if cand is not None:
                after_title = _skip_hws(cleaned, cand)
                if after_title >= n or cleaned[after_title] in ("\r", "\n"):
                    title_end = cand
        if title_end is not None:
            outer_end = title_end
        elif not has_eol_before_title:
            after_same = _skip_hws(cleaned, after_dest)
            if after_same < n and cleaned[after_same] not in ("\r", "\n"):
                pos = next_pos
                continue

        spans.append(
            _ScannedSpan(
                kind="ref_def",
                line_number=_line_number_at(cleaned, line_start),
                url=dest,
                url_start=url_start,
                url_end=url_end,
                outer_start=i,
                outer_end=outer_end,
                label=label,
            )
        )
        # Advance past consumed lines (important for multiline ref defs)
        nl_after = cleaned.find("\n", outer_end)
        pos = nl_after + 1 if nl_after != -1 else n
    return spans


def _scan_inline_links(cleaned: str, blocked: list[tuple[int, int]]) -> list[_ScannedSpan]:
    """Scan CommonMark inline links [text](dest [title]) with balanced parens and <> destinations."""
    spans: list[_ScannedSpan] = []
    bracket_pairs = _precompute_bracket_pairs(cleaned)
    n = len(cleaned)
    i = 0
    while i < n:
        if _overlaps(i, i + 1, blocked):
            i += 1
            continue
        if cleaned[i] != "[" or _is_escaped(cleaned, i):
            i += 1
            continue
        # Skip images: ![alt](url) when '!' is not escaped
        if i > 0 and cleaned[i - 1] == "!" and not _is_escaped(cleaned, i - 1):
            i += 1
            continue

        j = bracket_pairs.get(i)
        if j is None or j + 1 >= n or cleaned[j + 1] != "(":
            i += 1
            continue

        anchor = cleaned[i + 1 : j].strip()
        dest_start = _skip_opt_single_eol_and_hws(cleaned, j + 2)
        if dest_start >= n:
            i += 1
            continue
        if cleaned[dest_start] != "<" and _URI_SCHEME_RE.match(cleaned, dest_start) is None:
            i += 1
            continue
        parsed_dest = _parse_destination(cleaned, dest_start, stop_on_close_paren=True)
        if parsed_dest is None:
            i += 1
            continue
        dest, url_start, url_end, after_dest = parsed_dest
        if not _URI_SCHEME_RE.match(dest):
            i += 1
            continue

        after_ws = _skip_opt_single_eol_and_hws(cleaned, after_dest)
        close_pos = after_ws
        if after_ws > after_dest and after_ws < n and cleaned[after_ws] in ('"', "'", "("):
            title_end = _parse_title(cleaned, after_ws)
            if title_end is None:
                i += 1
                continue
            close_pos = _skip_opt_single_eol_and_hws(cleaned, title_end)

        if close_pos >= n or cleaned[close_pos] != ")":
            i += 1
            continue

        outer_end = close_pos + 1
        spans.append(
            _ScannedSpan(
                kind="inline",
                line_number=_line_number_at(cleaned, i),
                url=dest,
                url_start=url_start,
                url_end=url_end,
                outer_start=i,
                outer_end=outer_end,
                label=anchor,
            )
        )
        _add_blocked(blocked, i, outer_end)
        i = outer_end
    return spans


def _scan_autolinks(cleaned: str, blocked: list[tuple[int, int]]) -> list[_ScannedSpan]:
    spans: list[_ScannedSpan] = []
    n = len(cleaned)
    i = 0
    while i < n:
        if _overlaps(i, i + 1, blocked):
            i += 1
            continue
        if cleaned[i] != "<" or _is_escaped(cleaned, i):
            i += 1
            continue
        close = cleaned.find(">", i + 1)
        if close == -1:
            break
        inner = cleaned[i + 1 : close]
        if any(c in inner for c in (" ", "\t", "\n", "\r", "<")) or not _INLINE_URL_RE.match(inner):
            i += 1
            continue
        url_str = inner.strip()
        outer_end = close + 1
        spans.append(
            _ScannedSpan(
                kind="autolink",
                line_number=_line_number_at(cleaned, i),
                url=url_str,
                url_start=i + 1,
                url_end=close,
                outer_start=i,
                outer_end=outer_end,
            )
        )
        _add_blocked(blocked, i, outer_end)
        i = outer_end
    return spans


_BARE_START_RE = re.compile(r"(?<![(\[<\"'=A-Za-z0-9])https?://", re.IGNORECASE)


def _scan_bare_urls(cleaned: str, blocked: list[tuple[int, int]]) -> list[_ScannedSpan]:
    spans: list[_ScannedSpan] = []
    n = len(cleaned)
    for m in _BARE_START_RE.finditer(cleaned):
        start = m.start()
        if _overlaps(start, m.end(), blocked):
            continue
        i = m.end()
        paren_depth = 0
        while i < n:
            ch = cleaned[i]
            if ch in (" ", "\t", "\n", "\r", "<", ">", "[", "]", '"', "'"):
                break
            if ch == "(":
                paren_depth += 1
                i += 1
                continue
            if ch == ")":
                if paren_depth > 0:
                    paren_depth -= 1
                    i += 1
                    continue
                break
            i += 1
        while i > m.end() and cleaned[i - 1] in ".,;:!?":
            i -= 1
        url_str = cleaned[start:i]
        if url_str:
            spans.append(
                _ScannedSpan(
                    kind="bare",
                    line_number=_line_number_at(cleaned, start),
                    url=url_str,
                    url_start=start,
                    url_end=i,
                    outer_start=start,
                    outer_end=i,
                )
            )
            _add_blocked(blocked, start, i)
    return spans


def _scan_all_links(cleaned: str) -> tuple[list[_ScannedSpan], list[_ScannedSpan], list[_ScannedSpan], list[_ScannedSpan]]:
    """Scan cleaned Markdown text returning (ref_defs, inline_links, autolinks, bare_urls)."""
    ref_defs = _scan_ref_defs(cleaned)
    blocked: list[tuple[int, int]] = sorted((sp.outer_start, sp.outer_end) for sp in ref_defs)
    inline_links = _scan_inline_links(cleaned, blocked)
    autolinks = _scan_autolinks(cleaned, blocked)
    bare_urls = _scan_bare_urls(cleaned, blocked)
    return ref_defs, inline_links, autolinks, bare_urls


def _clean_claim_sentence(line: str) -> str:
    """Turn a Markdown line into a readable claim string without link or title-attribute syntax."""
    ref_defs, inline_links, autolinks, bare_urls = _scan_all_links(line)
    # Remove/replace inline links and ref defs by span offset from right to left
    replacements: list[tuple[int, int, str]] = []
    for sp in ref_defs:
        replacements.append((sp.outer_start, sp.outer_end, sp.label))
    for sp in inline_links:
        replacements.append((sp.outer_start, sp.outer_end, sp.label))
    for sp in autolinks:
        replacements.append((sp.outer_start, sp.outer_end, ""))
    for sp in bare_urls:
        replacements.append((sp.outer_start, sp.outer_end, ""))

    text = line
    for start, end, repl in sorted(replacements, key=lambda item: item[0], reverse=True):
        text = text[:start] + repl + text[end:]

    text = _REF_USE_RE.sub(r"\1", text)
    text = _FOOTNOTE_USE_RE.sub("", text)
    text = re.sub(r"^[\s>#*-]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


_FM_OPEN_RE = re.compile(r"^\ufeff?---[ \t]*\r?\n")
_FM_CLOSE_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*\r?$", re.MULTILINE)
_FM_KV_RE = re.compile(r"^([A-Za-z0-9_-]+)[ \t]*:[ \t]*(.*)$")


def parse_frontmatter_sources(
    markdown_text: str,
    keys: tuple[str, ...] | list[str] = (),
) -> tuple[str, int, list[tuple[int, str, str, str]], str]:
    """Minimal stdlib key:value frontmatter parser (no YAML dependency).

    Returns (raw_frontmatter_text, end_offset_in_markdown, matching_entries, body_claim_hint),
    where matching_entries contains (line_number, key, clean_value, raw_value).
    """
    m_open = _FM_OPEN_RE.match(markdown_text)
    if not m_open:
        return "", 0, [], ""
    rest = markdown_text[m_open.end() :]
    m_close = _FM_CLOSE_RE.search(rest)
    if not m_close:
        return "", 0, [], ""

    fm_raw = rest[: m_close.start()]
    close_line_end = rest.find("\n", m_close.end())
    end_offset = m_open.end() + (close_line_end + 1 if close_line_end != -1 else len(rest))

    allowed = {k.strip().lower() for k in keys if k.strip()}
    entries: list[tuple[int, str, str, str]] = []
    meta_hints: dict[str, str] = {}

    def _strip_quotes_and_comment(val: str) -> str:
        s = val.strip()
        if not s:
            return ""
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
            return s[1:-1].strip()
        hash_idx = s.find(" #")
        if hash_idx != -1:
            s = s[:hash_idx].strip()
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
            return s[1:-1].strip()
        return s

    start_line_no = markdown_text[: m_open.end()].count("\n") + 1
    for idx, raw_line in enumerate(fm_raw.splitlines(), start=start_line_no):
        line_stripped = raw_line.rstrip("\r").strip()
        if not line_stripped or line_stripped.startswith("#"):
            continue
        m_kv = _FM_KV_RE.match(line_stripped)
        if not m_kv:
            continue
        key_raw, val_raw = m_kv.group(1), m_kv.group(2)
        key_low = key_raw.lower()
        clean_val = _strip_quotes_and_comment(val_raw)
        if key_low in {"claim", "title", "summary", "topic"} and clean_val:
            meta_hints[key_low] = clean_val
        if allowed and key_low in allowed and clean_val:
            entries.append((idx, key_raw, clean_val, val_raw.strip()))

    body_text = markdown_text[end_offset:]
    body_hint = ""
    for line in body_text.splitlines():
        cand = _clean_claim_sentence(line)
        if cand:
            body_hint = cand
            break

    claim_hint = (
        meta_hints.get("claim")
        or body_hint
        or meta_hints.get("title")
        or meta_hints.get("summary")
        or meta_hints.get("topic")
        or ""
    )
    if meta_hints.get("title") and body_hint and meta_hints["title"].lower() not in body_hint.lower():
        claim_hint = f"{meta_hints['title']}: {body_hint}"

    return fm_raw, end_offset, entries, claim_hint


def extract_citations(
    markdown_text: str,
    note_rel_path: str,
    *,
    frontmatter_keys: tuple[str, ...] | list[str] | None = None,
    frontmatter_source_text: str | None = None,
) -> list[ExtractedCitation]:
    """Extract (claim, url) pairs from inline links, reference/footnote links, bare URLs, and optional frontmatter."""
    cleaned = _strip_comments_and_code(markdown_text)
    fm_entries: list[tuple[int, str, str, str]] = []
    fm_claim_hint = ""
    if frontmatter_keys:
        fm_src = frontmatter_source_text if frontmatter_source_text is not None else markdown_text
        _, fm_end, fm_entries, fm_claim_hint = parse_frontmatter_sources(fm_src, frontmatter_keys)
        if fm_end > 0 and frontmatter_source_text is None:
            fm_prefix = "".join("\n" if ch == "\n" else (" " if ch != "\r" else "\r") for ch in cleaned[:fm_end])
            cleaned = fm_prefix + cleaned[fm_end:]

    lines = [ln.rstrip("\r") for ln in cleaned.split("\n")]
    ref_defs_spans, inline_spans, autolink_spans, bare_spans = _scan_all_links(cleaned)

    results: list[ExtractedCitation] = []
    seen_spans: set[tuple[int, str]] = set()

    # 1. Index reference / footnote definitions
    ref_defs: dict[str, tuple[str, int]] = {}
    ref_def_lines: set[int] = set()
    for sp in ref_defs_spans:
        lbl = sp.label.lower()
        ref_defs[lbl] = (sp.url, sp.line_number)
        if lbl.startswith("^"):
            ref_defs[lbl[1:]] = (sp.url, sp.line_number)
        ref_def_lines.add(sp.line_number)

    # Map reference uses back to their claiming line
    used_refs: set[str] = set()
    for idx, line in enumerate(lines, start=1):
        if idx in ref_def_lines:
            continue
        claim_text = _clean_claim_sentence(line)
        for m in _REF_USE_RE.finditer(line):
            anchor = m.group(1).strip()
            label = (m.group(2) or m.group(1)).strip().lower()
            if label in ref_defs:
                url, _ = ref_defs[label]
                used_refs.add(label)
                key = (idx, url)
                if key not in seen_spans:
                    seen_spans.add(key)
                    results.append(
                        ExtractedCitation(
                            note_rel_path=note_rel_path,
                            line_number=idx,
                            claim=claim_text or anchor,
                            url=url,
                            anchor_text=anchor,
                            kind="reference",
                            raw_match=m.group(0),
                        )
                    )
        for m in _FOOTNOTE_USE_RE.finditer(line):
            label = m.group(1).strip().lower()
            if label in ref_defs:
                url, _ = ref_defs[label]
                used_refs.add(label)
                used_refs.add(f"^{label}")
                key = (idx, url)
                if key not in seen_spans:
                    seen_spans.add(key)
                    results.append(
                        ExtractedCitation(
                            note_rel_path=note_rel_path,
                            line_number=idx,
                            claim=claim_text,
                            url=url,
                            anchor_text=f"[^{m.group(1)}]",
                            kind="reference",
                            raw_match=m.group(0),
                        )
                    )

    # 2. Inline links, autolinks, and bare URLs
    def _line_claim(line_no: int, fallback: str) -> str:
        raw_line = lines[line_no - 1] if 0 < line_no <= len(lines) else ""
        cleaned_claim = _clean_claim_sentence(raw_line)
        return cleaned_claim or fallback

    for sp in inline_spans:
        key = (sp.line_number, sp.url)
        if key not in seen_spans:
            seen_spans.add(key)
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=sp.line_number,
                    claim=_line_claim(sp.line_number, sp.label or sp.url),
                    url=sp.url,
                    anchor_text=sp.label,
                    kind="inline",
                    raw_match=cleaned[sp.outer_start : sp.outer_end],
                )
            )

    for sp in autolink_spans:
        key = (sp.line_number, sp.url)
        if key not in seen_spans:
            seen_spans.add(key)
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=sp.line_number,
                    claim=_line_claim(sp.line_number, sp.url),
                    url=sp.url,
                    anchor_text="",
                    kind="bare",
                    raw_match=cleaned[sp.outer_start : sp.outer_end],
                )
            )

    for sp in bare_spans:
        key = (sp.line_number, sp.url)
        if key not in seen_spans:
            seen_spans.add(key)
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=sp.line_number,
                    claim=_line_claim(sp.line_number, sp.url),
                    url=sp.url,
                    anchor_text="",
                    kind="bare",
                    raw_match=cleaned[sp.outer_start : sp.outer_end],
                )
            )

    # 3. Any unreferenced reference definitions
    for sp in ref_defs_spans:
        label = sp.label.lower()
        if label.startswith("^") and label[1:] in used_refs:
            continue
        if label in used_refs:
            continue
        key = (sp.line_number, sp.url)
        if key not in seen_spans:
            seen_spans.add(key)
            raw_line = lines[sp.line_number - 1] if 0 < sp.line_number <= len(lines) else ""
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=sp.line_number,
                    claim=_clean_claim_sentence(raw_line) or sp.label,
                    url=sp.url,
                    anchor_text=sp.label,
                    kind="reference",
                    raw_match=cleaned[sp.outer_start : sp.outer_end],
                )
            )

    # 4. Optional frontmatter key: value sources (--frontmatter-keys)
    for fm_line, fm_key, fm_url, fm_raw_val in fm_entries:
        key = (fm_line, fm_url)
        if key not in seen_spans:
            seen_spans.add(key)
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=fm_line,
                    claim=fm_claim_hint or fm_key,
                    url=fm_url,
                    anchor_text=fm_key,
                    kind="frontmatter",
                    raw_match=f"{fm_key}: {fm_raw_val}",
                )
            )

    return results


def _find_frontmatter_url_spans(markdown_text: str, target_url: str) -> list[tuple[int, int, int]]:
    """Return exact (url_start, url_end, after_closing_quote_offset) spans inside leading frontmatter lines."""
    m_open = _FM_OPEN_RE.match(markdown_text)
    if not m_open or not target_url:
        return []
    rest = markdown_text[m_open.end() :]
    m_close = _FM_CLOSE_RE.search(rest)
    if not m_close:
        return []
    fm_start = m_open.end()
    fm_end = fm_start + m_close.start()
    spans: list[tuple[int, int, int]] = []
    pos = fm_start
    for raw_line in markdown_text[fm_start:fm_end].splitlines(keepends=True):
        line_no_eol = raw_line.rstrip("\r\n")
        m_kv = _FM_KV_RE.match(line_no_eol.strip())
        if m_kv:
            idx = line_no_eol.find(target_url)
            if idx != -1:
                u_start = pos + idx
                u_end = u_start + len(target_url)
                trail = u_end
                if trail < pos + len(line_no_eol) and markdown_text[trail] in {'"', "'"}:
                    trail += 1
                spans.append((u_start, u_end, trail))
        pos += len(raw_line)
    return spans


def replace_citation_url(
    markdown_text: str,
    old_url: str,
    new_url: str,
    *,
    allow_frontmatter: bool = False,
) -> tuple[str, bool]:
    """Replace active occurrences of old_url with new_url, preserving inert spans, formatting, and EOL/BOM."""
    if not old_url or old_url == new_url or old_url not in markdown_text:
        return markdown_text, False

    cleaned = _strip_comments_and_code(markdown_text, keep_frontmatter=allow_frontmatter)
    _, fm_end, _, _ = parse_frontmatter_sources(markdown_text, ()) if allow_frontmatter else ("", 0, [], "")
    ref_defs, inline_links, autolinks, bare_urls = _scan_all_links(cleaned)
    matches = [sp for sp in [*ref_defs, *inline_links, *autolinks, *bare_urls] if sp.url == old_url]
    fm_spans = _find_frontmatter_url_spans(markdown_text, old_url) if allow_frontmatter else []
    if not matches and not fm_spans:
        return markdown_text, False

    eol = "\r\n" if "\r\n" in markdown_text else "\n"
    comment = f"<!-- was: {old_url} -->"
    edits: list[tuple[int, int, str]] = []
    seen_url_starts: set[int] = set()

    for u_start, u_end, trail in fm_spans:
        seen_url_starts.add(u_start)
        edits.append(
            (u_start, trail, f"{new_url}{markdown_text[u_end:trail]} # was: {old_url}")
        )

    for sp in matches:
        if sp.url_start in seen_url_starts:
            continue
        if fm_end > 0 and sp.url_end <= fm_end:
            trail_end = sp.outer_end
            if trail_end < len(markdown_text) and markdown_text[trail_end] in {'"', "'"}:
                trail_end += 1
            edits.append(
                (sp.url_start, trail_end, f"{new_url}{markdown_text[sp.url_end:trail_end]} # was: {old_url}")
            )
        elif sp.kind == "ref_def":
            edits.append(
                (sp.url_start, sp.outer_end, f"{new_url}{markdown_text[sp.url_end:sp.outer_end]}{eol}{comment}")
            )
        else:
            edits.append(
                (sp.url_start, sp.outer_end, f"{new_url}{markdown_text[sp.url_end:sp.outer_end]} {comment}")
            )

    updated = markdown_text
    for s_pos, e_pos, repl in sorted(edits, key=lambda item: item[0], reverse=True):
        updated = updated[:s_pos] + repl + updated[e_pos:]
    return updated, bool(edits)


def add_archived_citation_link(
    markdown_text: str,
    original_url: str,
    snapshot_url: str,
    *,
    allow_frontmatter: bool = False,
) -> tuple[str, bool]:
    """Keep original_url intact and insert `([archived](snapshot_url))` adjacent to active occurrences."""
    if not original_url or not snapshot_url or original_url == snapshot_url:
        return markdown_text, False
    if original_url not in markdown_text or snapshot_url in markdown_text:
        return markdown_text, False

    cleaned = _strip_comments_and_code(markdown_text, keep_frontmatter=allow_frontmatter)
    ref_defs, inline_links, autolinks, bare_urls = _scan_all_links(cleaned)
    direct_matches = [sp for sp in [*inline_links, *autolinks, *bare_urls] if sp.url == original_url]
    ref_matches = [sp for sp in ref_defs if sp.url == original_url]
    fm_spans = _find_frontmatter_url_spans(markdown_text, original_url) if allow_frontmatter else []
    if not direct_matches and not ref_matches and not fm_spans:
        return markdown_text, False

    eol = "\r\n" if "\r\n" in markdown_text else "\n"
    suffix = f" ([archived]({snapshot_url}))"
    updated = markdown_text

    # Apply direct span insertions right-to-left
    insert_offsets: list[tuple[int, str]] = [(sp.outer_end, suffix) for sp in direct_matches]
    seen_ends = {sp.outer_end for sp in direct_matches}
    for _, u_end, trail in fm_spans:
        if u_end not in seen_ends and trail not in seen_ends:
            insert_offsets.append((trail, f" # archived: {snapshot_url}"))

    # For reference definitions, prefer adjacent insertion right after matching [text][label] uses
    matching_labels = {sp.label.lower() for sp in ref_matches}
    matched_ref_uses: set[str] = set()
    if matching_labels:
        for m in _REF_USE_RE.finditer(cleaned):
            lbl = (m.group(2) or m.group(1)).strip().lower()
            if lbl in matching_labels:
                insert_offsets.append((m.end(), suffix))
                matched_ref_uses.add(lbl)
        for sp in ref_matches:
            if sp.label.lower() not in matched_ref_uses:
                insert_offsets.append((sp.outer_end, f"{eol}Archived snapshot: ([archived]({snapshot_url}))"))

    for pos, text_to_insert in sorted(insert_offsets, key=lambda item: item[0], reverse=True):
        updated = updated[:pos] + text_to_insert + updated[pos:]
    return updated, bool(insert_offsets)


_WATCH_IGNORED_SUFFIXES: frozenset[str] = frozenset(
    {".swp", ".swo", ".swn", ".tmp", ".temp", ".bak", ".part", ".crdownload", ".partial"}
)


def is_ignored_watch_path(rel_path: Path) -> bool:
    """Return True for editor swap/temp/sync files, dotfiles, and hidden dot-folders."""
    parts = rel_path.parts
    if not parts:
        return True
    if any(part.startswith(".") for part in parts):
        return True
    name = parts[-1]
    lower = name.lower()
    if lower in {"thumbs.db", "desktop.ini", "4913"}:
        return True
    if name.endswith("~") or (name.startswith("#") and name.endswith("#")):
        return True
    if name.startswith(("~$", ".~lock.", "~syncthing~")) or ".syncthing." in lower:
        return True
    if Path(lower).suffix in _WATCH_IGNORED_SUFFIXES:
        return True
    return False


def _has_symlink_component(root: Path, rel: Path) -> bool:
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            return True
    return False


def scan_vault_inputs(vault_dir: Path, *, include_sidecars: bool = False) -> tuple[list[Path], list[Path]]:
    """Return sorted (markdown_notes, sidecar_files), skipping symlinks, dot-folders, editor temp files, & archive/quarantine."""
    excluded_dirs = {"archive", "quarantine", "node_modules"}
    notes: list[Path] = []
    sidecars: list[Path] = []
    for path in vault_dir.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(vault_dir)
        if _has_symlink_component(vault_dir, rel):
            continue
        rel_dir_parts = rel.parts[:-1]
        if any(part.startswith(".") or part in excluded_dirs for part in rel_dir_parts):
            continue
        if is_ignored_watch_path(rel):
            continue
        suffix = path.suffix.lower()
        if suffix == ".md":
            notes.append(path)
        elif include_sidecars and suffix in SIDECAR_EXTENSIONS:
            sidecars.append(path)
    return sorted(notes), sorted(sidecars)


def scan_vault_markdown(vault_dir: Path) -> list[Path]:
    """Return sorted Markdown notes inside vault_dir, skipping hidden dot-dirs and archive/quarantine."""
    notes, _ = scan_vault_inputs(vault_dir, include_sidecars=False)
    return notes
