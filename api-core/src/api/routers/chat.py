from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from time import time
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.attachments import (
    build_llm_messages,
    has_images,
    max_files_per_message,
    vision_mode,
)
from src.api.generation import (
    Generation,
    GenerationAlreadyRunningError,
    generation_manager,
)
from src.api.state import (
    chat_memory,
    executor,
    online_learning_dispatcher,
    resolve_llm_advisor,
)
from src.db.models import Attachment, Conversation, Message, User
from src.db.session import SessionLocal, get_db
from src.learning.online_learning_events import ChatTurnEvent
from src.llm.stream_utils import (
    filter_reasoning,
    friendly_llm_error,
    stream_with_image_fallback,
    strip_reasoning,
)
from src.prompts.task_prompts import build_title_gen_messages
from src.security.audit import audit_log
from src.security.auth import get_current_user
from src.security.rate_limit import CHAT_RATE_LIMIT, WRITE_RATE_LIMIT, limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])


async def _maybe_generate_title(
    conversation: Conversation,
    advisor: Any,
    first_user_message: str,
    db: Session,
) -> None:
    if not conversation.title_is_generated:
        return
    try:
        raw_title = await run_in_threadpool(
            advisor.secure_chat,
            messages=build_title_gen_messages(first_user_message),
        )
        title = strip_reasoning(raw_title or "").splitlines()[0:1]
        title = (title[0] if title else "").strip().strip("\"'`*#").strip()
        if title.lower().startswith("title:"):
            title = title[6:].strip()
        if title:
            conversation.title = title[:255]
            conversation.title_is_generated = False
            db.commit()
    except Exception:
        logger.exception("[chat] title generation failed | id=%s", conversation.id)


def _persist_stream_reply(
    db: Session, conversation: Conversation, content: str
) -> None:
    """Save the assistant's reply once a streamed response finishes or is
    interrupted. Called with whatever text was generated so far in both
    cases — a stopped generation keeps its partial answer, same as most
    chat apps do when you hit "stop"."""
    if not content:
        return
    db.add(
        Message(
            conversation_id=conversation.id,
            role="assistant",
            content=content,
        )
    )
    conversation.updated_at = datetime.now(UTC)
    db.commit()


def _sse(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload)}\n\n".encode()


def _persist_reply(conversation_id: str, content: str) -> None:
    """Persist the assistant reply from the background task.

    Opens its own session: the request-scoped one from ``get_db`` is closed
    by the time a refreshed/disconnected client's generation finishes.
    """
    content = strip_reasoning(content)
    if not content:
        return
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)
        if conversation is None:  # deleted while it was generating
            return
        _persist_stream_reply(db, conversation, content)


async def _auto_title(
    conversation_id: str, advisor: Any, first_user_message: str
) -> None:
    with SessionLocal() as db:
        conversation = db.get(Conversation, conversation_id)
        if conversation is not None and conversation.title_is_generated:
            await _maybe_generate_title(conversation, advisor, first_user_message, db)


async def _sse_from_generation(
    gen: Generation, *, send_start: bool, send_snapshot: bool
) -> AsyncIterator[bytes]:
    """SSE body that *follows* a background generation.

    Closing this stream (page refresh, closed tab, network drop) does NOT
    stop the generation — only POST /conversations/{id}/stop does.
    """
    if send_start:
        yield _sse({"type": "start", "conversation_id": gen.conversation_id})

    start_index = 0
    if send_snapshot:
        # No await between these two lines, so text and index are consistent.
        start_index = len(gen.chunks)
        yield _sse({"type": "snapshot", "text": "".join(gen.chunks)})

    async for piece in generation_manager.subscribe(gen, start_index):
        yield _sse({"type": "chunk", "text": piece})

    if gen.error is not None:
        yield _sse({"type": "error", "message": gen.error})
        return
    yield _sse(
        {
            "type": "done",
            "conversation_id": gen.conversation_id,
            "stopped": gen.stopped,
        }
    )


def _get_owned_conversation(
    conversation_id: str, current_user: User, db: Session
) -> Conversation:
    conversation = (
        db.query(Conversation)
        .filter(
            Conversation.id == conversation_id,
            Conversation.user_id == current_user.id,
        )
        .first()
    )
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conversation


# ============================================================
# Generation control: status / re-attach after refresh / stop
# ============================================================


