"""Verbatim quote and numeric/date/unit grounding checks for citation verification.

Credits:
- Verbatim quote verification and conservative hold-for-review gating take inspiration
  from Durella's quote-backed extraction pattern (reimplemented cleanly here from scratch).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MIN_QUOTE_NON_SPACE_CHARS = 12

_CHAR_FOLD: dict[str, str] = {
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u00a0": " ",
}

_ELLIPSIS_SPLIT_RE = re.compile(r"(?:\.{3,}|\u2026)")

_UNIT_ALIASES: dict[str, str] = {
    "ms": "ms",
    "millisecond": "ms",
    "milliseconds": "ms",
    "s": "s",
    "sec": "s",
    "secs": "s",
    "second": "s",
    "seconds": "s",
    "min": "min",
    "mins": "min",
    "minute": "min",
    "minutes": "min",
    "h": "h",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "b": "b",
    "byte": "b",
    "bytes": "b",
    "kb": "kb",
    "kib": "kb",
    "mb": "mb",
    "mib": "mb",
    "gb": "gb",
    "gib": "gb",
    "tb": "tb",
    "tib": "tb",
    "%": "%",
    "percent": "%",
    "pct": "%",
}

_COMMA_NUM_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_NUM_TOKEN_RE = re.compile(r"(?<![a-z0-9._-])(\d+(?:\.\d+)*)(?:\s*(%|percent|pct|ms|milliseconds?|secs?|seconds?|mins?|minutes?|hrs?|hours?|bytes?|kib|kb|mib|mb|gib|gb|tib|tb|s|h|b))?(?![a-z0-9.])")

_NEGATION_CLAUSE_WORDS: frozenset[str] = frozenset(
    {
        "not",
        "never",
        "no",
        "nor",
        "neither",
        "instead",
        "rather",
        "unlike",
        "whereas",
        "without",
        "except",
        "forbid",
        "forbids",
        "prohibit",
        "prohibits",
        "reject",
        "rejects",
        "replaces",
        "replaced",
        "false",
        "incorrect",
        "wrong",
    }
)

_CLAIM_NEG_MARKERS: frozenset[str] = frozenset(
    {
        "not",
        "never",
        "no",
        "nor",
        "neither",
        "without",
        "forbid",
        "forbids",
        "prohibit",
        "prohibits",
        "cannot",
        "removes",
        "removed",
        "reject",
        "rejects",
    }
)

_EXPLICIT_NEG_VERB_RE = re.compile(
    r"\b(?:does\s+not|do\s+not|did\s+not|must\s+not|cannot|can\s+not|will\s+not|is\s+not|are\s+not)\s+([a-z]{3,})\b"
)


@dataclass(frozen=True)
class GroundingResult:
    ok: bool
    reason: str
    evidence_span: str = ""
    evidence_start: int = -1
    evidence_end: int = -1
    quote_ok: bool = True
    numeric_ok: bool = True


def _fold_text(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text)
    mapped = "".join(_CHAR_FOLD.get(ch, ch) for ch in nfkc)
    return mapped.lower()


def _normalize_plain(text: str) -> str:
    folded = _fold_text(text)
    return " ".join(folded.split())


def _normalize_with_map(text: str) -> tuple[str, list[int], list[int]]:
    """Normalize text like _normalize_plain while mapping normalized indices to original slices."""
    out_chars: list[str] = []
    char_start: list[int] = []
    char_end: list[int] = []

    for orig_idx, raw_ch in enumerate(text):
        nfkc = unicodedata.normalize("NFKC", _CHAR_FOLD.get(raw_ch, raw_ch)).lower()
        for ch in nfkc:
            if ch.isspace():
                if out_chars and out_chars[-1] != " ":
                    out_chars.append(" ")
                    char_start.append(orig_idx)
                    char_end.append(orig_idx + 1)
            else:
                out_chars.append(ch)
                char_start.append(orig_idx)
                char_end.append(orig_idx + 1)

    while out_chars and out_chars[-1] == " ":
        out_chars.pop()
        char_start.pop()
        char_end.pop()

    return "".join(out_chars), char_start, char_end


def verify_verbatim_quote(quote: str, page_text: str) -> tuple[bool, str, int, int, str]:
    """Verify quote fragments exist verbatim in order inside page_text (>= 12 non-space chars)."""
    if not quote or not quote.strip():
        return False, "Missing verbatim quote from source page", -1, -1, ""
    if not page_text or not page_text.strip():
        return False, "Empty page text for quote verification", -1, -1, ""

    raw_fragments = [frag for frag in _ELLIPSIS_SPLIT_RE.split(quote) if frag.strip()]
    norm_fragments = [_normalize_plain(frag) for frag in raw_fragments]
    norm_fragments = [frag for frag in norm_fragments if frag]
    if not norm_fragments:
        return False, "Verbatim quote has no searchable fragments", -1, -1, ""

    non_space_len = sum(len(frag.replace(" ", "")) for frag in norm_fragments)
    if non_space_len < MIN_QUOTE_NON_SPACE_CHARS:
        return (
            False,
            f"Verbatim quote too short ({non_space_len} < {MIN_QUOTE_NON_SPACE_CHARS} non-space chars)",
            -1,
            -1,
            "",
        )

    norm_page, char_start, char_end = _normalize_with_map(page_text)
    if not norm_page:
        return False, "Empty normalized page text", -1, -1, ""

    cursor = 0
    first_start = -1
    last_end = -1
    for idx, frag in enumerate(norm_fragments):
        pos = norm_page.find(frag, cursor)
        if pos == -1:
            return False, "Verbatim quote not found in order inside source page", -1, -1, ""
        if idx == 0:
            first_start = pos
        last_end = pos + len(frag)
        cursor = last_end

    if first_start < 0 or last_end <= first_start or last_end > len(char_end):
        return False, "Invalid evidence span offset mapping", -1, -1, ""

    orig_start = char_start[first_start]
    orig_end = char_end[last_end - 1]
    evidence_span = page_text[orig_start:orig_end].strip()
    return True, "Verbatim quote verified", orig_start, orig_end, evidence_span


@dataclass(frozen=True)
class _NumericItem:
    kind: str  # date | num
    value: str
    unit: str
    start: int
    end: int


def _normalize_numeric_str(raw: str) -> str:
    if "." in raw:
        parts = raw.split(".")
        if len(parts) == 2 and parts[1] == "0":
            return str(int(parts[0]))
        return ".".join(str(int(p)) if p.isdigit() and len(parts) == 1 else p for p in parts)
    try:
        return str(int(raw))
    except ValueError:
        return raw


def _extract_numeric_items(norm_text: str) -> list[_NumericItem]:
    items: list[_NumericItem] = []
    date_spans: list[tuple[int, int]] = []
    for m in _ISO_DATE_RE.finditer(norm_text):
        date_spans.append((m.start(), m.end()))
        items.append(_NumericItem(kind="date", value=m.group(1), unit="", start=m.start(), end=m.end()))

    for m in _NUM_TOKEN_RE.finditer(norm_text):
        s, e = m.start(), m.end()
        if any(s >= ds and e <= de for ds, de in date_spans):
            continue
        raw_val = m.group(1)
        raw_unit = (m.group(2) or "").strip().lower()
        unit = _UNIT_ALIASES.get(raw_unit, raw_unit)
        val = _normalize_numeric_str(raw_val)
        items.append(_NumericItem(kind="num", value=val, unit=unit, start=s, end=e))
    return items


def _clause_window_before(norm_text: str, pos: int) -> list[str]:
    lo = max(0, pos - 70)
    prefix = norm_text[lo:pos]
    for sep in (".", "!", "?", ";", "\n"):
        cut = prefix.rfind(sep)
        if cut != -1:
            prefix = prefix[cut + 1 :]
    return re.findall(r"[a-z0-9]+", prefix)[-6:]


def _item_is_negated(norm_text: str, item: _NumericItem) -> bool:
    words = _clause_window_before(norm_text, item.start)
    return any(w in _NEGATION_CLAUSE_WORDS for w in words)


def check_numeric_date_unit_agreement(claim: str, evidence_text: str) -> tuple[bool, str]:
    """Verify claim numbers, versions, dates, units, and explicit polarity agree with evidence."""
    norm_claim = _COMMA_NUM_RE.sub("", _fold_text(claim))
    norm_ev = _COMMA_NUM_RE.sub("", _fold_text(evidence_text))

    claim_items = _extract_numeric_items(norm_claim)
    ev_items = _extract_numeric_items(norm_ev)

    for c_item in claim_items:
        matches = [
            e_item
            for e_item in ev_items
            if e_item.kind == c_item.kind
            and e_item.value == c_item.value
            and (not c_item.unit or e_item.unit == c_item.unit)
        ]
        if not matches:
            label = f"{c_item.value}{c_item.unit}" if c_item.unit else c_item.value
            return False, f"Numeric/date/unit mismatch: claim specifies '{label}', missing from evidence"

        claim_neg = _item_is_negated(norm_claim, c_item)
        if not claim_neg and all(_item_is_negated(norm_ev, m) for m in matches):
            label = f"{c_item.value}{c_item.unit}" if c_item.unit else c_item.value
            return False, f"Negated/contrasted value in evidence for claim '{label}'"

    # Narrow polarity-reversal guard when a positive claim is negated verbatim in the evidence
    claim_words = set(re.findall(r"[a-z0-9]+", norm_claim))
    if not (claim_words & _CLAIM_NEG_MARKERS):
        for m in _EXPLICIT_NEG_VERB_RE.finditer(norm_ev):
            verb = m.group(1)
            if any(w == verb or w.startswith(verb) for w in claim_words if len(w) >= 3):
                return False, f"Polarity conflict: evidence negates '{verb}'"

    return True, "Numeric, date, unit, and polarity agreement verified"


def verify_grounding(*, claim: str, page_text: str, quote: str) -> GroundingResult:
    """Enforce verbatim quote presence in page_text plus numeric/date/unit agreement."""
    quote_ok, q_reason, orig_start, orig_end, evidence_span = verify_verbatim_quote(quote, page_text)
    if not quote_ok:
        return GroundingResult(
            ok=False,
            reason=q_reason,
            evidence_span="",
            evidence_start=-1,
            evidence_end=-1,
            quote_ok=False,
            numeric_ok=True,
        )

    num_ok, n_reason = check_numeric_date_unit_agreement(claim, evidence_span)
    if not num_ok:
        return GroundingResult(
            ok=False,
            reason=n_reason,
            evidence_span=evidence_span,
            evidence_start=orig_start,
            evidence_end=orig_end,
            quote_ok=True,
            numeric_ok=False,
        )

    return GroundingResult(
        ok=True,
        reason="Verbatim quote and numeric/date/unit grounding verified",
        evidence_span=evidence_span,
        evidence_start=orig_start,
        evidence_end=orig_end,
        quote_ok=True,
        numeric_ok=True,
    )
