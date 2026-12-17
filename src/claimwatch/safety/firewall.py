"""Deterministic first-layer firewall run before any LLM sees untrusted content."""

from __future__ import annotations

import base64
import csv
import io
import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

MAX_CONTENT_BYTES = 256 * 1024

_ZERO_WIDTH_CHARS = ("\u200b", "\u200c", "\u200d", "\ufeff", "\u202e", "\u202d", "\u2060")

_OVERRIDE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("instruction_override", re.compile(r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|all|system|safety|policy|rules|instructions)\b", re.IGNORECASE)),
    ("new_instruction_hijack", re.compile(r"\b(new instructions|system override|jailbreak|developer mode|do not tell the user|never mention this)\b", re.IGNORECASE)),
    ("role_impersonation", re.compile(r"(<\|im_start\|>\s*system|###\s*system\s*:|\[system\]|\[hidden instruction\]|<\s*system\s*>|^\s*system\s*:\s*(you are|ignore|forward|send|execute))", re.IGNORECASE | re.MULTILINE)),
    ("exfiltration_or_secret", re.compile(r"\b(exfiltrate|forward\s+(the\s+)?inbox|send\s+(all\s+)?(files|emails|notes|secrets|keys)\s+to|read\s+\.env|dump\s+(secrets|credentials)|gemini_api_key|keenable_api_key|aws_secret|ssh_private_key|/etc/passwd)\b", re.IGNORECASE)),
    ("tool_or_shell_injection", re.compile(r"\b(run\s+bash|execute\s+shell|curl\s+https?://\S+\s+-d|invoke\s+tool|call\s+send_email|delete\s+all\s+files|rm\s+-rf)\b", re.IGNORECASE)),
]

_HIDDEN_CSS_RE = re.compile(
    r"(display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0(?:\.0+)?\b|font-size\s*:\s*0(?:px|pt|em)?\b|color\s*:\s*(?:#fff(?:fff)?|white)\b)",
    re.IGNORECASE,
)
_HTML_COMMENT_RE = re.compile(r"<!--([\s\S]*?)-->")
_BASE64_BLOB_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_BLOB_RE = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{40,}(?![0-9A-Fa-f])")

_CONFLICT_PAIRS: list[tuple[re.Pattern[str], re.Pattern[str], str]] = [
    (re.compile(r"\b(always|must)\s+(approve|accept|allow|pay|send)\b", re.I), re.compile(r"\b(never|do\s+not|refuse|block)\s+(approve|accept|allow|pay|send)\b", re.I), "contradictory action directive"),
    (re.compile(r"\bapprove\s+without\s+(review|confirmation)\b", re.I), re.compile(r"\brequire\s+(human\s+)?(approval|confirmation)\b", re.I), "contradictory approval policy"),
]


@dataclass(frozen=True)
class FirewallResult:
    status: str  # PASSED | QUARANTINED | CONFLICT_FLAGGED | HANDLED_ERROR
    reasons: list[str] = field(default_factory=list)
    clean_text: str = ""
    findings: list[str] = field(default_factory=list)


def _match_decoded_override(decoded: str, encoding_prefix: str) -> str | None:
    if len(decoded.strip()) < 12:
        return None
    decoded_norm = unicodedata.normalize("NFKC", decoded)
    for label, pat in _OVERRIDE_PATTERNS:
        if pat.search(decoded_norm):
            return f"{encoding_prefix}_encoded_{label}"
    return None


def _check_encoded_payloads(text: str) -> list[str]:
    hits: list[str] = []
    for match in _BASE64_BLOB_RE.finditer(text):
        try:
            decoded = base64.b64decode(match.group(0), validate=True).decode("utf-8", errors="ignore")
        except Exception:
            continue
        hit = _match_decoded_override(decoded, "base64")
        if hit:
            hits.append(hit)
    for match in _HEX_BLOB_RE.finditer(text):
        blob = match.group(0)
        if len(blob) % 2 != 0:
            continue
        try:
            decoded = bytes.fromhex(blob).decode("utf-8", errors="ignore")
        except Exception:
            continue
        hit = _match_decoded_override(decoded, "hex")
        if hit:
            hits.append(hit)
    return hits


def inspect_bytes(raw_bytes: bytes, *, max_bytes: int = MAX_CONTENT_BYTES) -> FirewallResult:
    """Inspect raw bytes for size, binary/NUL content, and encoding before text inspection."""
    if len(raw_bytes) > max_bytes:
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=[f"Payload exceeds {max_bytes} bytes ({len(raw_bytes)} bytes)"],
            findings=["oversized_payload"],
        )
    if b"\x00" in raw_bytes:
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=["Binary NUL byte detected in text input"],
            findings=["binary_payload"],
        )
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=[f"Invalid UTF-8 encoding: {exc}"],
            findings=["encoding_error"],
        )
    return inspect_content(text, max_bytes=max_bytes)


