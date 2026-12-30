"""Reasoning-tag filtering, friendly errors, and portable message shapes."""

from __future__ import annotations

import pytest

from src.llm.stream_utils import (
    ThinkTagFilter,
    filter_reasoning,
    friendly_llm_error,
    strip_reasoning,
)


@pytest.mark.parametrize(
    "chunks, expected",
    [
        (["Hello ", "world"], "Hello world"),
        (["<think>abc</think>Answer"], "Answer"),
        (["<th", "ink>a", "bc</thi", "nk>\n\nAns", "wer"], "Answer"),
        (["a < b and ", "<b>bold</b>"], "a < b and <b>bold</b>"),
        (["x <", "thinking>hidden</thinking> y"], "x y"),
        (["Use List<", "T> here"], "Use List<T> here"),
    ],
)
def test_filter_reasoning(chunks, expected):
    out = "".join(filter_reasoning(iter(chunks)))
    assert " ".join(out.split()) == " ".join(expected.split())


def test_unterminated_think_is_dropped():
    f = ThinkTagFilter()
    assert f.feed("<think>still thinking") == ""
    assert f.flush() == ""


def test_strip_reasoning_handles_stray_closing_tag():
    assert strip_reasoning("plan plan</think>\nFinal") == "Final"
    assert strip_reasoning("<think>x</think>Final") == "Final"
    assert strip_reasoning("No tags") == "No tags"


def test_friendly_errors():
    class NotFoundError(Exception):
        status_code = 404

    class BadRequestError(Exception):
        status_code = 400

    assert "model wasn't found" in friendly_llm_error(NotFoundError("x"))
    assert "too long" in friendly_llm_error(
        BadRequestError("This model's maximum context length is 8192 tokens")
    )
    assert (
        friendly_llm_error(RuntimeError("weird"))
        == "The model call failed. Please try again."
    )


def test_single_prompt_mode_merges_system_and_same_role_turns(monkeypatch):
    from src.llm.openai_client import normalize_chat_messages

    msgs = [
        {"role": "system", "content": "A"},
        {"role": "system", "content": "B"},
        {"role": "user", "content": "u1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a1"},
    ]
    out = normalize_chat_messages(msgs)
    assert out[0] == {"role": "system", "content": "A\n\nB"}
    assert out[1] == {"role": "user", "content": "u1\n\nu2"}
    assert out[2]["role"] == "assistant"

    monkeypatch.setenv("PROMPT_MODE", "multi")
    assert normalize_chat_messages(msgs) == msgs


def test_responses_api_conversion():
    from src.llm.openai_client import to_responses_input

    m = {
        "role": "user",
        "content": [
            {"type": "text", "text": "hi"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA"}},
        ],
    }
    out = to_responses_input(m)
    assert out["content"][0] == {"type": "input_text", "text": "hi"}
    assert out["content"][1] == {
        "type": "input_image",
        "image_url": "data:image/png;base64,AA",
    }


def test_real_secure_chat_prompt_is_one_system_message():
    from src.llm.config import LLMConfig
    from src.llm.router import create_advisor

    advisor = create_advisor(LLMConfig(enabled=False, model="some/open-model"))
    msgs = advisor._build_secure_chat_messages(
        messages=[{"role": "user", "content": "سلام"}],
        api_system_prompt=None,
        api_user_message=None,
        dark_recon_ctx=None,
    )
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert "Scope rules" in msgs[0]["content"]
    assert "language the user writes in" in msgs[0]["content"]
