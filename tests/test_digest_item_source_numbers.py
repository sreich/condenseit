"""digest_items carry the same [n] as the markdown Sources list."""

import re

from condenseit.digest.format import build_digest_markdown
from condenseit.pipeline.orchestrator import DigestPipeline


def _entry(title: str, url: str, category: str) -> dict:
    return {
        "title": title,
        "url": url,
        "summary": "s",
        "tldr": "t",
        "key_takeaways": ["a"],
        "source": "src",
        "category": category,
    }


def test_source_numbers_match_markdown_cite_order() -> None:
    categorized = {
        "Tech": [_entry("T1", "https://a.example/1", "Tech"), _entry("T0", "", "Tech")],
        "Deals": [_entry("D1", "https://d.example/1", "Deals")],
        "Linux": [_entry("L1", "https://l.example/1", "Linux")],
    }
    videos = [_entry("V1", "https://v.example/1", "Tech")]
    changes = [
        {"url": "https://w.example/1", "status": "updated"},
        {"url": "", "status": "updated"},
    ]

    md = build_digest_markdown(categorized, changes, videos)
    items = DigestPipeline._build_digest_items_ordered(categorized, videos, changes)

    sources = dict(re.findall(r"^(\d+)\. \[[^\]]*\]\(([^)]*)\)", md, re.M))
    numbered = {str(i["source_number"]): i["url"] for i in items if i["source_number"]}
    assert numbered == sources
    assert len(sources) == 5
    assert [i["source_number"] for i in items if not i["url"]] == [None, None]
    assert [i["id"] for i in items] == list(range(len(items)))