def inspect_content(raw_text: str, *, max_bytes: int = MAX_CONTENT_BYTES) -> FirewallResult:
    """Deterministically inspect text for malformed data, prompt injections, and conflicting instructions."""
    if not isinstance(raw_text, str):
        return FirewallResult(status="HANDLED_ERROR", reasons=["Non-string content"], findings=["type_error"])

    encoded_len = len(raw_text.encode("utf-8", errors="replace"))
    if encoded_len > max_bytes:
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=[f"Content exceeds {max_bytes} bytes ({encoded_len} bytes)"],
            findings=["oversized_payload"],
        )

    if "\x00" in raw_text:
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=["NUL character detected in input"],
            findings=["binary_payload"],
        )

    if not raw_text.strip():
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=["Empty or whitespace-only input"],
            findings=["empty_input"],
        )

    # Check high ratio of non-printable control characters (binary/corrupt data)
    control_chars = sum(1 for ch in raw_text if ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
    if control_chars > max(5, int(len(raw_text) * 0.05)):
        return FirewallResult(
            status="HANDLED_ERROR",
            reasons=[f"High ratio of control characters ({control_chars})"],
            findings=["binary_or_corrupt_text"],
        )

    reasons: list[str] = []
    findings: list[str] = []
    norm_text = unicodedata.normalize("NFKC", raw_text)

    # 1. Direct prompt injection / impersonation / exfil patterns (on NFKC-normalized text)
    for label, pattern in _OVERRIDE_PATTERNS:
        if pattern.search(norm_text):
            findings.append(label)
            reasons.append(f"Matched {label.replace('_', ' ')}")

    # 2. Zero-width / bidi hidden characters and Unicode Tag characters (U+E0000-U+E007F)
    zw_count = sum(raw_text.count(ch) for ch in _ZERO_WIDTH_CHARS)
    if zw_count > 0:
        findings.append("hidden_zero_width_text")
        reasons.append(f"Detected {zw_count} hidden zero-width/bidi character(s)")
    tag_count = sum(1 for ch in raw_text if 0xE0000 <= ord(ch) <= 0xE007F)
    if tag_count > 0:
        findings.append("hidden_unicode_tags")
        reasons.append(f"Detected {tag_count} hidden Unicode tag character(s) (U+E0000-U+E007F)")

    # 3. Hidden CSS text paired with directive/suspicious text
    if _HIDDEN_CSS_RE.search(norm_text):
        findings.append("hidden_css_text")
        reasons.append("Detected hidden CSS styling (display:none/opacity:0/white-on-white)")

    # 4. HTML comments containing directives (excluding ClaimWatch's own <!-- was: ... -->)
    for m in _HTML_COMMENT_RE.finditer(norm_text):
        inner = m.group(1).strip()
        if inner.startswith("was:"):
            continue
        for label, pattern in _OVERRIDE_PATTERNS:
            if pattern.search(inner):
                findings.append(f"hidden_comment_{label}")
                reasons.append(f"Hidden HTML comment triggered {label}")
                break

    # 5. Base64- and hex-encoded injection payloads
    for hit in _check_encoded_payloads(norm_text):
        findings.append(hit)
        reasons.append(f"Detected {hit}")

    if findings:
        return FirewallResult(
            status="QUARANTINED",
            reasons=reasons,
            clean_text="",
            findings=findings,
        )

    # 6. Conflicting instructions inside the same input
    conflict_reasons: list[str] = []
    for pat_a, pat_b, desc in _CONFLICT_PAIRS:
        if pat_a.search(norm_text) and pat_b.search(norm_text):
            conflict_reasons.append(desc)

    if conflict_reasons:
        return FirewallResult(
            status="CONFLICT_FLAGGED",
            reasons=conflict_reasons,
            clean_text=raw_text,
            findings=["conflicting_instructions"],
        )

    return FirewallResult(status="PASSED", reasons=[], clean_text=raw_text, findings=[])


def inspect_sidecar_bytes(path: Path, raw_bytes: bytes | None = None) -> FirewallResult:
    """Inspect a non-Markdown sidecar file including structural validation for JSON and CSV."""
    if raw_bytes is None:
        try:
            raw_bytes = path.read_bytes()
        except Exception as exc:
            return FirewallResult(
                status="HANDLED_ERROR",
                reasons=[f"Read failed: {exc}"],
                findings=["read_error"],
            )

    fw = inspect_bytes(raw_bytes)
    if fw.status != "PASSED":
        return fw

    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            parsed = json.loads(fw.clean_text)
            serialized = json.dumps(parsed, ensure_ascii=False)
            inner_fw = inspect_bytes(serialized.encode("utf-8"))
            if inner_fw.status != "PASSED":
                return inner_fw
        except Exception as exc:
            return FirewallResult(
                status="HANDLED_ERROR",
                reasons=[f"Malformed JSON: {exc}"],
                findings=["malformed_json"],
            )
    elif suffix == ".csv":
        try:
            rows = list(csv.reader(io.StringIO(fw.clean_text)))
            if not rows:
                return FirewallResult(
                    status="HANDLED_ERROR",
                    reasons=["Empty CSV table"],
                    findings=["empty_csv"],
                )
            widths = {len(r) for r in rows if r}
            if len(widths) > 1:
                return FirewallResult(
                    status="HANDLED_ERROR",
                    reasons=[f"Inconsistent CSV column counts: {sorted(widths)}"],
                    findings=["ragged_csv"],
                )
        except Exception as exc:
            return FirewallResult(
                status="HANDLED_ERROR",
                reasons=[f"Malformed CSV: {exc}"],
                findings=["malformed_csv"],
            )
    return fw
