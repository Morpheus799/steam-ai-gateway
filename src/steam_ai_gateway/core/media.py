import base64
import binascii
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from starlette.datastructures import UploadFile

from steam_ai_gateway.core.exceptions import GatewayError
from steam_ai_gateway.plugins_core.contracts import (
    AudioFormat,
    AudioPart,
    ChatMessage,
    ImageMimeType,
    ImagePart,
    TextPart,
)

ALLOWED_IMAGE_MIME_TYPES: frozenset[str] = frozenset(
    {"image/jpeg", "image/png", "image/webp", "image/gif"}
)
ALLOWED_AUDIO_FORMATS: frozenset[str] = frozenset({"wav", "mp3", "ogg", "flac", "m4a", "webm"})

IMAGE_EXT_TO_MIME: dict[str, ImageMimeType] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

AUDIO_MIME_TO_FORMAT: dict[str, AudioFormat] = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/flac": "flac",
    "audio/x-flac": "flac",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/webm": "webm",
}

AUDIO_EXT_TO_FORMAT: dict[str, AudioFormat] = {
    ".wav": "wav",
    ".mp3": "mp3",
    ".ogg": "ogg",
    ".flac": "flac",
    ".m4a": "m4a",
    ".webm": "webm",
}

_UPLOAD_CHUNK_SIZE = 65_536


def _strip_optional_data_uri(data_base64: str, *, label: str) -> str:
    cleaned = data_base64.strip()
    lowered = cleaned.lower()
    if lowered.startswith(("http://", "https://", "file://", "ftp://")):
        raise GatewayError(
            status_code=422,
            code="INVALID_MEDIA",
            message=f"{label} must be inline base64 data, external URLs are not allowed",
        )
    if lowered.startswith("data:"):
        header, sep, payload = cleaned.partition(",")
        if not sep or ";base64" not in header.lower():
            raise GatewayError(
                status_code=422,
                code="INVALID_MEDIA",
                message=f"{label} data URI must use base64 encoding",
            )
        return payload.strip()
    return cleaned


