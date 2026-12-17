"""Property tests cross-checking ClaimWatch's stdlib Markdown scanner against markdown-it-py."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st
from markdown_it import MarkdownIt

from claimwatch.agent.extract import extract_citations, replace_citation_url

_MD_IT = MarkdownIt("commonmark")

_SLUG_ST = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=3, max_size=12)
_WORD_ST = st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", min_size=4, max_size=24).map(
    lambda s: " ".join(s.split()) or "claim"
)


def _extract_markdown_it_urls(markdown_text: str) -> list[str]:
    urls: list[str] = []
    for tok in _MD_IT.parse(markdown_text):
        if tok.type == "inline" and tok.children:
            for child in tok.children:
                if child.type == "link_open":
                    href = str(child.attrs.get("href", "")).strip()
                    if href:
                        urls.append(href)
    return urls


@st.composite
def _url_strategy(draw: st.DrawFn, *, allow_parens: bool = True) -> str:
    host = draw(_SLUG_ST)
    seg = draw(_SLUG_ST)
    if allow_parens and draw(st.booleans()):
        inner = draw(_SLUG_ST)
        return f"https://{host}.example/wiki/{seg}_({inner})"
    return f"https://{host}.example/docs/{seg}"


@settings(max_examples=80, deadline=None)
@given(
    claim=_WORD_ST,
    anchor=_WORD_ST,
    url_inline=_url_strategy(allow_parens=True),
    url_angle=_url_strategy(allow_parens=True),
    url_ref=_url_strategy(allow_parens=False),
    url_auto=_url_strategy(allow_parens=False),
    use_title=st.booleans(),
)
def test_extract_citations_matches_commonmark_on_links_and_inert_blocks(
    claim: str,
    anchor: str,
    url_inline: str,
    url_angle: str,
    url_ref: str,
    url_auto: str,
    use_title: bool,
) -> None:
    title_part = ' "Reference Title"' if use_title else ""
    md = "\n".join(
        [
            f"{claim} [{anchor}]({url_inline}{title_part}).",
            f"Angle link [{anchor}](<{url_angle}>{title_part}).",
            f"Ref statement [{anchor}][src1].",
            f"Autolink <{url_auto}>.",
            "```markdown",
            "Inert fenced link [ignored](https://decoy.invalid/fence).",
            "```",
            "Inert inline code `[ignored](https://decoy.invalid/code)` stays ignored.",
            "<!-- inert comment [ignored](https://decoy.invalid/comment) -->",
            "",
            f"[src1]: {url_ref}{title_part}",
        ]
    )

    cw_urls = {c.url for c in extract_citations(md, "note.md")}
    mdit_urls = set(_extract_markdown_it_urls(md))
    assert cw_urls == mdit_urls
    assert all("decoy.invalid" not in u for u in cw_urls)


@settings(max_examples=80, deadline=None)
@given(
    bom=st.booleans(),
    crlf=st.booleans(),
    trailing_nl=st.booleans(),
    kind=st.sampled_from(["inline", "inline_angle", "inline_parens", "ref_def", "autolink", "bare"]),
    use_title=st.booleans(),
    slug_old=_SLUG_ST,
    slug_new=_SLUG_ST,
)
def test_replace_citation_url_preserves_bom_eol_newline_titles_and_inert_spans(
    bom: bool,
    crlf: bool,
    trailing_nl: bool,
    kind: str,
    use_title: bool,
    slug_old: str,
    slug_new: str,
) -> None:
    if slug_old == slug_new:
        slug_new = slug_new + "_healed"

    old_url = (
        f"https://{slug_old}.example/wiki/Python_(lang_{slug_old})"
        if kind == "inline_parens"
        else f"https://{slug_old}.example/path/{slug_old}"
    )
    new_url = f"https://{slug_new}.example/healed/{slug_new}"
    title_part = ' "Keep Title"' if (use_title and kind in {"inline", "inline_angle", "inline_parens", "ref_def"}) else ""

    if kind in {"inline", "inline_parens"}:
        body_line = f"Verify [source link]({old_url}{title_part})."
    elif kind == "inline_angle":
        body_line = f"Verify [source link](<{old_url}>{title_part})."
    elif kind == "ref_def":
        body_line = f"Verify [source link][ref1].\n\n[ref1]: {old_url}{title_part}"
    elif kind == "autolink":
        body_line = f"Verify <{old_url}>."
    else:
        body_line = f"Verify {old_url} directly."

    eol = "\r\n" if crlf else "\n"
    raw_lines = [
        body_line.replace("\n", eol),
        "```",
        f"Keep inert [{old_url}]({old_url})",
        "```",
        f"Inline `{old_url}` stays untouched.",
    ]
    note = ("\ufeff" if bom else "") + eol.join(raw_lines) + (eol if trailing_nl else "")

    updated, changed = replace_citation_url(note, old_url, new_url)
    assert changed is True
    assert updated.startswith("\ufeff") == bom
    assert ("\r\n" in updated) == crlf
    if not crlf:
        assert "\r" not in updated
    assert updated.endswith(eol) == trailing_nl

    # Title and angle-bracket syntax preserved
    if title_part:
        assert '"Keep Title"' in updated
    if kind == "inline_angle":
        assert f"(<{new_url}>" in updated

    # Inert code/fence preserved
    assert f"Inline `{old_url}` stays untouched." in updated
    assert f"Keep inert [{old_url}]({old_url})" in updated
    assert f"<!-- was: {old_url} -->" in updated

    # Re-scanning extracts new_url and no active old_url
    re_urls = {c.url for c in extract_citations(updated, "note.md")}
    assert new_url in re_urls
    assert old_url not in re_urls


def test_bare_balanced_parens_url_extracted_cleanly() -> None:
    md = "See Wikipedia https://en.wikipedia.org/wiki/Python_(programming_language). (Note: https://example.org/other)."
    urls = [c.url for c in extract_citations(md, "wiki.md")]
    assert "https://en.wikipedia.org/wiki/Python_(programming_language)" in urls
    assert "https://example.org/other" in urls
