"""Shared immutable file and bounded download contracts, version 1."""
import base64
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, StrictInt, field_validator, model_validator
from .contracts import StrictModel


class ArtifactMetadata(StrictModel):
    contract_version: Literal[1] = 1
    artifact_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    name: str = Field(min_length=1, max_length=200)
    media_type: str = Field(min_length=1, max_length=100)
    size_bytes: StrictInt = Field(ge=0)
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    created_at: float = Field(ge=0)
    expires_at: float = Field(ge=0)
    provenance: dict[str, Any] = Field(default_factory=dict)

    @field_validator('name')
    @classmethod
    def plain_filename(cls, value):
        if Path(value).name != value or any(char in value for char in '\\ /\r\n\0'):
            raise ValueError('A plain artifact filename is required')
        return value

    @model_validator(mode='after')
    def valid_retention(self):
        if self.expires_at <= self.created_at:
            raise ValueError('Artifact expiry must follow creation')
        return self


class ArtifactChunk(ArtifactMetadata):
    offset: StrictInt = Field(ge=0)
    data_base64: str = Field(max_length=349528)
    next_offset: StrictInt | None = Field(default=None, ge=0)

    @model_validator(mode='after')
    def contiguous_chunk(self):
        try:
            chunk = base64.b64decode(self.data_base64, validate=True)
        except (ValueError, UnicodeError) as error:
            raise ValueError('Invalid artifact base64') from error
        end = self.offset + len(chunk)
        if len(chunk) > 2_097_152 or end > self.size_bytes:
            raise ValueError('Artifact chunk exceeds declared bounds')
        expected = end if end < self.size_bytes else None
        if self.next_offset != expected or (not chunk and end < self.size_bytes):
            raise ValueError('Artifact next offset must advance contiguously')
        return self
