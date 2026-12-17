"""Markdown citation extraction and in-place link healing helpers."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from claimwatch.safety.firewall import _matches_conflict, _matches_override
from claimwatch.safety.markdown_blocks import blank_spans, parse_markdown_blocks

_INLINE_LINK_RE = re.compile(r'(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+(?:"[^"]*"|\'[^\']*\'))?\)')
_INLINE_URL_RE = re.compile(r"(?:https?|ftp|file|javascript)://|javascript:", re.IGNORECASE)
_REF_DEF_RE = re.compile(
    r'^\s*\[([^\]]+)\]:\s*(\S+)(?:\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\)))?\s*$',
    re.MULTILINE,
)
SIDECAR_EXTENSIONS: frozenset[str] = frozenset({".txt", ".eml", ".html", ".json", ".csv"})
_REF_USE_RE = re.compile(r"\[([^\]]+)\]\[([^\]]+)\]")
_FOOTNOTE_USE_RE = re.compile(r"\[\^([^\]]+)\]")
_ANGLE_URL_RE = re.compile(r"<((?:https?|ftp|file|javascript)://[^>]+|javascript:[^>]+)>", re.IGNORECASE)
_BARE_URL_RE = re.compile(r"(?<![(\[<\"'=])(https?://[^\s<>)\]]+)")


@dataclass(frozen=True)
class ExtractedCitation:
    note_rel_path: str
    line_number: int
    claim: str
    url: str
    anchor_text: str
    kind: str  # inline | reference | bare
    raw_match: str


def _strip_comments_and_code(text: str) -> str:
    """Use the shared Markdown block parser to blank inert blocks and inline-code URLs/examples."""
    parsed = parse_markdown_blocks(text, include_html_comments=True)
    to_blank = list(parsed.inert_spans)
    for sp in parsed.inline_code_spans:
        norm = unicodedata.normalize("NFKC", sp.text)
        if _INLINE_URL_RE.search(sp.text) or _matches_override(norm) or _matches_conflict(norm):
            to_blank.append(sp)
    return blank_spans(text, to_blank)


def _clean_claim_sentence(line: str) -> str:
    """Turn a Markdown line into a readable claim string without link or title-attribute syntax."""
    text = re.sub(
        r'^\s*\[([^\]]+)\]:\s*\S+(?:\s+(?:"[^"]*"|\'[^\']*\'|\([^)]*\)))?\s*$',
        r"\1",
        line,
    )
    text = _INLINE_LINK_RE.sub(r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\[[^\]]+\]", r"\1", text)
    text = re.sub(r"\[\^[^\]]+\]", "", text)
    text = re.sub(r"<https?://[^>]+>", "", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"^[\s>#*-]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _line_number_at(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def extract_citations(markdown_text: str, note_rel_path: str) -> list[ExtractedCitation]:
    """Extract (claim, url) pairs from inline links, reference/footnote links, and bare URLs."""
    cleaned = _strip_comments_and_code(markdown_text)
    lines = cleaned.splitlines()
    results: list[ExtractedCitation] = []
    seen_spans: set[tuple[int, str]] = set()

    # 1. Collect reference / footnote definitions
    ref_defs: dict[str, tuple[str, int]] = {}
    for match in _REF_DEF_RE.finditer(cleaned):
        label = match.group(1).strip()
        url = match.group(2).strip().rstrip(".,;:")
        line_no = _line_number_at(cleaned, match.start())
        ref_defs[label.lower()] = (url, line_no)
        if label.startswith("^"):
            ref_defs[label[1:].lower()] = (url, line_no)

    # Map reference uses back to their claiming line
    used_refs: set[str] = set()
    for idx, line in enumerate(lines, start=1):
        claim_text = _clean_claim_sentence(line)
        for m in _REF_USE_RE.finditer(line):
            anchor, label = m.group(1).strip(), m.group(2).strip().lower()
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
            if _REF_DEF_RE.match(line):
                continue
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

    # 2. Inline Markdown links and bare/angle URLs per line
    for idx, line in enumerate(lines, start=1):
        if _REF_DEF_RE.match(line):
            continue
        claim_text = _clean_claim_sentence(line)

        for m in _INLINE_LINK_RE.finditer(line):
            anchor = m.group(1).strip()
            url = m.group(2).strip()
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
                        kind="inline",
                        raw_match=m.group(0),
                    )
                )

        line_no_inline = _INLINE_LINK_RE.sub(" ", line)
        for m in _ANGLE_URL_RE.finditer(line_no_inline):
            url = m.group(1).strip()
            key = (idx, url)
            if key not in seen_spans:
                seen_spans.add(key)
                results.append(
                    ExtractedCitation(
                        note_rel_path=note_rel_path,
                        line_number=idx,
                        claim=claim_text or url,
                        url=url,
                        anchor_text="",
                        kind="bare",
                        raw_match=m.group(0),
                    )
                )

        line_no_angle = _ANGLE_URL_RE.sub(" ", line_no_inline)
        for m in _BARE_URL_RE.finditer(line_no_angle):
            url = m.group(1).rstrip(".,;:")
            key = (idx, url)
            if key not in seen_spans:
                seen_spans.add(key)
                results.append(
                    ExtractedCitation(
                        note_rel_path=note_rel_path,
                        line_number=idx,
                        claim=claim_text or url,
                        url=url,
                        anchor_text="",
                        kind="bare",
                        raw_match=url,
                    )
                )

    # 3. Any unreferenced reference definitions
    for label, (url, def_line) in ref_defs.items():
        if label.startswith("^") and label[1:] in used_refs:
            continue
        if label in used_refs:
            continue
        key = (def_line, url)
        if key not in seen_spans:
            seen_spans.add(key)
            raw_line = lines[def_line - 1] if 0 < def_line <= len(lines) else ""
            results.append(
                ExtractedCitation(
                    note_rel_path=note_rel_path,
                    line_number=def_line,
                    claim=_clean_claim_sentence(raw_line) or label,
                    url=url,
                    anchor_text=label,
                    kind="reference",
                    raw_match=raw_line.strip(),
                )
            )

    return results


def replace_citation_url(markdown_text: str, old_url: str, new_url: str) -> tuple[str, bool]:
    """Replace old_url with new_url and record the previous URL in an HTML comment."""
    if old_url not in markdown_text or old_url == new_url:
        return markdown_text, False

    comment = f"<!-- was: {old_url} -->"
    # Inline link: [text](old_url) -> [text](new_url) <!-- was: old_url -->
    inline_pattern = re.compile(r"(\[[^\]]+\]\()" + re.escape(old_url) + r"(\))")
    updated, count = inline_pattern.subn(rf"\g<1>{new_url}\g<2> {comment}", markdown_text)
    if count > 0:
        return updated, True

    # Reference definition or bare URL
    updated = markdown_text.replace(old_url, f"{new_url} {comment}")
    return updated, True


def scan_vault_inputs(vault_dir: Path, *, include_sidecars: bool = False) -> tuple[list[Path], list[Path]]:
    """Return sorted (markdown_notes, sidecar_files), always skipping hidden dot-folders & archive/quarantine."""
    excluded_dirs = {"archive", "quarantine", "node_modules"}
    notes: list[Path] = []
    sidecars: list[Path] = []
    for path in vault_dir.rglob("*"):
        if not path.is_file():
            continue
        rel_dir_parts = path.relative_to(vault_dir).parts[:-1]
        if any(part.startswith(".") or part in excluded_dirs for part in rel_dir_parts):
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
