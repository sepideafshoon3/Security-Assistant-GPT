"""Uploading attachments and sending them through /chat (LLM stubbed)."""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

PNG_SIZE = (40, 30)


def _png_bytes() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", PNG_SIZE, (200, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


class FakeAdvisor:
    """Stands in for the LLM. ``script`` is a list of either a list of text
    chunks to stream, or an exception to raise, one entry per call."""

    def __init__(self, script):
        self.client = object()
        self.config = SimpleNamespace(enabled=True, model="fake-model")
        self.script = list(script)
        self.calls: list[list[dict]] = []

    def secure_chat_stream(self, messages, **_kw):
        self.calls.append(messages)
        step = self.script.pop(0) if self.script else ["ok"]
        if isinstance(step, Exception):
            raise step
        yield from step

    def secure_chat(self, messages, **_kw):
        return "<think>hmm</think>Title: Reviewing app.py"


@pytest.fixture()
def token(signup):
    return signup()["access_token"]


@pytest.fixture()
def use_test_db(monkeypatch, db_session_factory):
    # Background persistence opens its own session via SessionLocal.
    monkeypatch.setattr("src.api.routers.chat.SessionLocal", db_session_factory)


def _install(monkeypatch, advisor):
    monkeypatch.setattr(
        "src.api.routers.chat.resolve_llm_advisor", lambda _model=None: advisor
    )


def _events(response) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


def _upload(client, headers, name, data, ctype):
    return client.post(
        "/attachments", files={"file": (name, data, ctype)}, headers=headers
    )


def test_upload_text_image_and_reject_binary(client, token, auth_headers):
    h = auth_headers(token)

    text = _upload(client, h, "app.py", b"print('hi')\n", "text/x-python")
    assert text.status_code == 201, text.text
    assert text.json()["kind"] == "file"

    image = _upload(client, h, "shot.png", _png_bytes(), "image/png")
    assert image.status_code == 201, image.text
    assert image.json()["kind"] == "image"

    binary = _upload(
        client, h, "a.bin", b"\x00\x01\x02\xff" * 50, "application/octet-stream"
    )
    assert binary.status_code == 400
    assert "Unsupported" in binary.json()["detail"]


def test_upload_requires_auth(client):
    r = client.post("/attachments", files={"file": ("a.txt", b"x", "text/plain")})
    assert r.status_code == 401


def test_chat_sends_attachments_to_the_model_and_persists_them(
    client, token, auth_headers, monkeypatch, use_test_db
):
    h = auth_headers(token)
    advisor = FakeAdvisor([["Looks ", "fine."]])
    _install(monkeypatch, advisor)

    f = _upload(client, h, "app.py", b"SECRET_MARKER = 1\n", "text/plain").json()
    img = _upload(client, h, "shot.png", _png_bytes(), "image/png").json()

    r = client.post(
        "/chat",
        json={
            "conversation_id": None,
            "messages": [{"role": "user", "content": "review this"}],
            "attachment_ids": [f["id"], img["id"]],
        },
        headers=h,
    )
    assert r.status_code == 200
    events = _events(r)
    assert events[0]["type"] == "start"
    assert events[-1]["type"] == "done"
    conv_id = events[0]["conversation_id"]

    sent = advisor.calls[0][-1]
    assert sent["role"] == "user"
    assert isinstance(sent["content"], list)
    text_part = sent["content"][0]["text"]
    assert '<attachment filename="app.py">' in text_part
    assert "SECRET_MARKER" in text_part
    assert text_part.rstrip().endswith("review this")
    assert sent["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")

    msgs = client.get(f"/conversations/{conv_id}/messages", headers=h).json()
    roles = [m["role"] for m in msgs["messages"]]
    assert roles == ["user", "assistant"]
    assert msgs["messages"][1]["content"] == "Looks fine."
    names = [a["filename"] for a in msgs["messages"][0]["attachments"]]
    assert names == ["app.py", "shot.png"]

    content = client.get(f"/attachments/{img['id']}/content", headers=h)
    assert content.status_code == 200
    assert content.headers["content-type"] == "image/png"

    # An attachment can only be sent once.
    again = client.post(
        "/chat",
        json={
            "conversation_id": conv_id,
            "messages": [{"role": "user", "content": "again"}],
            "attachment_ids": [f["id"]],
        },
        headers=h,
    )
    assert again.status_code == 400


