
from pydantic import (
    BaseModel,
    Field,
    field_validator
)

from urllib.parse import urlparse


class DocumentOutput(BaseModel):
    source: str | None = None
    title: str | None = None
    content: str = Field(min_length=1)

    @field_validator("source")
    @classmethod
    def validate_source(cls, value):
        if value is None:
            return value

        parsed = urlparse(value)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Invalid source URL")

        return value
