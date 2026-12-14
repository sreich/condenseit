"""Deterministic digest markdown with numbered source references.

Each item renders as a one-line TL;DR, bullet takeaways (a numbered list when
the takeaways are ordered steps), an optional relevance note and a site-name
footer, and cites its ``[n]`` entry in the numbered ``Sources`` section at the
bottom.
"""

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from condenseit.digest.deals import category_sort_key

_STEP_PREFIX_RE = re.compile(r"^\s*(?:step\s+)?\d+\s*[.):]\s+", re.IGNORECASE)
_BULLET_PREFIX_RE = re.compile(r"^\s*[-*\u2022]\s+")


def site_name(url: str, fallback: str = "") -> str:
    """Return the site a URL belongs to (host without ``www.``), else ``fallback``."""
    host = (urlsplit((url or "").strip()).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host or fallback.strip()


def parse_takeaways(takeaways: Any) -> tuple[bool, list[str]]:
    """Clean takeaways and detect ordered steps.

    Returns ``(ordered, points)``. ``ordered`` is True when there are at least
    two points and every one starts with a step number (``1.``, ``2)``,
    ``Step 3:``); the numbers are then stripped so the renderer can number
    them. Bullet markers the model may have added are always stripped.
    """
    if not isinstance(takeaways, list):
        return False, []
    points = [str(t).strip() for t in takeaways if str(t).strip()]
    ordered = len(points) >= 2 and all(_STEP_PREFIX_RE.match(p) for p in points)
    cleaned = [
        (_STEP_PREFIX_RE if ordered else _BULLET_PREFIX_RE).sub("", p, count=1).strip()
        for p in points
    ]
    return ordered, [p for p in cleaned if p]


def build_digest_markdown(
    categorized: dict[str, list[dict[str, Any]]],
    changes: list[dict[str, str]] | None = None,
    videos: list[dict[str, Any]] | None = None,
) -> str:
    """Build digest markdown; every item cites a numbered entry in ``Sources``."""
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines: list[str] = [
        "# CondenseIt Digest",
        "",
        f"_{stamp}_",
        "",
    ]
    sources: list[tuple[str, str, str]] = []  # (title, url, site)

    def cite(title: str, url: str, site: str) -> int | None:
        if not url:
            return None
        sources.append((title, url, site))
        return len(sources)

    for category in sorted(categorized.keys(), key=category_sort_key):
        items = categorized[category]
        if not items:
            continue
        lines.append(f"## {category}")
        lines.append("")
        for item in items:
            lines.extend(_format_item(item, cite))
        lines.append("")

    if videos:
        lines.append("## Videos")
        lines.append("")
        for item in videos:
            lines.extend(_format_item(item, cite))
        lines.append("")

    if changes:
        lines.append("## Website changes")
        lines.append("")
        for change in changes:
            url = change.get("url", "")
            status = change.get("status", "updated")
            number = cite(url, url, site_name(url))
            ref = f" [{number}]" if number else ""
            lines.append(f"- **[{status}]({url})** — {url}{ref}")
        lines.append("")

    if len(lines) <= 4:
        lines.append("_No new items in this run._")

    if sources:
        lines.append("## Sources")
        lines.append("")
        for number, (title, url, site) in enumerate(sources, start=1):
            suffix = f" — {site}" if site else ""
            lines.append(f"{number}. [{title}]({url}){suffix}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def _format_item(item: dict[str, Any], cite: Any) -> list[str]:
    title = (item.get("title") or "Untitled").strip()
    url = (item.get("url") or "").strip()
    tldr = (item.get("tldr") or "").strip()
    summary = (item.get("summary") or "").strip()
    relevance = (item.get("relevance_to_you") or "").strip()
    site = site_name(url, (item.get("source") or "").strip())
    ordered, points = parse_takeaways(item.get("key_takeaways"))

    number = cite(title, url, site)
    ref = f" [{number}]" if number else ""
    heading = f"[{title}]({url})" if url else title

    out = [f"### {heading}{ref}", ""]
    if tldr:
        out += [f"**TL;DR:** {tldr}", ""]
    if points:
        out += [
            f"{i}. {p}" if ordered else f"- {p}" for i, p in enumerate(points, start=1)
        ]
        out.append("")
    elif summary and summary != tldr:
        out += [summary, ""]
    if relevance:
        out += [f"_For you:_ {relevance}", ""]
    footer = [part for part in (site, _short_date(item.get("published_at"))) if part]
    if footer:
        out += [f"_{' · '.join(footer)}_", ""]
    return out


def _short_date(value: Any) -> str:
    text = str(value or "").strip()
    return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else ""
