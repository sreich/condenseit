"""RSS and Atom feed collection."""

import html
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import feedparser
import httpx
import trafilatura

from condenseit.collectors.feed_dates import parse_feed_entry_date
from condenseit.collectors.health import collect_with_health
from condenseit.config import FeedConfig
from condenseit.digest.deals import is_waitlist_notification
from condenseit.fetch_headers import digest_fetch_headers
from condenseit.store.database import ContentStore

logger = logging.getLogger(__name__)

# Matches og:image or twitter:image meta tags in any attribute order.
# Group 1 captures the content value.
_OG_IMAGE_RE = re.compile(
    r'<meta\b[^>]*\bproperty=["\']og:image["\'][^>]*\bcontent=["\']([^"\']+)["\']'
    r'|<meta\b[^>]*\bcontent=["\']([^"\']+)["\'][^>]*\bproperty=["\']og:image["\']'
    r'|<meta\b[^>]*\bname=["\']twitter:image["\'][^>]*\bcontent=["\']([^"\']+)["\']'
    r'|<meta\b[^>]*\bcontent=["\']([^"\']+)["\'][^>]*\bname=["\']twitter:image["\']',
    re.IGNORECASE,
)


def _extract_og_image(html_text: str) -> str | None:
    """Return the first og:image or twitter:image URL found in ``html_text``."""
    match = _OG_IMAGE_RE.search(html_text)
    if not match:
        return None
    for group in match.groups():
        if group:
            return group.strip()
    return None


def _redirected_to_site_root(requested_url: str, final_url: str) -> bool:
    """True when a deep link redirected to the site's front page.

    Some sites (e.g. Phoronix for a removed or re-slugged story) answer an
    article URL with a 302 to ``/``. Extracting that page yields a listing of
    unrelated headlines, so the caller falls back to the feed summary instead.
    """
    requested = urlsplit(requested_url)
    final = urlsplit(final_url)
    return requested.path.strip("/") != "" and final.path.strip("/") == ""


# Markers that a feed's text is an excerpt cut off before the end of the post.
# A bare ellipsis only counts at the very end of the text: mid-text it is
# ordinary prose or a diff range such as ``Full Changelog: v0.24.5...v0.24.6``.
_TEASER_TAIL_RE = re.compile(
    r"\[\s*(?:…|\.{3})\s*\]|read more|continue reading|appeared first on"
    r"|(?:…|\.{3})\s*$",
    re.IGNORECASE,
)
_TEASER_TAIL_CHARS = 200


def _looks_like_teaser(text: str) -> bool:
    """True when the end of ``text`` reads like a truncated excerpt."""
    return _TEASER_TAIL_RE.search(text[-_TEASER_TAIL_CHARS:]) is not None


def _html_to_text(raw: str) -> str:
    """Strip HTML markup from a feed field; plain text passes through."""
    if "<" not in raw:
        return html.unescape(raw).strip()
    wrapped = f"<html><body>{raw}</body></html>"
    extracted = trafilatura.extract(
        wrapped,
        include_comments=False,
        favor_recall=True,
    )
    return (extracted or trafilatura.html2txt(wrapped)).strip()


def _is_image(media: dict) -> bool:
    """True when a feed media or enclosure entry is typed as an image."""
    return str(media.get("type") or media.get("medium") or "").startswith("image")


@dataclass
class CollectedArticle:
    url: str
    title: str
    content: str
    source: str
    category: str
    published_at: str
    content_hash: str
    image_url: str | None = field(default=None)

    def to_dict(self) -> dict[str, str | None]:
        return {
            "url": self.url,
            "title": self.title,
            "content": self.content,
            "source": self.source,
            "category": self.category,
            "content_hash": self.content_hash,
            "published_at": self.published_at,
            "collected_at": datetime.now(UTC).isoformat(),
            "image_url": self.image_url,
        }


DEFAULT_MAX_ENTRIES_PER_FEED = 15


