"""Tests for the opt-in source-priority score boost."""

from typing import Any

from condenseit.config import RelevanceConfig, load_config
from condenseit.pipeline.orchestrator import (
    _apply_source_priority_boost,
    _note_source_priority,
)


def _art(title: str, score: float) -> dict[str, Any]:
    return {
        "title": title,
        "url": f"https://x.example/{title}",
        "preference_score": score,
    }


def _priorities(arts: list[dict[str, Any]], *levels: int) -> dict[str, int]:
    return {a["url"]: p for a, p in zip(arts, levels, strict=True)}


def test_boost_default_is_noop() -> None:
    arts = [_art("a", 1.0), _art("b", 2.0)]
    _apply_source_priority_boost(arts, _priorities(arts, 3, 1), 0.0)
    assert [a["title"] for a in arts] == ["a", "b"]
    assert [a["preference_score"] for a in arts] == [1.0, 2.0]


def test_boost_reorders_by_priority() -> None:
    arts = [_art("normal", 3.0), _art("low", 4.0), _art("high", 2.5)]
    _apply_source_priority_boost(arts, _priorities(arts, 2, 3, 1), 1.0)
    assert arts[0]["title"] == "high"
    assert {a["title"]: a["preference_score"] for a in arts} == {
        "normal": 3.0,
        "low": 3.0,
        "high": 3.5,
    }


def test_boost_ignores_articles_without_priority() -> None:
    arts = [_art("a", 1.0)]
    _apply_source_priority_boost(arts, {}, 2.0)
    assert arts[0]["preference_score"] == 1.0


def test_feeds_sharing_a_title_keep_their_own_priority() -> None:
    """Priority is keyed by article, so equal source titles cannot collide."""
    seen: dict[str, int] = {}
    _note_source_priority([{"url": "u1", "source": "Same Title"}], 1, seen)
    _note_source_priority([{"url": "u2", "source": "Same Title"}], 3, seen)
    assert seen == {"u1": 1, "u2": 3}


def test_config_default_and_yaml(tmp_path) -> None:
    assert RelevanceConfig().source_priority_boost == 0.0
    cfg_yaml = tmp_path / "c.yaml"
    cfg_yaml.write_text("relevance:\n  source_priority_boost: 1.5\n", encoding="utf-8")
    assert load_config(cfg_yaml).relevance.source_priority_boost == 1.5
