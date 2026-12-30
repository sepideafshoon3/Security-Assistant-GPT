"""Chat attachments: validating uploads, extracting text, and turning stored
messages (with their attachments) into the message list sent to the LLM.

Everything model-specific is driven by environment variables so switching
models/providers doesn't need code changes:

  ATTACHMENT_MAX_MB            max upload size per file (default 10)
  ATTACHMENT_MAX_FILES         max attachments per message (default 10)
  ATTACHMENT_MAX_TEXT_CHARS    text kept per file for the model (default 60000)
  LLM_SUPPORTS_VISION          1 / 0 / auto (default auto). auto = send images
                               and, if the model rejects them, retry without
                               (see src/api/routers/chat.py).
  LLM_MAX_HISTORY_IMAGES       images re-sent from earlier turns (default 4)
  LLM_MAX_CONTEXT_CHARS        rough history budget in characters, oldest
                               turns dropped first (default 120000, ~30k tokens)
  IMAGE_MAX_DIMENSION          images are downscaled to fit this (default 1600)
"""

from __future__ import annotations

import base64
import io
import logging
import os
from dataclasses import dataclass
from typing import Any

from src.db.models import Attachment, Message

logger = logging.getLogger(__name__)

IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}

_TEXT_EXTENSIONS = {
    # plain text / data
    "txt", "md", "markdown", "rst", "csv", "tsv", "json", "jsonl", "yaml", "yml",
    "toml", "ini", "cfg", "conf", "env", "xml", "html", "htm", "css", "log",
    "sql", "graphql", "proto", "properties", "gitignore", "dockerfile", "tf",
    "hcl", "nginx", "service", "lock",
    # code
    "py", "pyi", "js", "jsx", "mjs", "cjs", "ts", "tsx", "java", "kt", "kts",
    "scala", "go", "rs", "c", "h", "cc", "cpp", "hpp", "cs", "rb", "php", "pl",
    "pm", "lua", "r", "swift", "m", "mm", "dart", "sh", "bash", "zsh", "fish",
    "ps1", "psm1", "bat", "cmd", "vue", "svelte", "sol", "vb", "asm", "s",
    "groovy", "gradle", "makefile", "cmake", "ex", "exs", "erl", "hs", "clj",
    "elm", "nim", "zig", "v", "jl", "ipynb",
}  # fmt: skip

PDF_TYPES = {"application/pdf"}
DOCX_TYPES = {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


class AttachmentError(ValueError):
    """User-facing problem with an uploaded file (bad type, too big, ...)."""


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def max_upload_bytes() -> int:
    return _env_int("ATTACHMENT_MAX_MB", 10) * 1024 * 1024


def max_files_per_message() -> int:
    return _env_int("ATTACHMENT_MAX_FILES", 10)


def vision_mode() -> str:
    raw = os.getenv("LLM_SUPPORTS_VISION", "auto").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return "on"
    if raw in {"0", "false", "no", "off"}:
        return "off"
    return "auto"


def _extension(filename: str) -> str:
    name = filename.lower().rsplit("/", 1)[-1]
    if "." not in name:
        return name  # e.g. "Dockerfile", "Makefile"
    return name.rsplit(".", 1)[-1]


@dataclass
class ProcessedUpload:
    kind: str  # "image" | "file"
    content_type: str
    data: bytes
    text_content: str | None


def _decode_text(raw: bytes) -> str | None:
    if b"\x00" in raw[:8192]:
        return None
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    try:
        text = raw.decode("cp1252")
    except UnicodeDecodeError:
        return None
    return text


def _extract_pdf(raw: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(raw))
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"[page {i}]\n{text}")
    except Exception as e:  # noqa: BLE001 - pypdf raises many types
        raise AttachmentError("This PDF couldn't be read.") from e
    if not pages:
        raise AttachmentError(
            "No text found in this PDF (it may be a scan). "
            "Try uploading the pages as images instead."
        )
    return "\n\n".join(pages)


def _extract_docx(raw: bytes) -> str:
    import docx

    try:
        document = docx.Document(io.BytesIO(raw))
    except Exception as e:  # noqa: BLE001
        raise AttachmentError("This Word document couldn't be read.") from e
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    text = "\n".join(parts).strip()
    if not text:
        raise AttachmentError("This Word document has no text.")
    return text


def _prepare_image(raw: bytes, content_type: str) -> tuple[bytes, str]:
    """Downscale big images and re-encode, so they stay within every
    provider's payload limits. Animated GIFs keep only their first frame."""
    try:
        from PIL import Image, ImageOps
    except ImportError:  # pragma: no cover - Pillow is a declared dependency
        return raw, content_type

    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
    except Exception as e:  # noqa: BLE001
        raise AttachmentError("This image couldn't be read.") from e

    max_dim = _env_int("IMAGE_MAX_DIMENSION", 1600)
    img = ImageOps.exif_transpose(img)
    needs_resize = max(img.size) > max_dim
    if not needs_resize and len(raw) <= 1_500_000 and content_type != "image/gif":
        return raw, content_type

    if needs_resize:
        img.thumbnail((max_dim, max_dim))
    out = io.BytesIO()
    if img.mode in ("RGBA", "LA", "P") and content_type == "image/png":
        img.save(out, format="PNG", optimize=True)
        return out.getvalue(), "image/png"
    img.convert("RGB").save(out, format="JPEG", quality=85, optimize=True)
    return out.getvalue(), "image/jpeg"


