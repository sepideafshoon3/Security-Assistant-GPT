"""Provider-agnostic helpers around a model's text stream.

These keep model swaps painless:

* ``ThinkTagFilter`` / ``strip_reasoning`` remove ``<think>...</think>``
  reasoning that many open models (DeepSeek-R1, Qwen3, Nemotron, ...) put
  straight into the answer text.
* ``friendly_llm_error`` turns provider SDK exceptions into a short message a
  user can act on (wrong key, unknown model, context too long, ...).
* ``stream_with_image_fallback`` retries without images when a text-only model
  rejects them.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator
from typing import Any

logger = logging.getLogger(__name__)

_OPEN_TAGS = ("<think>", "<thinking>", "<reasoning>")
_CLOSE_FOR = {
    "<think>": "</think>",
    "<thinking>": "</thinking>",
    "<reasoning>": "</reasoning>",
}
_MAX_TAG = max(len(t) for t in (*_OPEN_TAGS, *_CLOSE_FOR.values()))


class ThinkTagFilter:
    """Streaming filter that drops ``<think>...</think>`` blocks.

    Chunks can split a tag anywhere, so a short tail that might be the start
    of a tag is held back until the next chunk decides it.
    """

    def __init__(self) -> None:
        self._buffer = ""
        self._close_tag: str | None = None

    def feed(self, piece: str) -> str:
        self._buffer += piece
        out: list[str] = []
        while self._buffer:
            if self._close_tag is not None:
                idx = self._buffer.find(self._close_tag)
                if idx == -1:
                    # Keep only what could be the start of the closing tag.
                    self._buffer = self._buffer[-(len(self._close_tag) - 1) :]
                    break
                self._buffer = self._buffer[idx + len(self._close_tag) :].lstrip()
                self._close_tag = None
                continue

            lower = self._buffer.lower()
            positions = [(lower.find(t), t) for t in _OPEN_TAGS if t in lower]
            if positions:
                idx, tag = min(positions)
                out.append(self._buffer[:idx])
                self._buffer = self._buffer[idx + len(tag) :]
                self._close_tag = _CLOSE_FOR[tag]
                continue

            # No full opening tag. Hold back a tail that could start one.
            lt = self._buffer.rfind("<")
            if lt != -1 and len(self._buffer) - lt < _MAX_TAG:
                tail = lower[lt:]
                if any(t.startswith(tail) for t in _OPEN_TAGS):
                    out.append(self._buffer[:lt])
                    self._buffer = self._buffer[lt:]
                    break
            out.append(self._buffer)
            self._buffer = ""
        return "".join(out)

    def flush(self) -> str:
        rest = "" if self._close_tag is not None else self._buffer
        self._buffer = ""
        return rest


_THINK_BLOCK_RE = re.compile(
    r"<(think|thinking|reasoning)>.*?(</\1>|$)", re.IGNORECASE | re.DOTALL
)
_STRAY_CLOSE_RE = re.compile(
    r"^.*?</(think|thinking|reasoning)>", re.IGNORECASE | re.DOTALL
)


def strip_reasoning(text: str) -> str:
    """Non-streaming version: also handles a reply that *starts* mid-reasoning
    (some templates drop the opening tag and only emit ``</think>``)."""
    if not text:
        return text
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _STRAY_CLOSE_RE.sub("", cleaned, count=1)
    return cleaned.strip()


def filter_reasoning(stream: Iterator[str]) -> Iterator[str]:
    f = ThinkTagFilter()
    started = False
    for piece in stream:
        out = f.feed(piece)
        if not started:
            out = out.lstrip()
        if out:
            started = True
            yield out
    rest = f.flush()
    if rest and (started or rest.strip()):
        yield rest if started else rest.lstrip()


def friendly_llm_error(exc: BaseException) -> str:
    """A short, actionable message for a failed model call."""
    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    text = str(exc)
    lower = text.lower()

    if name == "AuthenticationError" or status == 401:
        return (
            "The AI provider rejected the API key. Check OPENAI_API_KEY on the server."
        )
    if name == "PermissionDeniedError" or status == 403:
        return "This API key isn't allowed to use the configured model."
    if name == "NotFoundError" or status == 404:
        return (
            "The configured model wasn't found at the provider. "
            "Check LLM_MODEL and OPENAI_BASE_URL on the server."
        )
    if name == "RateLimitError" or status == 429:
        return "The AI provider is rate-limiting requests right now. Please try again in a moment."
    if "context" in lower and (
        "length" in lower or "window" in lower or "too long" in lower
    ):
        return "This conversation is too long for the model. Start a new chat or attach smaller files."
    if name in {"APITimeoutError", "Timeout", "ReadTimeout"} or "timed out" in lower:
        return "The AI provider took too long to answer. Please try again."
    if name == "APIConnectionError":
        return "Couldn't reach the AI provider. Check the server's network and OPENAI_BASE_URL."
    if status is not None and int(status) >= 500:
        return "The AI provider had an internal error. Please try again."
    if name == "BadRequestError" or status == 400:
        return f"The AI provider rejected the request: {_short(text)}"
    return "The model call failed. Please try again."


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def stream_with_image_fallback(
    make_stream: Callable[[list[dict[str, Any]]], Iterator[str]],
    messages: list[dict[str, Any]],
    text_only_messages: Callable[[], list[dict[str, Any]]] | None,
) -> Iterator[str]:
    """Run ``make_stream(messages)``; if it fails *before producing any text*
    and the request contained images, retry once with the text-only messages
    (for models without vision). Errors are re-raised with a friendly message.
    """
    produced = False
    try:
        for piece in make_stream(messages):
            produced = True
            yield piece
        return
    except Exception as e:  # noqa: BLE001
        if produced or text_only_messages is None:
            logger.exception("[llm] stream failed")
            raise RuntimeError(friendly_llm_error(e)) from e
        logger.warning(
            "[llm] request with images failed (%s: %s); retrying without images",
            type(e).__name__,
            _short(str(e)),
        )

    try:
        yield from make_stream(text_only_messages())
    except Exception as e:  # noqa: BLE001
        logger.exception("[llm] text-only retry failed")
        raise RuntimeError(friendly_llm_error(e)) from e