class RSSCollector:
    def __init__(
        self,
        feeds: list[FeedConfig],
        max_entries_per_feed: int = DEFAULT_MAX_ENTRIES_PER_FEED,
        prefer_feed_content_min_chars: int = 0,
    ) -> None:
        self.feeds = feeds
        self.max_entries_per_feed = max_entries_per_feed
        self.prefer_feed_content_min_chars = prefer_feed_content_min_chars
        self.feed_text_used = 0
        self.fetch_headers = digest_fetch_headers()
        self.client = httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers=self.fetch_headers,
        )

    def collect_feed_results(
        self,
    ) -> list[tuple[FeedConfig, list[CollectedArticle], str | None]]:
        """Per-feed collection; ``error`` is None on success."""
        out: list[tuple[FeedConfig, list[CollectedArticle], str | None]] = []
        for feed in self.feeds:
            items, (_url, error, _count) = collect_with_health(
                feed.url,
                lambda feed=feed: self._collect_feed(feed),
                log_label=f"Failed to collect feed {feed.url}",
            )
            out.append((feed, items, error))
        return out

    def collect_all(self) -> list[CollectedArticle]:
        articles: list[CollectedArticle] = []
        for _feed, items, _err in self.collect_feed_results():
            articles.extend(items)
        return articles

    def _collect_feed(self, feed: FeedConfig) -> list[CollectedArticle]:
        parsed = feedparser.parse(self._fetch_feed_text(feed.url))
        source_title = parsed.feed.get("title", feed.url)
        items: list[CollectedArticle] = []

        limit = feed.max_entries or self.max_entries_per_feed
        feed_text_before = self.feed_text_used
        for entry in parsed.entries[:limit]:
            link = entry.get("link")
            if not link:
                continue
            title = entry.get("title", "Untitled")
            content, image_url = self._extract_content(link, entry)
            if not content.strip():
                continue
            published = self._parse_published(entry)
            items.append(
                CollectedArticle(
                    url=link,
                    title=title,
                    content=content,
                    source=source_title,
                    category=feed.category,
                    published_at=published,
                    content_hash=ContentStore.content_hash(content),
                    image_url=image_url,
                ),
            )
        if self.prefer_feed_content_min_chars > 0:
            logger.info(
                "feed text used %d/%d for %s",
                self.feed_text_used - feed_text_before,
                len(items),
                feed.url,
            )
        return items

    def _fetch_feed_text(self, url: str) -> str:
        response = self.client.get(url)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 403:
                raise
            return self._fetch_feed_text_with_urllib(url, exc)
        return response.text

    def _fetch_feed_text_with_urllib(
        self,
        url: str,
        original_exc: httpx.HTTPStatusError,
    ) -> str:
        logger.info("RSS feed %s returned 403 via httpx; retrying with urllib", url)
        request = Request(url, headers=self.fetch_headers)
        try:
            with urlopen(request, timeout=30.0) as response:
                body = response.read()
                encoding = response.headers.get_content_charset() or "utf-8"
        except (OSError, URLError) as exc:
            raise original_exc from exc
        return body.decode(encoding, errors="replace")

    def _extract_content(
        self,
        url: str,
        entry: feedparser.FeedParserDict,
    ) -> tuple[str, str | None]:
        """Fetch the article page and return ``(text_content, image_url)``.

        ``image_url`` is the first ``og:image`` or ``twitter:image`` found on
        the page, or ``None`` when unavailable.

        When ``prefer_feed_content_min_chars`` is set and the feed's own text is
        long enough, the page is not fetched and the image comes from the
        entry's media fields.
        """
        if is_waitlist_notification(url):
            # Login-gated page that only repeats the feed; the deals parser
            # needs the feed's own HTML untouched.
            return self._feed_summary(entry), None
        feed_text = self._preferred_feed_text(entry)
        if feed_text is not None:
            self.feed_text_used += 1
            return feed_text, self._feed_image(entry)
        image_url: str | None = None
        try:
            page = self.client.get(url)
            page.raise_for_status()
            if _redirected_to_site_root(url, str(page.url)):
                logger.info(
                    "article %s redirected to the site front page; using feed summary",
                    url,
                )
                return self._feed_summary(entry), None
            image_url = _extract_og_image(page.text)
            extracted = trafilatura.extract(
                page.text,
                include_comments=False,
            )
            if extracted:
                return extracted, image_url
        except Exception as exc:
            logger.debug("article fetch failed for %s: %s", url, exc)
        return self._feed_summary(entry), image_url

    @staticmethod
    def _feed_summary(entry: feedparser.FeedParserDict) -> str:
        summary = entry.get("summary", "")
        return summary if isinstance(summary, str) else str(summary)

    def _preferred_feed_text(self, entry: feedparser.FeedParserDict) -> str | None:
        """Return the feed's own text as plain text when it is long enough.

        Only active when ``prefer_feed_content_min_chars`` is above 0. The
        candidate is the longer of ``entry.content[0].value`` and
        ``entry.summary`` after HTML stripping. Returns ``None`` when that text
        is shorter than the threshold or ends like a truncated excerpt, so the
        caller scrapes the page as usual.
        """
        if self.prefer_feed_content_min_chars <= 0:
            return None
        summary = entry.get("summary", "")
        raws = [summary if isinstance(summary, str) else str(summary)]
        contents = entry.get("content")
        if contents:
            raws.append(str(contents[0].get("value") or ""))
        text = max((_html_to_text(raw) for raw in raws), key=len)
        if len(text) < self.prefer_feed_content_min_chars:
            return None
        if _looks_like_teaser(text):
            return None
        return text

    @staticmethod
    def _feed_image(entry: feedparser.FeedParserDict) -> str | None:
        """First image URL from media_content, media_thumbnail or an enclosure."""
        for media in entry.get("media_content") or []:
            if media.get("url") and _is_image(media):
                return str(media["url"])
        for media in entry.get("media_thumbnail") or []:
            if media.get("url"):
                return str(media["url"])
        for enclosure in entry.get("enclosures") or []:
            href = enclosure.get("href") or enclosure.get("url")
            if href and _is_image(enclosure):
                return str(href)
        return None

    @staticmethod
    def _parse_published(entry: feedparser.FeedParserDict) -> str:
        return parse_feed_entry_date(entry)


def collect_rss_feeds(feeds: list[FeedConfig]) -> list[dict[str, str]]:
    return [a.to_dict() for a in RSSCollector(feeds).collect_all()]
