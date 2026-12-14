"""Tests for RSS collection fallbacks."""

from __future__ import annotations

import httpx
import pytest

from condenseit.collectors.rss import RSSCollector
from condenseit.config import FeedConfig


def test_collect_feed_falls_back_to_urllib_on_403(
    monkeypatch,
) -> None:
    feed_url = "https://blocked.example/feed"
    article_url = "https://blocked.example/post"

    class FakeClient:
        def get(self, url: str) -> httpx.Response:
            request = httpx.Request("GET", url)
            return httpx.Response(403, request=request, text="challenge")

    class FakeHeaders:
        def get_content_charset(self) -> str:
            return "utf-8"

    class FakeUrlopenResponse:
        headers = FakeHeaders()

        def __enter__(self) -> FakeUrlopenResponse:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return f"""
                <?xml version="1.0" encoding="UTF-8"?>
                <rss version="2.0">
                  <channel>
                    <title>Blocked Feed</title>
                    <item>
                      <title>Recovered article</title>
                      <link>{article_url}</link>
                      <description>Recovered summary</description>
                      <pubDate>Sat, 16 May 2026 12:00:00 GMT</pubDate>
                    </item>
                  </channel>
                </rss>
            """.encode()

    def fake_urlopen(request: object, timeout: float) -> FakeUrlopenResponse:
        assert timeout == 30.0
        assert getattr(request, "full_url") == feed_url
        return FakeUrlopenResponse()

    def fake_extract_content(
        self: RSSCollector,
        url: str,
        entry: object,
    ) -> tuple[str, str | None]:
        assert url == article_url
        return "Recovered summary", None

    collector = RSSCollector([FeedConfig(url=feed_url, category="Test")])
    collector.client = FakeClient()

    monkeypatch.setattr("condenseit.collectors.rss.urlopen", fake_urlopen)
    monkeypatch.setattr(RSSCollector, "_extract_content", fake_extract_content)

    articles = collector._collect_feed(FeedConfig(url=feed_url, category="Test"))

    assert len(articles) == 1
    assert articles[0].title == "Recovered article"
    assert articles[0].url == article_url
    assert articles[0].category == "Test"


def _many_entries_feed(count: int) -> str:
    items = "".join(
        f"<item><title>T{i}</title><link>https://x.example/{i}</link>"
        f"<description>d{i}</description></item>"
        for i in range(count)
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>F</title>'
        f"{items}</channel></rss>"
    )


def _collect_with_cap(monkeypatch, feed: FeedConfig, **kwargs: int) -> int:
    collector = RSSCollector([feed], **kwargs)
    monkeypatch.setattr(
        RSSCollector, "_fetch_feed_text", lambda self, url: _many_entries_feed(40)
    )
    monkeypatch.setattr(
        RSSCollector, "_extract_content", lambda self, url, entry: ("body", None)
    )
    return len(collector._collect_feed(feed))


