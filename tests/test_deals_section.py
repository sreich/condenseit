"""Deals section: waitlist notifications become exact-price digest entries."""

import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import feedparser
import pytest

from condenseit.collectors.rss import RSSCollector
from condenseit.config import FeedConfig
from condenseit.digest.deals import (
    DEALS_CATEGORY,
    MAX_GAMES_PER_NOTIFICATION,
    MAX_NOTIFICATIONS,
    build_deal_entries,
    build_deal_entry,
    category_sort_key,
    is_waitlist_notification,
    parse_money,
    parse_waitlist_html,
    split_waitlist_articles,
)
from condenseit.digest.format import build_digest_markdown
from condenseit.pipeline.orchestrator import DigestPipeline

_FIXTURE = Path(__file__).parent / "fixtures" / "deals_waitlist.xml"
_NOTIFICATION = (
    "https://isthereanydeal.com/notifications/00000000-0000-0000-0000-00000000000{}/"
)


def _entries() -> list[Any]:
    return feedparser.parse(_FIXTURE.read_text(encoding="utf-8")).entries


def _article(entry: Any, **extra: Any) -> dict[str, Any]:
    return {
        "url": entry.link,
        "title": entry.title,
        "content": entry.summary,
        "source": "FreshRSS: Deals",
        "category": DEALS_CATEGORY,
        "published_at": datetime.now(UTC).isoformat(),
        **extra,
    }


def test_detects_notification_links_only() -> None:
    assert is_waitlist_notification(_NOTIFICATION.format(1))
    assert is_waitlist_notification("https://www.isthereanydeal.com/notifications/x/")
    assert not is_waitlist_notification("https://isthereanydeal.com/game/x/info/")
    assert not is_waitlist_notification("https://example.com/notifications/x/")
    assert not is_waitlist_notification(None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("$13.05", ("$", Decimal("13.05"))),
        ("13,05€", ("€", Decimal("13.05"))),
        ("1.234,50 zł", ("zł", Decimal("1234.50"))),
        ("$1,234.50", ("$", Decimal("1234.50"))),
        ("$1,234", ("$", Decimal("1234"))),
        ("Free", None),
    ],
)
def test_parse_money(text: str, expected: tuple[str, Decimal] | None) -> None:
    assert parse_money(text) == expected


def test_parser_reads_real_freshrss_markup() -> None:
    games = parse_waitlist_html(_entries()[0].summary)
    assert [g["game"] for g in games] == [
        "Gothic 1 Remake",
        "MechWarrior 5: Clans",
        "Mars Attracts",
    ]
    first = games[0]
    assert first["historical_low"] == "$25.47"
    assert first["offers"] == [
        {"price": "$25.47", "discount": "-49%", "shop": "GameBillet", "voucher": ""}
    ]


def test_parser_reads_multiple_offers_and_voucher() -> None:
    (game,) = parse_waitlist_html(_entries()[1].summary)
    assert len(game["offers"]) == 4
    voucher = [o for o in game["offers"] if o["voucher"]]
    assert voucher[0]["shop"] == "GamersGate"
    assert "SAVE10" not in json.dumps(game)


def test_entry_has_exact_prices_and_flags_historical_low() -> None:
    entry = build_deal_entry(_article(_entries()[0]))
    assert entry["category"] == DEALS_CATEGORY
    assert entry["kind"] == "article"
    # At the historical low: listed first, and said so.
    # Both of the first two sit at their historical low; deepest discount first.
    first, second = entry["key_takeaways"][:2]
    assert first.startswith("MechWarrior 5: Clans: $12.70 (-58%) at GameBillet")
    assert second.startswith("Gothic 1 Remake: $25.47 (-49%) at GameBillet")
    assert "at its historical low" in first and "at its historical low" in second
    assert entry["key_takeaways"][2].startswith("Mars Attracts: $15.89 (-36%)")
    assert entry["tldr"].startswith("3 waitlist deals: MechWarrior 5: Clans $12.70")


def test_entry_lists_cheapest_offers_first_and_marks_voucher() -> None:
    entry = build_deal_entry(_article(_entries()[1]))
    line = entry["key_takeaways"][0]
    assert line.index("$13.86") < line.index("$15.40")
    assert "voucher needed" in line
    assert "historical low $15.40" in line or "at its historical low" in line


def test_unparseable_markup_falls_back_to_plain_text() -> None:
    art = {
        "url": _NOTIFICATION.format(9),
        "title": "Mystery and 2 more",
        "content": "<p>Something <b>else</b> entirely</p>",
        "published_at": "",
    }
    entry = build_deal_entry(art)
    assert entry["tldr"] == "Mystery and 2 more"
    assert entry["summary"] == "Something else entirely"
    assert entry["key_takeaways"] == []