def test_attachment_only_message_is_allowed(
    client, token, auth_headers, monkeypatch, use_test_db
):
    h = auth_headers(token)
    advisor = FakeAdvisor([["ok"]])
    _install(monkeypatch, advisor)
    f = _upload(client, h, "notes.md", b"# notes", "text/markdown").json()

    r = client.post(
        "/chat",
        json={
            "messages": [{"role": "user", "content": ""}],
            "attachment_ids": [f["id"]],
        },
        headers=h,
    )
    assert r.status_code == 200
    assert isinstance(advisor.calls[0][-1]["content"], str)
    assert "notes.md" in advisor.calls[0][-1]["content"]


def test_text_only_model_gets_retried_without_images(
    client, token, auth_headers, monkeypatch, use_test_db
):
    h = auth_headers(token)
    advisor = FakeAdvisor([ValueError("image input not supported"), ["no ", "vision"]])
    _install(monkeypatch, advisor)
    img = _upload(client, h, "shot.png", _png_bytes(), "image/png").json()

    r = client.post(
        "/chat",
        json={
            "messages": [{"role": "user", "content": "what is this?"}],
            "attachment_ids": [img["id"]],
        },
        headers=h,
    )
    events = _events(r)
    assert events[-1]["type"] == "done"
    assert len(advisor.calls) == 2
    retry_content = advisor.calls[1][-1]["content"]
    assert isinstance(retry_content, str)
    assert "can't see images" in retry_content


def test_vision_off_never_sends_images(
    client, token, auth_headers, monkeypatch, use_test_db
):
    monkeypatch.setenv("LLM_SUPPORTS_VISION", "0")
    h = auth_headers(token)
    advisor = FakeAdvisor([["ok"]])
    _install(monkeypatch, advisor)
    img = _upload(client, h, "shot.png", _png_bytes(), "image/png").json()

    client.post(
        "/chat",
        json={
            "messages": [{"role": "user", "content": "hi"}],
            "attachment_ids": [img["id"]],
        },
        headers=h,
    )
    assert len(advisor.calls) == 1
    assert isinstance(advisor.calls[0][-1]["content"], str)


def test_reasoning_is_stripped_from_the_stream_and_title(
    client, token, auth_headers, monkeypatch, use_test_db
):
    h = auth_headers(token)
    advisor = FakeAdvisor([["<thi", "nk>planning...</th", "ink>Hello", " there"]])
    _install(monkeypatch, advisor)

    r = client.post(
        "/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=h
    )
    events = _events(r)
    text = "".join(e["text"] for e in events if e["type"] == "chunk")
    assert text == "Hello there"

    convs = client.get("/conversations", headers=h).json()["conversations"]
    assert convs[0]["theme"] == "Reviewing app.py"


def test_model_errors_are_reported_in_plain_words(
    client, token, auth_headers, monkeypatch, use_test_db
):
    class AuthenticationError(Exception):
        status_code = 401

    h = auth_headers(token)
    _install(monkeypatch, FakeAdvisor([AuthenticationError("invalid key sk-...")]))

    r = client.post(
        "/chat", json={"messages": [{"role": "user", "content": "hi"}]}, headers=h
    )
    events = _events(r)
    assert events[-1]["type"] == "error"
    assert "API key" in events[-1]["message"]
    assert "sk-" not in events[-1]["message"]


def test_other_users_cannot_read_or_send_my_attachment(
    client, signup, auth_headers, monkeypatch, use_test_db
):
    alice = auth_headers(signup("alice@example.com")["access_token"])
    bob = auth_headers(signup("bob@example.com")["access_token"])
    _install(monkeypatch, FakeAdvisor([["ok"]]))
    img = _upload(client, alice, "shot.png", _png_bytes(), "image/png").json()

    assert (
        client.get(f"/attachments/{img['id']}/content", headers=bob).status_code == 404
    )
    r = client.post(
        "/chat",
        json={
            "messages": [{"role": "user", "content": "x"}],
            "attachment_ids": [img["id"]],
        },
        headers=bob,
    )
    assert r.status_code == 400


def test_history_is_trimmed_to_the_context_budget(monkeypatch):
    from src.api.attachments import build_llm_messages

    monkeypatch.setenv("LLM_MAX_CONTEXT_CHARS", "250")
    msgs = [
        SimpleNamespace(role=r, content=c * 100, attachments=[])
        for r, c in [("user", "a"), ("assistant", "b"), ("user", "c")]
    ]
    out = build_llm_messages(msgs, include_images=True)
    assert [m["content"][0] for m in out] == ["c"]
    assert out[0]["role"] == "user"
