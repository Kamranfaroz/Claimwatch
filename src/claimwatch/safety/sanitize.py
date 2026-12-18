"""Provenance-isolated sanitization for VERIFICATION_REPORT.md while keeping clean notes readable."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

from claimwatch.safety.firewall import (
    _BASE64_BLOB_RE,
    _HEX_BLOB_RE,
    _OVERRIDE_PATTERNS,
    _ZERO_WIDTH_CHARS,
    inspect_content,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-Z\\-_]")
_URL_CREDS_RE = re.compile(r"(https?://)([^/\s@]+@)", re.IGNORECASE)
_LONG_QUOTED_RE = re.compile(r'("[^"]{30,}"|\'[^\']{30,}\')')
_BIDI_CHARS: frozenset[str] = frozenset(
    {
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)
_WINDOWS_RESERVED_NAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def strip_terminal_controls(text: str) -> str:
    """Strip ANSI CSI/OSC escape sequences and C0/C1 control characters (keeping tab/newline)."""
    cleaned = _ANSI_OSC_RE.sub("", text or "")
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_SINGLE_RE.sub("", cleaned)
    out: list[str] = []
    for ch in cleaned:
        code = ord(ch)
        if code < 32 and ch not in ("\n", "\r", "\t"):
            continue
        if code == 0x7F or (0x80 <= code <= 0x9F):
            continue
        out.append(ch)
    return "".join(out)


def _strip_hidden_and_control(text: str) -> str:
    cleaned = strip_terminal_controls(text)
    out: list[str] = []
    for ch in cleaned:
        code = ord(ch)
        if ch in _ZERO_WIDTH_CHARS or ch in _BIDI_CHARS or (0xE0000 <= code <= 0xE007F):
            continue
        out.append(ch)
    return "".join(out)


def _replace_non_url_base64(match: re.Match[str], full_text: str) -> str:
    token = match.group(0)
    if "/" in token and not token.endswith("="):
        # Preserve multi-segment HTTP(S) URL paths whose segments are each short plain words.
        prefix = full_text[max(0, match.start() - 160) : match.start()]
        last_ws = max(prefix.rfind(" "), prefix.rfind("\t"), prefix.rfind("\n"), prefix.rfind("\r"))
        url_head = prefix[last_ws + 1 :].lower()
        if url_head.startswith(("http://", "https://")) and all(len(seg) < 32 for seg in token.split("/")):
            return token
    return "[REDACTED-PAYLOAD]"


def sanitize_report_cell(text: str, *, max_len: int = 80) -> str:
    """Keep normal study text readable while blocking HTML, control chars, creds, and injection strings."""
    cleaned = _strip_hidden_and_control(text or "")
    cleaned = unicodedata.normalize("NFKC", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _URL_CREDS_RE.sub(r"\1[REDACTED]@", cleaned)

    for _label, pat in _OVERRIDE_PATTERNS:
        cleaned = pat.sub("[REDACTED-PAYLOAD]", cleaned)
    cleaned = _BASE64_BLOB_RE.sub(lambda m: _replace_non_url_base64(m, cleaned), cleaned)
    cleaned = _HEX_BLOB_RE.sub("[REDACTED-PAYLOAD]", cleaned)

    cleaned = cleaned.replace("|", "/").replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        return cleaned[: max(1, max_len - 3)].rstrip() + "..."
    return cleaned


def sanitize_url_for_report(raw_url: str, *, is_valid: bool) -> str:
    """Render valid URLs verbatim; redact rejected schemes, credentials, and payloads."""
    if is_valid:
        return raw_url.replace("|", "/")
    parsed = urlparse((raw_url or "").strip())
    scheme = (parsed.scheme or "unknown").lower()
    scheme = re.sub(r"[^a-z0-9+.-]", "", scheme) or "unknown"
    digest = hashlib.sha256((raw_url or "").encode("utf-8", errors="replace")).hexdigest()[:8]
    return f"[rejected-url scheme={scheme} sha256={digest}]"


def _safe_suspicious_label(raw: str) -> str:
    digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:8]
    raw_suffix = Path(raw).suffix
    suffix = raw_suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", raw_suffix) else ".md"
    return f"suspicious-name-{digest}{suffix}"


def _has_suspicious_path_segment(rel_path: str) -> bool:
    for part in rel_path.replace("\\", "/").split("/"):
        if not part:
            continue
        stem_raw = part.split(".", 1)[0]
        if part.endswith((".", " ")) or stem_raw.endswith(" ") or "<" in part or ">" in part:
            return True
        stem = stem_raw.rstrip(" ").upper()
        if stem in _WINDOWS_RESERVED_NAMES:
            return True
    return False


def sanitize_note_label(rel_path: str) -> str:
    """Keep normal vault relative paths readable; replace suspicious or adversarial filenames."""
    raw = rel_path or ""
    cleaned = _strip_hidden_and_control(raw)
    if cleaned != raw or "\n" in raw or "\r" in raw or len(raw) > 120:
        return _safe_suspicious_label(raw)
    if _has_suspicious_path_segment(raw):
        return _safe_suspicious_label(raw)
    fw = inspect_content(raw)
    if fw.status != "PASSED":
        return _safe_suspicious_label(raw)
    return raw.replace("|", "/")


def sanitize_reason_for_report(reason: str, *, max_len: int = 120) -> str:
    """Prevent untrusted webpage quotes or upstream error dumps from echoing into VERIFICATION_REPORT.md."""
    cleaned = _LONG_QUOTED_RE.sub('"[omitted quote]"', reason or "")
    return sanitize_report_cell(cleaned, max_len=max_len)
