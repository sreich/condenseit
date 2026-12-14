"""Number-aware title matching in the read filter and story dedup."""

from pathlib import Path
from typing import Any

import pytest

from condenseit.pipeline.orchestrator import DigestPipeline, _title_numbers


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("CONDENSEIT_DATA_DIR", str(tmp_path / "data"))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "llm:\n  provider: openai\n  openai_base_url: http://localhost:1/v1\n"
        "  openai_model: m\n",
        encoding="utf-8",
    )
    with DigestPipeline(str(cfg)) as pipe:
        pipe._embed_provider = None
        yield pipe


def _art(title: str) -> dict[str, Any]:
    return {"title": title, "url": f"https://x.example/{title}"}


def _titles(articles: list[dict[str, Any]]) -> list[str]:
    return [a["title"] for a in articles]


def test_title_numbers_extracts_versions_and_ids() -> None:
    assert _title_numbers("solidcraft v0.64.0 released") == {"0.64.0"}
    assert _title_numbers("ge-proton11-15 released") == {"11-15"}
    assert _title_numbers("cve-2026-1234 in foo 7.4-rc7") == {"2026-1234", "7.4", "7"}
    assert _title_numbers("no numbers here") == frozenset()


def test_dedup_keeps_cve_titles_from_different_advisories(pipeline) -> None:
    ranked = [
        _art("ClearPress versions before 2026.12.13 for Perl (7 CVEs)"),
        _art("TimeDate versions before 2.37 for Perl (2 CVEs)"),
    ]
    assert _titles(pipeline._deduplicate_stories(ranked)) == _titles(ranked)


def test_dedup_keeps_consecutive_version_releases(pipeline) -> None:
    ranked = [
        _art("tangency-labs/solidcraft: SolidCraft v0.65.0"),
        _art("tangency-labs/solidcraft: SolidCraft v0.64.0"),
    ]
    assert _titles(pipeline._deduplicate_stories(ranked)) == _titles(ranked)


def test_dedup_still_merges_near_duplicates_with_same_numbers(pipeline) -> None:
    ranked = [
        _art("Linux 7.4-rc7 released with scheduler fix"),
        _art("Linux 7.4-rc7 released, scheduler fix included"),
        _art("Mesa 26.3.2 released"),
    ]
    assert _titles(pipeline._deduplicate_stories(ranked)) == [
        "Linux 7.4-rc7 released with scheduler fix",
        "Mesa 26.3.2 released",
    ]


def test_read_filter_keeps_other_proton_build(pipeline) -> None:
    pipeline.store.mark_article_read(
        "https://x.example/read", "GE-Proton11-18 Released - bugged, do not use."
    )
    articles = [
        _art("GE-Proton11-15 Released - bugged, do not use."),
        _art("GE-Proton11-18 Released - bugged, do not use!"),
    ]
    kept = pipeline._filter_read(articles)
    assert _titles(kept) == ["GE-Proton11-15 Released - bugged, do not use."]


def test_read_filter_keeps_next_release_of_read_title(pipeline) -> None:
    pipeline.store.mark_article_read(
        "https://x.example/r2", "tangency-labs/solidcraft: SolidCraft v0.64.0"
    )
    kept = pipeline._filter_read([_art("tangency-labs/solidcraft: SolidCraft v0.65.0")])
    assert len(kept) == 1


def test_read_filter_still_hides_same_story_same_numbers(pipeline) -> None:
    pipeline.store.mark_article_read(
        "https://x.example/r3", "Turla turns Kazuar backdoor into P2P botnet 2.0"
    )
    kept = pipeline._filter_read(
        [_art("Russian hackers turn Kazuar backdoor into modular P2P botnet 2.0")]
    )
    assert kept == []