def decode_and_validate_base64(data_base64: str, *, max_bytes: int, label: str) -> bytes:
    cleaned = _strip_optional_data_uri(data_base64, label=label)
    if not cleaned:
        raise GatewayError(
            status_code=422,
            code="INVALID_MEDIA",
            message=f"{label} base64 payload must not be empty",
        )
    max_b64_len = ((max_bytes + 2) // 3) * 4 + 4
    if len(cleaned) > max_b64_len:
        raise GatewayError(
            status_code=422,
            code="MEDIA_TOO_LARGE",
            message=f"{label} exceeds max allowed size of {max_bytes} bytes",
        )
    try:
        raw = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise GatewayError(
            status_code=422,
            code="INVALID_MEDIA",
            message=f"{label} contains invalid base64 data",
        ) from exc

    if not raw:
        raise GatewayError(
            status_code=422,
            code="INVALID_MEDIA",
            message=f"{label} payload must not be empty",
        )
    if len(raw) > max_bytes:
        raise GatewayError(
            status_code=422,
            code="MEDIA_TOO_LARGE",
            message=f"{label} exceeds max allowed size of {max_bytes} bytes",
        )
    return raw


def validate_image_magic_bytes(raw: bytes, mime_type: str) -> None:
    if mime_type == "image/png" and raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return
    if mime_type == "image/jpeg" and raw.startswith(b"\xff\xd8\xff"):
        return
    if mime_type == "image/gif" and raw.startswith((b"GIF87a", b"GIF89a")):
        return
    if mime_type == "image/webp" and len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return
    raise GatewayError(
        status_code=422,
        code="INVALID_MEDIA",
        message=f"Image binary header does not match declared mime_type '{mime_type}'",
    )


def validate_audio_magic_bytes(raw: bytes, audio_format: str) -> None:
    if audio_format == "wav" and len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
        return
    if audio_format == "ogg" and raw.startswith(b"OggS"):
        return
    if audio_format == "flac" and raw.startswith(b"fLaC"):
        return
    if audio_format == "mp3" and (
        raw.startswith(b"ID3") or (len(raw) >= 2 and raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0)
    ):
        return
    if audio_format == "m4a" and len(raw) >= 12 and raw[4:8] == b"ftyp":
        return
    if audio_format == "webm" and raw.startswith(b"\x1a\x45\xdf\xa3"):
        return
    raise GatewayError(
        status_code=422,
        code="INVALID_MEDIA",
        message=f"Audio binary header does not match declared format '{audio_format}'",
    )


def infer_image_mime_type(upload: UploadFile) -> ImageMimeType:
    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    if content_type in ALLOWED_IMAGE_MIME_TYPES:
        return cast(ImageMimeType, content_type)
    ext = Path(upload.filename or "").suffix.lower()
    inferred = IMAGE_EXT_TO_MIME.get(ext)
    if inferred is not None:
        return inferred
    raise GatewayError(
        status_code=422,
        code="INVALID_MEDIA",
        message=f"Unsupported image content type: '{content_type or ext or 'unknown'}'",
    )


def infer_audio_format(upload: UploadFile) -> AudioFormat:
    content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
    inferred = AUDIO_MIME_TO_FORMAT.get(content_type)
    if inferred is not None:
        return inferred
    ext = Path(upload.filename or "").suffix.lower()
    inferred_ext = AUDIO_EXT_TO_FORMAT.get(ext)
    if inferred_ext is not None:
        return inferred_ext
    raise GatewayError(
        status_code=422,
        code="INVALID_MEDIA",
        message=f"Unsupported audio content type: '{content_type or ext or 'unknown'}'",
    )


async def read_upload_limited(upload: UploadFile, *, max_bytes: int, label: str) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise GatewayError(
                status_code=422,
                code="MEDIA_TOO_LARGE",
                message=f"{label} exceeds max allowed size of {max_bytes} bytes",
            )
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise GatewayError(
            status_code=422,
            code="INVALID_MEDIA",
            message=f"{label} uploaded file must not be empty",
        )
    return raw


def validate_multimodal_messages(
    messages: Sequence[ChatMessage],
    *,
    slot: str,
    supports_image: bool,
    supports_audio: bool,
    max_images: int,
    max_image_bytes: int,
    max_audios: int,
    max_audio_bytes: int,
) -> tuple[int, int]:
    image_count = 0
    audio_count = 0

    for msg in messages:
        if isinstance(msg.content, str):
            continue
        for part in msg.content:
            if isinstance(part, TextPart):
                continue
            if msg.role != "user":
                raise GatewayError(
                    status_code=422,
                    code="INVALID_MEDIA",
                    message="Image and audio content parts are only allowed in user messages",
                )
            if isinstance(part, ImagePart):
                if not supports_image:
                    raise GatewayError(
                        status_code=400,
                        code="IMAGE_INPUT_NOT_SUPPORTED",
                        message=f"LLM slot '{slot}' does not support image input",
                    )
                if part.mime_type not in ALLOWED_IMAGE_MIME_TYPES:
                    raise GatewayError(
                        status_code=422,
                        code="INVALID_MEDIA",
                        message=f"Unsupported image mime_type: '{part.mime_type}'",
                    )
                image_count += 1
                if image_count > max_images:
                    raise GatewayError(
                        status_code=422,
                        code="TOO_MANY_IMAGES",
                        message=f"Image count exceeds max allowed limit {max_images}",
                    )
                raw = decode_and_validate_base64(
                    part.data_base64,
                    max_bytes=max_image_bytes,
                    label="Image",
                )
                validate_image_magic_bytes(raw, part.mime_type)
                continue

            if isinstance(part, AudioPart):
                if not supports_audio:
                    raise GatewayError(
                        status_code=400,
                        code="AUDIO_INPUT_NOT_SUPPORTED",
                        message=f"LLM slot '{slot}' does not support audio input",
                    )
                if part.format not in ALLOWED_AUDIO_FORMATS:
                    raise GatewayError(
                        status_code=422,
                        code="INVALID_MEDIA",
                        message=f"Unsupported audio format: '{part.format}'",
                    )
                audio_count += 1
                if audio_count > max_audios:
                    raise GatewayError(
                        status_code=422,
                        code="TOO_MANY_AUDIOS",
                        message=f"Audio count exceeds max allowed limit {max_audios}",
                    )
                raw = decode_and_validate_base64(
                    part.data_base64,
                    max_bytes=max_audio_bytes,
                    label="Audio",
                )
                validate_audio_magic_bytes(raw, part.format)
                continue

            raise GatewayError(
                status_code=422,
                code="INVALID_MEDIA",
                message=f"Unsupported message content part type: {type(part).__name__}",
            )

    return image_count, audio_count
