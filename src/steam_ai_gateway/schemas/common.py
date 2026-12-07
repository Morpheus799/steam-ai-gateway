from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictRequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ImageInput(StrictRequestModel):
    mime_type: Literal["image/jpeg", "image/png", "image/webp", "image/gif"]
    data_base64: str = Field(min_length=1)
    detail: Literal["auto", "low", "high"] = "auto"


class AudioInput(StrictRequestModel):
    format: Literal["wav", "mp3", "ogg", "flac", "m4a", "webm"]
    data_base64: str = Field(min_length=1)


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