def test_entry_cap_defaults_to_15(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed")
    assert _collect_with_cap(monkeypatch, feed) == 15


def test_entry_cap_from_collector_argument(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed")
    assert _collect_with_cap(monkeypatch, feed, max_entries_per_feed=30) == 30


def test_per_feed_entry_cap_overrides_global(monkeypatch) -> None:
    feed = FeedConfig(url="https://x.example/feed", max_entries=7)
    assert _collect_with_cap(monkeypatch, feed, max_entries_per_feed=30) == 7


def _collector_with_page(page: httpx.Response) -> RSSCollector:
    class FakeClient:
        def get(self, url: str) -> httpx.Response:
            return page

    collector = RSSCollector([])
    collector.client = FakeClient()  # type: ignore[assignment]
    return collector


def test_deep_link_redirected_to_front_page_uses_feed_summary() -> None:
    """Phoronix answers a removed story URL with a 302 to the front page."""
    requested = "https://news.example/news/Some-Story"
    front = httpx.Request("GET", "https://news.example/")
    html = "<html><body><article><p>" + "Unrelated headline. " * 200 + "</p></article>"
    page = httpx.Response(200, request=front, text=html + "</body></html>")
    collector = _collector_with_page(page)

    content, image = collector._extract_content(
        requested,
        {"summary": "Feed teaser text"},  # type: ignore[arg-type]
    )

    assert content == "Feed teaser text"
    assert image is None


def test_same_path_page_is_still_extracted(monkeypatch) -> None:
    requested = "https://news.example/news/Some-Story"
    request = httpx.Request("GET", requested)
    page = httpx.Response(200, request=request, text="<html>page</html>")
    collector = _collector_with_page(page)
    monkeypatch.setattr(
        "condenseit.collectors.rss.trafilatura.extract",
        lambda text, include_comments=False: "Extracted article body",
    )

    content, _ = collector._extract_content(requested, {"summary": "teaser"})  # type: ignore[arg-type]

    assert content == "Extracted article body"


def test_redirect_to_site_root_detection() -> None:
    from condenseit.collectors.rss import _redirected_to_site_root

    assert _redirected_to_site_root("https://a.example/news/x", "https://a.example/")
    assert not _redirected_to_site_root("https://a.example/", "https://a.example/")
    assert not _redirected_to_site_root(
        "https://a.example/news/x", "https://a.example/news/y"
    )
_LONG_BODY = "Paragraph one of the release notes. " * 20


def _feed_xml(item_body: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"
             xmlns:media="http://search.yahoo.com/mrss/"
             xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel><title>T</title>
            <item>
              <title>Entry</title>
              <link>https://site.example/post</link>
              {item_body}
              <pubDate>Sat, 16 May 2026 12:00:00 GMT</pubDate>
            </item>
          </channel>
        </rss>"""


class _PageClient:
    """Serves the feed, and a scrapable page; records page fetches."""

    def __init__(self, feed_xml: str) -> None:
        self.feed_xml = feed_xml
        self.page_fetches = 0

    def get(self, url: str) -> httpx.Response:
        request = httpx.Request("GET", url)
        if url.endswith("/feed"):
            return httpx.Response(200, request=request, text=self.feed_xml)
        self.page_fetches += 1
        page = (
            '<html><head><meta property="og:image" content="https://og.example/i.png">'
            "</head><body><article><p>"
            + "Scraped page text. " * 30
            + "</p></article></body></html>"
        )
        return httpx.Response(200, request=request, text=page)


def _collect(item_body: str, min_chars: int | None):
    feed = FeedConfig(url="https://site.example/feed", category="Test")
    collector = (
        RSSCollector([feed])
        if min_chars is None
        else RSSCollector([feed], prefer_feed_content_min_chars=min_chars)
    )
    client = _PageClient(_feed_xml(item_body))
    collector.client = client
    return collector._collect_feed(feed), client


def test_feed_content_default_off_still_scrapes_page() -> None:
    body = f"<description>{_LONG_BODY}</description>"
    articles, client = _collect(body, None)
    assert client.page_fetches == 1
    assert articles[0].content.startswith("Scraped page text")
    assert articles[0].image_url == "https://og.example/i.png"


def test_feed_content_preferred_skips_page_fetch() -> None:
    body = (
        f"<description>short</description>"
        f"<content:encoded><![CDATA[<p>{_LONG_BODY}</p>]]></content:encoded>"
    )
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0
    assert articles[0].content.startswith("Paragraph one of the release notes.")


def test_feed_summary_used_when_no_content_element() -> None:
    body = f"<description>{_LONG_BODY}</description>"
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0
    assert articles[0].content.startswith("Paragraph one")


def test_feed_text_below_threshold_falls_back_to_scrape() -> None:
    body = "<description>too short</description>"
    articles, client = _collect(body, 200)
    assert client.page_fetches == 1
    assert articles[0].content.startswith("Scraped page text")


def test_feed_content_html_is_stripped() -> None:
    body = (
        "<description><![CDATA[<div><p>Hello <b>bold</b> world "
        + "filler " * 40
        + '</p><script>alert(1)</script><a href="https://x.example">link</a>'
        "</div>]]></description>"
    )
    articles, _client = _collect(body, 100)
    content = articles[0].content
    assert "Hello bold world" in content
    assert "<" not in content
    assert "alert" not in content


def test_feed_content_image_from_media_fields() -> None:
    body = (
        f"<description>{_LONG_BODY}</description>"
        '<media:thumbnail url="https://cdn.example/thumb.jpg"/>'
    )
    articles, _client = _collect(body, 200)
    assert articles[0].image_url == "https://cdn.example/thumb.jpg"

    body = (
        f"<description>{_LONG_BODY}</description>"
        '<media:content url="https://cdn.example/m.png" type="image/png"/>'
    )
    articles, _client = _collect(body, 200)
    assert articles[0].image_url == "https://cdn.example/m.png"

    body = (
        f"<description>{_LONG_BODY}</description>"
        '<enclosure url="https://cdn.example/e.jpg" type="image/jpeg" length="1"/>'
    )
    articles, _client = _collect(body, 200)
    assert articles[0].image_url == "https://cdn.example/e.jpg"

    articles, _client = _collect(f"<description>{_LONG_BODY}</description>", 200)
    assert articles[0].image_url is None


def test_feed_text_with_truncation_marker_falls_back_to_scrape() -> None:
    markers = [
        "…",
        "...",
        "[…]",
        "[...]",
        "Read more",
        "Continue reading",
        "The post Foo appeared first on Bar.",
    ]
    for marker in markers:
        body = f"<description><![CDATA[<p>{_LONG_BODY} {marker}</p>]]></description>"
        articles, client = _collect(body, 200)
        assert client.page_fetches == 1, marker
        assert articles[0].content.startswith("Scraped page text"), marker


def test_github_changelog_range_is_not_a_teaser() -> None:
    body = (
        f"<description><![CDATA[<p>{_LONG_BODY}</p>"
        "<p>Full Changelog: v0.24.5...v0.24.6</p>]]></description>"
    )
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0
    assert articles[0].content.endswith("Full Changelog: v0.24.5...v0.24.6")


def test_mid_tail_ellipsis_is_not_a_teaser() -> None:
    body = (
        f"<description>{_LONG_BODY} Install plugin… then restart it now.</description>"
    )
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0


def test_marker_early_in_long_feed_text_is_not_a_teaser() -> None:
    body = f"<description>Wait... {_LONG_BODY * 3}</description>"
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0
    assert articles[0].content.startswith("Wait...")


def test_longer_of_content_and_summary_is_used() -> None:
    body = (
        "<description>short teaser</description>"
        "<content:encoded><![CDATA[<p>content teaser</p>]]></content:encoded>"
    )
    articles, _client = _collect(body, 5)
    assert articles[0].content == "content teaser"

    body = (
        f"<description><![CDATA[<p>{_LONG_BODY}</p>]]></description>"
        "<content:encoded><![CDATA[<p>content teaser</p>]]></content:encoded>"
    )
    articles, client = _collect(body, 200)
    assert client.page_fetches == 0
    assert articles[0].content.startswith("Paragraph one of the release notes.")


def test_plain_text_feed_entities_are_unescaped() -> None:
    body = f"<description>AT&amp;amp;T says {_LONG_BODY}</description>"
    articles, _client = _collect(body, 200)
    assert articles[0].content.startswith("AT&T says")


def test_feed_text_used_counter_and_log(caplog: pytest.LogCaptureFixture) -> None:
    body = f"<description>{_LONG_BODY}</description>"
    with caplog.at_level("INFO", logger="condenseit.collectors.rss"):
        feed = FeedConfig(url="https://site.example/feed", category="Test")
        collector = RSSCollector([feed], prefer_feed_content_min_chars=200)
        collector.client = _PageClient(_feed_xml(body))
        collector._collect_feed(feed)
    assert collector.feed_text_used == 1
    assert "feed text used 1/1 for https://site.example/feed" in caplog.text
