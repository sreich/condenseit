from condenseit.digest.format import build_digest_markdown


def test_digest_includes_markdown_links() -> None:
    md = build_digest_markdown(
        {
            "Infosec News": [
                {
                    "title": "Example CVE",
                    "url": "https://example.com/article",
                    "summary": "A critical patch was released.",
                    "source": "Example Blog",
                },
            ],
        },
        changes=[{"url": "https://status.example.com", "status": "changed"}],
        videos=[
            {
                "title": "AI roundup",
                "url": "https://youtube.com/watch?v=abc",
                "summary": "Weekly models overview.",
            },
        ],
    )
    assert "[Example CVE](https://example.com/article)" in md
    assert "[AI roundup](https://youtube.com/watch?v=abc)" in md
    assert "[changed](https://status.example.com)" in md
    assert "https://example.com/article" in md


def _item(**kw):
    base = {
        "title": "Mesa 26.3.2 released",
        "url": "https://www.phoronix.com/news/Mesa-26.3.2",
        "tldr": "Mesa 26.3.2 fixes RADV hangs on RDNA4.",
        "summary": "Long prose summary that must not repeat the bullets.",
        "key_takeaways": ["RADV: fixes GPU hang on RX 9070", "ANV: +4% in Doom"],
        "relevance_to_you": "You run RADV on AMD.",
        "source": "digest-bakeoff: Linux & Open Source",
        "published_at": "2026-12-12T10:00:00+00:00",
    }
    base.update(kw)
    return base


def test_item_has_tldr_bullets_site_and_citation() -> None:
    md = build_digest_markdown({"Linux": [_item()]})
    assert (
        "### [Mesa 26.3.2 released](https://www.phoronix.com/news/Mesa-26.3.2) [1]"
        in md
    )
    assert "**TL;DR:** Mesa 26.3.2 fixes RADV hangs on RDNA4." in md
    assert "- RADV: fixes GPU hang on RX 9070\n- ANV: +4% in Doom" in md
    assert "_For you:_ You run RADV on AMD." in md
    assert "_phoronix.com · 2026-12-12_" in md
    assert "digest-bakeoff" not in md
    assert "Long prose summary" not in md


def test_sources_section_is_numbered_and_matches_citations() -> None:
    md = build_digest_markdown(
        {
            "Linux": [_item(), _item(title="Second", url="https://lwn.net/a")],
            "Security": [_item(title="Third", url="https://b.example/c")],
        },
        changes=[{"url": "https://status.example.com", "status": "changed"}],
    )
    assert md.rstrip().splitlines()[-1].startswith("4. ")
    sources = md.split("## Sources\n", 1)[1]
    assert (
        "1. [Mesa 26.3.2 released](https://www.phoronix.com/news/Mesa-26.3.2)"
        in sources
    )
    assert "2. [Second](https://lwn.net/a) — lwn.net" in sources
    assert "3. [Third](https://b.example/c) — b.example" in sources
    assert "4. [https://status.example.com](https://status.example.com)" in sources
    assert "### [Second](https://lwn.net/a) [2]" in md
    assert "### [Third](https://b.example/c) [3]" in md
    assert "— https://status.example.com [4]" in md


def test_ordered_takeaways_render_as_numbered_list() -> None:
    md = build_digest_markdown(
        {"Guides": [_item(key_takeaways=["1. Download", "2) Flash", "Step 3: Reboot"])]}
    )
    assert "1. Download\n2. Flash\n3. Reboot" in md


def test_mixed_numbering_stays_bullets_and_strips_markers() -> None:
    md = build_digest_markdown(
        {"X": [_item(key_takeaways=["1. First", "- Second", "* Third"])]}
    )
    assert "- 1. First\n- Second\n- Third" in md


def test_summary_used_when_no_takeaways_and_no_sources_without_items() -> None:
    md = build_digest_markdown({"X": [_item(key_takeaways=[], tldr="")]})
    assert "Long prose summary" in md
    empty = build_digest_markdown({})
    assert "No new items" in empty
    assert "## Sources" not in empty


def test_item_without_url_has_no_citation() -> None:
    md = build_digest_markdown({"X": [_item(url="", source="Local note")]})
    assert "### Mesa 26.3.2 released\n" in md
    assert "_Local note · 2026-12-12_" in md
    assert "## Sources" not in md