def test_caps_bound_a_burst() -> None:
    block = (
        '<div><a href="https://isthereanydeal.com/game/g{n}/info/">Game {n}</a>'
        "<div>Historical low: $1.00</div>"
        '<div><div><a href="https://x/">$2.00</a> <span>-50%</span>'
        " <span>on</span> Steam</div></div></div>"
    )
    big = "".join(block.format(n=n) for n in range(40))
    entry = build_deal_entry(
        {"url": _NOTIFICATION.format(1), "title": "t", "content": big}
    )
    assert len(entry["key_takeaways"]) == MAX_GAMES_PER_NOTIFICATION + 1
    assert entry["key_takeaways"][-1].startswith("20 more on Is There Any Deal")
    many = [
        {
            "url": _NOTIFICATION.format(n),
            "title": "t",
            "content": big,
            "published_at": f"2026-12-1{n}",
        }
        for n in range(MAX_NOTIFICATIONS + 3)
    ]
    assert len(build_deal_entries(many)) == MAX_NOTIFICATIONS


def test_split_and_sort_put_deals_last() -> None:
    deals, rest = split_waitlist_articles(
        [{"url": _NOTIFICATION.format(1)}, {"url": "https://example.com/a"}]
    )
    assert len(deals) == 1 and len(rest) == 1
    assert sorted(["Tech", DEALS_CATEGORY, "Linux"], key=category_sort_key) == [
        "Linux",
        "Tech",
        DEALS_CATEGORY,
    ]
    md = build_digest_markdown(
        {DEALS_CATEGORY: [build_deal_entry(_article(_entries()[0]))], "Tech": []}
    )
    assert "## Deals" in md and "$25.47" in md


def test_collector_keeps_feed_html_and_skips_the_login_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collector = RSSCollector(
        [FeedConfig(url="http://feed.invalid/x")], prefer_feed_content_min_chars=50
    )

    def fail(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("the notification page must not be fetched")

    monkeypatch.setattr(collector.client, "get", fail)
    entry = _entries()[0]
    content, image = collector._extract_content(entry.link, entry)
    assert image is None
    assert "<a href=" in content and "Historical low" in content


def _pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> DigestPipeline:
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path / "data"))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "same_day_runs: incremental\nllm:\n  provider: openai\n"
        "  openai_base_url: http://localhost:1/v1\n  openai_model: m\n"
        "relevance:\n  disliked_keywords: [deals, discount]\n"
        "  exclude_keywords: [historical]\n",
        encoding="utf-8",
    )
    return DigestPipeline(str(cfg))


def test_deal_only_run_publishes_deals_despite_dislikes_and_exclusions(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Dislike and exclude keywords do not touch deals; a deal-only run is kept."""
    with _pipeline(monkeypatch, tmp_path) as pipeline:
        now = datetime.now(UTC).isoformat()
        for i, entry in enumerate(_entries()):
            pipeline.store.save_article(
                {**_article(entry), "collected_at": now, "content_hash": f"h{i}"}
            )
        stats = pipeline.run(dry_run=True)
    assert stats["deals_count"] == 2
    assert stats.get("skipped") is None
    titles = [item["title"] for item in stats["digest_items"]]
    assert titles[-2:] == [e.title for e in reversed(_entries())] or len(titles) == 2
    assert all(item["category"] == DEALS_CATEGORY for item in stats["digest_items"])
    assert "$25.47" in json.dumps(stats["digest_items"])


def test_read_deal_is_hidden_by_exact_url_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _pipeline(monkeypatch, tmp_path) as pipeline:
        now = datetime.now(UTC).isoformat()
        entries = _entries()
        for i, entry in enumerate(entries):
            pipeline.store.save_article(
                {**_article(entry), "collected_at": now, "content_hash": f"h{i}"}
            )
        pipeline.store.mark_article_read(entries[0].link, entries[0].title)
        stats = pipeline.run(dry_run=True)
    assert stats["deals_count"] == 1
    assert stats["digest_items"][0]["url"] == entries[1].link


def test_deals_are_not_learned_from(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    with _pipeline(monkeypatch, tmp_path) as pipeline:
        now = datetime.now(UTC).isoformat()
        for i, entry in enumerate(_entries()):
            pipeline.store.save_article(
                {**_article(entry), "collected_at": now, "content_hash": f"h{i}"}
            )
            pipeline.store.rate_article(entry.link, 1)
        pipeline.preferences.min_ratings = 1
        pipeline.preferences.learn_from_ratings()
        assert DEALS_CATEGORY not in pipeline.preferences.combined_category_scores()
        assert not pipeline.preferences.learned_disliked_keywords()


def test_service_name_is_never_abbreviated() -> None:
    """Owner rule: always write the full service name, never its abbreviation."""
    banned = re.compile(r"\b" + "IT" + "AD" + r"\b", re.IGNORECASE)
    root = Path(__file__).resolve().parents[1]
    offenders = [
        str(path.relative_to(root))
        for folder in ("src", "tests")
        for path in (root / folder).rglob("*")
        if path.is_file()
        and path.suffix in {".py", ".xml", ".md", ".yaml", ".json"}
        and banned.search(path.read_text(encoding="utf-8", errors="ignore"))
    ]
    assert offenders == []
