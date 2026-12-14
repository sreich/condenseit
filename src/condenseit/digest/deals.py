"""Deterministic digest entries for Is There Any Deal waitlist notifications.

The notifications feed (``isthereanydeal.com/feeds/waitlist.rss``) carries one
item per notification. Each item's HTML lists the games whose price crossed one
of the reader's waitlist rules: game link, the all-time ("historical") low and
one row per shop with price, discount and shop name. Prices are facts, so they
are parsed here instead of being paraphrased by a language model, and the items
bypass ranking, keyword penalties, category caps and the summarizer.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from lxml import html as lxml_html

logger = logging.getLogger(__name__)

DEALS_CATEGORY = "Deals"
SERVICE_NAME = "Is There Any Deal"
SERVICE_HOST = "isthereanydeal.com"
_NOTIFICATION_PATH = "/notifications/"

# Hard bounds so a burst (the first import produced a 75-game notification)
# cannot flood the digest.
MAX_NOTIFICATIONS = 5
MAX_GAMES_PER_NOTIFICATION = 20
MAX_OFFERS_PER_GAME = 3
_TLDR_GAMES = 3

_NUMBER_RE = re.compile(r"\d[\d.,\s]*\d|\d")
_HISTORICAL_LOW_RE = re.compile(r"Historical low:\s*(\S+)", re.IGNORECASE)
_OFFER_RE = re.compile(r"^(?P<price>\S+)\s+(?P<discount>-?\d+%)\s+on\s+(?P<shop>.+)$")


def is_waitlist_notification(url: object) -> bool:
    """True for a link to a notification page of the Is There Any Deal waitlist."""
    parts = urlsplit(str(url or "").strip())
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host == SERVICE_HOST and parts.path.startswith(_NOTIFICATION_PATH)


def category_sort_key(category: str) -> tuple[int, str]:
    """Sort digest categories alphabetically with Deals last."""
    return (1 if category == DEALS_CATEGORY else 0, category)


def parse_money(text: str) -> tuple[str, Decimal] | None:
    """Parse ``$13.05``, ``13,05€`` or ``1.234,50 zl`` into ``(currency, amount)``."""
    match = _NUMBER_RE.search(text or "")
    if match is None:
        return None
    raw = re.sub(r"\s+", "", match.group(0))
    currency = (text[: match.start()] + text[match.end() :]).strip()
    last_dot, last_comma = raw.rfind("."), raw.rfind(",")
    decimal_sep = ""
    if last_dot >= 0 and last_comma >= 0:
        decimal_sep = "." if last_dot > last_comma else ","
    elif last_dot >= 0 or last_comma >= 0:
        sep = "." if last_dot >= 0 else ","
        # One separator with three digits after it is a thousands group
        # ("1.234"); otherwise it is the decimal mark ("13.05", "13,5").
        if raw.count(sep) == 1 and len(raw.rsplit(sep, 1)[1]) != 3:
            decimal_sep = sep
    if decimal_sep:
        whole, _, frac = raw.rpartition(decimal_sep)
        number = re.sub(r"[.,]", "", whole) + "." + frac
    else:
        number = re.sub(r"[.,]", "", raw)
    try:
        return currency, Decimal(number)
    except InvalidOperation:
        return None


def _is_at_historical_low(price: str, low: str) -> bool:
    """True only when both parse, share a currency and price <= low."""
    a, b = parse_money(price), parse_money(low)
    if a is None or b is None or a[0] != b[0]:
        return False
    return a[1] <= b[1]


def _text(node: Any) -> str:
    return " ".join(str(node.text_content()).split())


def parse_waitlist_html(fragment: str) -> list[dict[str, Any]]:
    """Return ``[{game, url, historical_low, offers: [{price, discount, shop}]}]``.

    Games whose block cannot be read are skipped; an empty list means the
    markup was not recognised and the caller should fall back to plain text.
    """
    if not (fragment or "").strip():
        return []
    try:
        root = lxml_html.fragment_fromstring(fragment, create_parent=True)
    except (ValueError, lxml_html.etree.ParserError):
        return []
    games: list[dict[str, Any]] = []
    for block in root.xpath("./div"):
        anchors = block.xpath("./a[1]")
        if not anchors:
            continue
        name = _text(anchors[0])
        if not name:
            continue
        low = _HISTORICAL_LOW_RE.search(_text(block))
        offers: list[dict[str, str]] = []
        for row in block.xpath(".//div"):
            if not (row.xpath("./a") and row.xpath("./span")):
                continue
            m = _OFFER_RE.match(_text(row))
            if m:
                # A voucher code is not repeated: it is third-party text and the
                # notification page carries it.
                shop, voucher, _ = m.group("shop").partition(" with voucher")
                offers.append(
                    {
                        "price": m.group("price"),
                        "discount": m.group("discount"),
                        "shop": shop.strip(),
                        "voucher": "yes" if voucher else "",
                    }
                )
        if not offers:
            continue
        games.append(
            {
                "game": name,
                "url": str(anchors[0].get("href") or ""),
                "historical_low": low.group(1) if low else "",
                "offers": offers,
            }
        )
    return games


def _best_offer(game: dict[str, Any]) -> dict[str, str]:
    def key(offer: dict[str, str]) -> Decimal:
        parsed = parse_money(offer["price"])
        return parsed[1] if parsed else Decimal("Infinity")

    return min(game["offers"], key=key)


def _game_rank(game: dict[str, Any]) -> tuple[int, int]:
    """Historical-low deals first, then the deepest discount."""
    best = _best_offer(game)
    at_low = _is_at_historical_low(best["price"], game["historical_low"])
    try:
        pct = abs(int(best["discount"].rstrip("%")))
    except ValueError:
        pct = 0
    return (0 if at_low else 1, -pct)


def _offer_text(offer: dict[str, str]) -> str:
    voucher = ", voucher needed" if offer.get("voucher") else ""
    return f"{offer['price']} ({offer['discount']}{voucher}) at {offer['shop']}"


def _game_line(game: dict[str, Any]) -> str:
    offers = sorted(
        game["offers"],
        key=lambda o: (parse_money(o["price"]) or ("", Decimal(10**9)))[1],
    )[:MAX_OFFERS_PER_GAME]
    line = f"{game['game']}: " + "; ".join(_offer_text(o) for o in offers)
    notes = []
    if _is_at_historical_low(offers[0]["price"], game["historical_low"]):
        notes.append("at its historical low")
    elif game["historical_low"]:
        notes.append(f"historical low {game['historical_low']}")
    return line + (f" ({', '.join(notes)})" if notes else "")


def build_deal_entry(article: dict[str, Any]) -> dict[str, Any]:
    """Turn one notification article into a digest entry, with no language model."""
    title = str(article.get("title") or "Waitlist deals").strip()
    games = parse_waitlist_html(str(article.get("content") or ""))
    games.sort(key=_game_rank)
    if games:
        shown = games[:MAX_GAMES_PER_NOTIFICATION]
        takeaways = [_game_line(g) for g in shown]
        hidden = len(games) - len(shown)
        if hidden > 0:
            takeaways.append(f"{hidden} more on {SERVICE_NAME}")
        lead = "; ".join(
            f"{g['game']} {_best_offer(g)['price']} ({_best_offer(g)['discount']})"
            for g in games[:_TLDR_GAMES]
        )
        more = len(games) - _TLDR_GAMES
        tldr = f"{len(games)} waitlist deal{'s' if len(games) != 1 else ''}: {lead}" + (
            f" and {more} more" if more > 0 else ""
        )
        summary = " ".join(takeaways)
    else:
        logger.warning("Could not parse waitlist notification %s", article.get("url"))
        plain = _plain_text(str(article.get("content") or ""))
        takeaways = []
        tldr = title
        summary = plain[:800]
    return {
        "title": title,
        "url": str(article.get("url") or ""),
        "summary": summary,
        "tldr": tldr,
        "key_takeaways": takeaways,
        "source": SERVICE_NAME,
        "category": DEALS_CATEGORY,
        "published_at": str(article.get("published_at") or ""),
        "kind": "article",
        "preference_score": None,
        "score_breakdown": None,
        "image_url": None,
        "topics": [],
        "entities": [],
        "novelty": 0,
        "relevance_to_you": "",
    }


def _plain_text(fragment: str) -> str:
    try:
        root = lxml_html.fragment_fromstring(fragment, create_parent=True)
    except (ValueError, lxml_html.etree.ParserError):
        return ""
    return _text(root)


def split_waitlist_articles(
    articles: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split ``articles`` into ``(deal notifications, everything else)``."""
    deals: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    for art in articles:
        (deals if is_waitlist_notification(art.get("url")) else rest).append(art)
    return deals, rest


def build_deal_entries(deal_articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest ``MAX_NOTIFICATIONS`` notifications as digest entries."""
    newest = sorted(
        deal_articles,
        key=lambda a: str(a.get("published_at") or ""),
        reverse=True,
    )[:MAX_NOTIFICATIONS]
    return [build_deal_entry(a) for a in newest]