@router.get("/generations/active")
async def list_active_generations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, list[str]]:
    """Ids of the caller's conversations that are mid-reply right now.

    The console calls this once on load to decide which conversations to
    re-attach to. Asking ``generation-status`` for every conversation instead
    cost one request (plus a CORS preflight and a DB lookup) per sidebar
    entry, every page load.
    """
    active = generation_manager.active_ids()
    if not active:
        return {"conversation_ids": []}
    rows = (
        db.query(Conversation.id)
        .filter(Conversation.user_id == current_user.id, Conversation.id.in_(active))
        .all()
    )
    return {"conversation_ids": [row[0] for row in rows]}


@router.get("/conversations/{conversation_id}/generation-status")
async def get_generation_status(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    _get_owned_conversation(conversation_id, current_user, db)
    return {"is_generating": generation_manager.is_active(conversation_id)}


@router.get("/conversations/{conversation_id}/stream", response_model=None)
async def reattach_generation_stream(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Re-attach to a running generation (e.g. after a page refresh).

    Sends one ``snapshot`` event with everything generated so far, then
    live ``chunk`` events until ``done``. 204 if nothing is running.
    """
    _get_owned_conversation(conversation_id, current_user, db)
    gen = generation_manager.get(conversation_id)
    if gen is None:
        return Response(status_code=204)
    return StreamingResponse(
        _sse_from_generation(gen, send_start=False, send_snapshot=True),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


@router.post("/conversations/{conversation_id}/stop")
@limiter.limit(WRITE_RATE_LIMIT)
async def stop_generation(
    request: Request,
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, bool]:
    """Explicit Stop. The only thing that cancels a generation."""
    _get_owned_conversation(conversation_id, current_user, db)
    return {"stopping": generation_manager.stop(conversation_id)}


# ============================================================
# /chat: core chat endpoint (SSE streaming)
# ============================================================


@router.post("/chat")
@limiter.limit(CHAT_RATE_LIMIT)
async def chat(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    try:
        data: Any = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid JSON body.") from None
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON body.")
    conversation_id: str | None = data.get("conversation_id")
    raw_messages: list[Any] = data.get("messages") or []
    raw_attachment_ids: list[Any] = data.get("attachment_ids") or []
    advisor = resolve_llm_advisor(data.get("model"))

    if (
        advisor is None
        or advisor.client is None
        or not getattr(advisor.config, "enabled", False)
    ):
        raise HTTPException(
            status_code=503, detail="LLM chat is disabled or unavailable."
        )

    # Only the newest user message is taken from the client; the history
    # always comes from the database, so a client can't rewrite it.
    user_text = ""
    for m in reversed(raw_messages):
        if isinstance(m, dict) and str(m.get("role", "user")) == "user":
            user_text = str(m.get("content") or "").strip()
            break

    attachment_ids = [str(a) for a in raw_attachment_ids if a][:100]
    if len(attachment_ids) > max_files_per_message():
        raise HTTPException(
            status_code=400,
            detail=f"You can attach at most {max_files_per_message()} files per message.",
        )
    attachments: list[Attachment] = []
    if attachment_ids:
        attachments = (
            db.query(Attachment)
            .filter(
                Attachment.id.in_(attachment_ids),
                Attachment.user_id == current_user.id,
                Attachment.message_id.is_(None),
            )
            .all()
        )
        if len(attachments) != len(set(attachment_ids)):
            raise HTTPException(
                status_code=400,
                detail="One or more attachments are missing or were already sent. "
                "Please attach them again.",
            )
        order = {aid: i for i, aid in enumerate(attachment_ids)}
        attachments.sort(key=lambda a: order[a.id])

    if not user_text and not attachments:
        raise HTTPException(status_code=400, detail="No valid messages provided.")

    conversation: Conversation | None = None
    if conversation_id:
        conversation = (
            db.query(Conversation)
            .filter(
                Conversation.id == conversation_id,
                Conversation.user_id == current_user.id,
            )
            .first()
        )
        if conversation is None:
            raise HTTPException(status_code=404, detail="Conversation not found")

    if conversation is not None and generation_manager.is_active(conversation.id):
        raise HTTPException(
            status_code=409,
            detail="This conversation is still generating a reply.",
        )

    is_first_turn = conversation is None
    if conversation is None:
        conversation = Conversation(user_id=current_user.id)
        db.add(conversation)
        db.commit()
        db.refresh(conversation)

    num_history = len(conversation.messages)

    user_message = Message(
        conversation_id=conversation.id,
        role="user",
        content=user_text,
    )
    db.add(user_message)
    db.flush()
    for att in attachments:
        att.message_id = user_message.id
    conversation.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(conversation)

    stored = list(conversation.messages)
    mode = vision_mode()
    llm_messages = build_llm_messages(stored, include_images=mode != "off")
    text_only = None
    if mode == "auto" and has_images(llm_messages):

        def text_only() -> list[dict[str, Any]]:
            return build_llm_messages(stored, include_images=False)

    audit_log(
        "chat_request",
        {
            "conversation_id": conversation.id,
            "user_id": current_user.id,
            "num_history_messages": num_history,
            "num_attachments": len(attachments),
            "uses_knowledge_file": False,
        },
    )

    conversation_pk = conversation.id
    first_user_text = user_text or ", ".join(a.filename for a in attachments)

    def make_stream(msgs: list[dict[str, Any]]):
        return advisor.secure_chat_stream(messages=msgs)

    try:
        gen = generation_manager.start(
            conversation_pk,
            filter_reasoning(
                stream_with_image_fallback(make_stream, llm_messages, text_only)
            ),
            persist=lambda text: _persist_reply(conversation_pk, text),
            after=(
                (lambda: _auto_title(conversation_pk, advisor, first_user_text))
                if is_first_turn
                else None
            ),
        )
    except GenerationAlreadyRunningError as e:
        raise HTTPException(
            status_code=409, detail="This conversation is still generating a reply."
        ) from e

    return StreamingResponse(
        _sse_from_generation(gen, send_start=True, send_snapshot=False),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


# ============================================================
# OpenAI-compatible endpoint
# ============================================================


@router.post("/v1/chat/completions")
@limiter.limit(CHAT_RATE_LIMIT)
async def openai_compatible_chat(
    request: Request,
    body: dict[str, Any] = Body(...),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    messages: list[dict[str, Any]] = body.get("messages") or []
    from src.llm.model_config import get_chat_model

    model_name: str = (
        body.get("model")
        or getattr(getattr(executor.llm_advisor, "config", None), "model_name", None)
        or getattr(getattr(executor.llm_advisor, "config", None), "model", None)
        or get_chat_model()
    )
    advisor = resolve_llm_advisor(body.get("model"))

    if (
        advisor is None
        or advisor.client is None
        or not getattr(advisor.config, "enabled", False)
    ):
        raise HTTPException(
            status_code=503, detail="LLM chat is disabled or unavailable."
        )

    conversation_id: str | None = body.get("conversation_id") or request.headers.get(
        "X-Conversation-ID"
    )

    new_messages: list[dict[str, str]] = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role", "user"))
        content = str(m.get("content", ""))
        if content:
            new_messages.append({"role": role, "content": content})

    if not new_messages:
        raise HTTPException(status_code=400, detail="No valid messages provided.")

    last_user_msg: dict[str, str] | None = None
    for m in reversed(new_messages):
        if m["role"] == "user":
            last_user_msg = m
            break
    if last_user_msg is None:
        last_user_msg = new_messages[-1]

    if not conversation_id:
        conversation_id = str(uuid.uuid4())
        history: list[dict[str, str]] = []
    else:
        if not chat_memory.conversation_exists(current_user.id, conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found")
        try:
            history = chat_memory.load_history(current_user.id, conversation_id) or []
        except Exception as e:
            logger.warning(
                "[openai_chat] load history failed | id=%s error=%r", conversation_id, e
            )
            history = []

    llm_messages: list[dict[str, str]] = history + [last_user_msg]

    try:
        reply_text: str = await run_in_threadpool(
            advisor.secure_chat, messages=llm_messages
        )
    except Exception as e:
        logger.exception(
            "[openai_chat] secure_chat failed | id=%s error=%r", conversation_id, e
        )
        raise HTTPException(status_code=502, detail=friendly_llm_error(e)) from e

    reply_text = strip_reasoning(reply_text)
    chat_memory.append_turn(
        current_user.id,
        conversation_id,
        user_msg=last_user_msg,
        assistant_msg={"role": "assistant", "content": reply_text},
    )

    if online_learning_dispatcher is not None:
        try:
            evt = ChatTurnEvent(
                conversation_id=conversation_id,
                user_message=last_user_msg["content"],
                assistant_reply=reply_text,
                num_history_messages=len(history),
                model_name=model_name,
                source="teacher_api.openai_compatible_chat",
            )
            online_learning_dispatcher.send_openai_chat_turn(evt)
        except Exception:
            logger.exception(
                "[openai_chat] learning dispatch failed | id=%s", conversation_id
            )

    audit_log(
        "chat_request_openai_style",
        {
            "conversation_id": conversation_id,
            "num_history_messages": len(history),
            "uses_knowledge_file": False,
        },
    )

    now = int(time())
    return {
        "id": conversation_id,
        "object": "chat.completion",
        "created": now,
        "model": model_name,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply_text},
                "finish_reason": "stop",
            }
        ],
    }
