"""Upload and download of chat attachments."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from src.api.attachments import (
    AttachmentError,
    attachment_public,
    max_upload_bytes,
    process_upload,
)
from src.db.models import Attachment, User
from src.db.session import get_db
from src.security.auth import get_current_user
from src.security.rate_limit import WRITE_RATE_LIMIT, limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["attachments"])

# Uploaded but never sent (e.g. removed from the composer, tab closed).
_ORPHAN_TTL = timedelta(hours=24)


def _delete_orphans(db: Session, user_id: str) -> None:
    cutoff = datetime.now(UTC) - _ORPHAN_TTL
    db.query(Attachment).filter(
        Attachment.user_id == user_id,
        Attachment.message_id.is_(None),
        Attachment.created_at < cutoff,
    ).delete(synchronize_session=False)


@router.post("/attachments", status_code=201)
@limiter.limit(WRITE_RATE_LIMIT)
async def upload_attachment(
    request: Request,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    limit = max_upload_bytes()
    raw = await file.read(limit + 1)
    filename = (file.filename or "file").replace("\\", "/").rsplit("/", 1)[-1][:255]
    try:
        processed = await run_in_threadpool(
            process_upload, filename, file.content_type, raw
        )
    except AttachmentError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None

    _delete_orphans(db, current_user.id)
    att = Attachment(
        user_id=current_user.id,
        filename=filename or "file",
        content_type=processed.content_type,
        size_bytes=len(raw),
        kind=processed.kind,
        text_content=processed.text_content,
        data=processed.data,
    )
    db.add(att)
    db.commit()
    db.refresh(att)
    return attachment_public(att)


@router.get("/attachments/{attachment_id}/content")
async def download_attachment(
    attachment_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    att = (
        db.query(Attachment)
        .filter(Attachment.id == attachment_id, Attachment.user_id == current_user.id)
        .first()
    )
    if att is None or att.data is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    disposition = "inline" if att.kind == "image" else "attachment"
    return Response(
        content=att.data,
        media_type=att.content_type,
        headers={
            "Content-Disposition": (
                f"{disposition}; filename*=UTF-8''{quote(att.filename)}"
            ),
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/attachments/{attachment_id}", status_code=204)
@limiter.limit(WRITE_RATE_LIMIT)
async def delete_attachment(
    request: Request,
    attachment_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Remove an upload that hasn't been sent yet."""
    att = (
        db.query(Attachment)
        .filter(
            Attachment.id == attachment_id,
            Attachment.user_id == current_user.id,
            Attachment.message_id.is_(None),
        )
        .first()
    )
    if att is None:
        raise HTTPException(status_code=404, detail="Attachment not found")
    db.delete(att)
    db.commit()
