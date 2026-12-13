"""Tests for the article summarization prompt (profile injection, specifics)."""

import json
from typing import Any
from unittest.mock import MagicMock, patch

from condenseit.config import AppConfig
from condenseit.providers.base import (
    build_chat_user_prompt,
    parse_summary_response,
)
from condenseit.providers.factory import build_summarizer
from condenseit.providers.openai_provider import OpenAISummarizer

PROFILE = "Linux gamer on AMD hardware; cares about Mesa, RADV and kernel perf."


def test_prompt_injects_profile_summary_before_the_task() -> None:
    prompt = build_chat_user_prompt("T", "C", profile_summary=PROFILE)
    assert f"Reader profile: {PROFILE}" in prompt
    assert prompt.index("Reader profile") < prompt.index("Analyze this article")
    assert "why this matters to the reader profile" in prompt


def test_prompt_without_profile_has_no_reader_block() -> None:
    prompt = build_chat_user_prompt("T", "C")
    assert "Reader profile" not in prompt
    assert '"relevance_to_you": ""' in prompt


def test_prompt_profile_is_compacted_and_capped() -> None:
    prompt = build_chat_user_prompt("T", "C", profile_summary="a\n\n  b " + "x" * 2000)
    line = next(ln for ln in prompt.splitlines() if ln.startswith("Reader profile"))
    assert line.startswith("Reader profile: a b x")
    assert line.endswith("...")
    assert len(line) < 700


def test_prompt_asks_for_concrete_technical_specifics() -> None:
    prompt = build_chat_user_prompt("T", "C")
    for needle in ("version numbers", "performance figures", "CVE IDs", "hardware"):
        assert needle in prompt
    assert "release highlights" in prompt
    assert "do not invent" in prompt
    assert '"relevance_to_you"' in prompt
    assert "one short bullet" in prompt
    assert "step-by-step" in prompt


def test_prompt_keeps_title_and_content_last() -> None:
    prompt = build_chat_user_prompt("My Title", "Body text")
    assert prompt.endswith("Title: My Title\nContent: Body text")


def test_summarizer_sends_profile_in_user_message() -> None:
    summarizer = OpenAISummarizer("m", "http://x/v1", profile_summary=PROFILE)
    captured: dict[str, Any] = {}

    def fake_chat(messages: list[dict[str, str]], max_tokens: int | None = None) -> str:
        captured["messages"] = messages
        return json.dumps({"tldr": "t", "relevance_to_you": "Matters: Mesa."})

    with patch.object(summarizer, "_chat", side_effect=fake_chat):
        result = summarizer.summarize_article({"title": "T", "content": "C"})

    assert PROFILE in captured["messages"][1]["content"]
    assert result["relevance_to_you"] == "Matters: Mesa."


def test_factory_passes_profile_summary() -> None:
    cfg = AppConfig()
    cfg.llm.provider = "openai"
    cfg.llm.openai_base_url = "http://localhost:1/v1"
    cfg.llm.openai_model = "m"
    cfg.relevance.profile_summary = PROFILE
    store = MagicMock()
    store.get_setting.return_value = ""
    with patch("condenseit.providers.factory.SecureKeyStore") as keys:
        keys.return_value.get_key.return_value = ""
        summarizer = build_summarizer(cfg, store)
    assert isinstance(summarizer, OpenAISummarizer)
    assert summarizer.profile_summary == PROFILE


def test_parse_keeps_relevance_and_bullet_takeaways() -> None:
    raw = json.dumps(
        {
            "tldr": "Mesa 26.3.2 fixes RADV hangs on RDNA4.",
            "key_takeaways": ["RADV: fixes GPU hang (issue #1234)", "+8% in Doom"],
            "summary": "s",
            "relevance_to_you": "You run RADV.",
        }
    )
    parsed = parse_summary_response(raw)
    assert parsed["relevance_to_you"] == "You run RADV."
    assert len(parsed["key_takeaways"]) == 2