def process_upload(
    filename: str, content_type: str | None, raw: bytes
) -> ProcessedUpload:
    if not raw:
        raise AttachmentError("The file is empty.")
    if len(raw) > max_upload_bytes():
        raise AttachmentError(
            f"File is too large (max {max_upload_bytes() // (1024 * 1024)} MB)."
        )

    ctype = (content_type or "application/octet-stream").split(";")[0].strip().lower()
    ext = _extension(filename)

    if ctype in IMAGE_TYPES or ext in {"png", "jpg", "jpeg", "gif", "webp"}:
        if ctype not in IMAGE_TYPES:
            ctype = "image/jpeg" if ext in {"jpg", "jpeg"} else f"image/{ext}"
        data, ctype = _prepare_image(raw, ctype)
        return ProcessedUpload("image", ctype, data, None)

    if ctype in PDF_TYPES or ext == "pdf":
        return ProcessedUpload("file", "application/pdf", raw, _extract_pdf(raw))

    if ctype in DOCX_TYPES or ext == "docx":
        return ProcessedUpload("file", next(iter(DOCX_TYPES)), raw, _extract_docx(raw))

    if (
        ctype.startswith("text/")
        or ext in _TEXT_EXTENSIONS
        or ctype
        in {
            "application/json",
            "application/xml",
            "application/x-yaml",
            "application/javascript",
            "application/x-sh",
        }
    ):
        text = _decode_text(raw)
        if text is None:
            raise AttachmentError("This file isn't readable text.")
        if not ctype.startswith("text/") and ctype not in {
            "application/json",
            "application/xml",
        }:
            ctype = "text/plain"
        return ProcessedUpload("file", ctype, raw, text)

    # Unknown type: accept it only if it actually is text.
    text = _decode_text(raw)
    if text is not None and text.strip():
        return ProcessedUpload("file", "text/plain", raw, text)

    raise AttachmentError(
        "Unsupported file type. You can attach images (PNG, JPG, GIF, WebP), "
        "PDF, Word (.docx), and text or code files."
    )


# ============================================================
# Building LLM messages
# ============================================================


def _file_block(att: Attachment) -> str:
    limit = _env_int("ATTACHMENT_MAX_TEXT_CHARS", 60_000)
    text = att.text_content or ""
    note = ""
    if len(text) > limit:
        text = text[:limit]
        note = f"\n[... truncated: showing the first {limit} characters ...]"
    return f'<attachment filename="{att.filename}">\n{text}{note}\n</attachment>'


def _image_part(att: Attachment) -> dict[str, Any]:
    b64 = base64.b64encode(att.data or b"").decode("ascii")
    return {
        "type": "image_url",
        "image_url": {"url": f"data:{att.content_type};base64,{b64}"},
    }


def message_to_llm(
    message: Message,
    *,
    include_images: bool,
    vision: bool = True,
) -> dict[str, Any]:
    """One stored message -> one OpenAI-style chat message.

    Content stays a plain string unless images are actually included, so
    text-only models never see the list-of-parts format.
    """
    attachments = list(message.attachments or [])
    if message.role != "user" or not attachments:
        return {"role": message.role, "content": message.content}

    files = [a for a in attachments if a.kind != "image"]
    images = [a for a in attachments if a.kind == "image"]

    text_parts = [_file_block(a) for a in files]
    if images and not include_images:
        names = ", ".join(a.filename for a in images)
        if vision:
            text_parts.append(f"[Earlier image(s) attached here: {names}]")
        else:
            text_parts.append(
                f"[The user attached image(s) here ({names}), but you can't see "
                "images. If the question depends on them, say so briefly and ask "
                "the user to describe them or paste any text they contain.]"
            )
    user_text = message.content.strip()
    if not user_text:
        user_text = "(The user sent only the attachment(s) above.)"
    text_parts.append(user_text)
    text = "\n\n".join(text_parts)

    if images and include_images:
        return {
            "role": "user",
            "content": [{"type": "text", "text": text}]
            + [_image_part(a) for a in images],
        }
    return {"role": "user", "content": text}


def _content_chars(msg: dict[str, Any]) -> int:
    content = msg.get("content")
    if isinstance(content, str):
        return len(content)
    total = 0
    for part in content or []:
        if part.get("type") == "text":
            total += len(part.get("text") or "")
        else:
            total += 1000  # an image costs roughly this much context
    return total


def build_llm_messages(
    messages: list[Message], *, include_images: bool
) -> list[dict[str, Any]]:
    """Whole conversation -> LLM messages, trimmed to the context budget.

    Images are only re-sent for the most recent LLM_MAX_HISTORY_IMAGES; older
    ones become a short note. The oldest turns are dropped first when the
    history is over LLM_MAX_CONTEXT_CHARS (the latest message is always kept).
    """
    image_budget = _env_int("LLM_MAX_HISTORY_IMAGES", 4) if include_images else 0
    out: list[dict[str, Any]] = []
    for message in reversed(messages):
        n_images = sum(1 for a in (message.attachments or []) if a.kind == "image")
        send_images = include_images and n_images > 0 and n_images <= image_budget
        if send_images:
            image_budget -= n_images
        out.append(
            message_to_llm(message, include_images=send_images, vision=include_images)
        )
    out.reverse()

    budget = _env_int("LLM_MAX_CONTEXT_CHARS", 120_000)
    total = sum(_content_chars(m) for m in out)
    while len(out) > 1 and total > budget:
        total -= _content_chars(out.pop(0))
    # Most chat templates require the history to start with a user turn.
    while len(out) > 1 and out[0]["role"] != "user":
        out.pop(0)
    return out


def has_images(messages: list[dict[str, Any]]) -> bool:
    return any(isinstance(m.get("content"), list) for m in messages)


def attachment_public(att: Attachment) -> dict[str, Any]:
    return {
        "id": att.id,
        "filename": att.filename,
        "content_type": att.content_type,
        "size_bytes": att.size_bytes,
        "kind": att.kind,
    }
