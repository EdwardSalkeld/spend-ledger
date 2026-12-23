import re
from datetime import date as DateValue
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)
    merchant: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=500)
    amount: Decimal | None = Field(default=None, ge=0, max_digits=18, decimal_places=4)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    date: DateValue | None = None
    category: str | None = Field(default=None, max_length=100)
    card: str | None = Field(default=None, max_length=100)
    source_url: str | None = Field(default=None, max_length=2000)
    needs_review: bool = True

    @field_validator("amount", mode="before")
    @classmethod
    def exact_amount(cls, value):
        if isinstance(value, float):
            raise ValueError("send monetary amounts as decimal strings")  # noqa: TRY004
        return value

    @field_validator("card")
    @classmethod
    def safe_card(cls, value):
        if value and (re.search(r"\d{5,}", value) or len(re.sub(r"\D", "", value)) > 4):
            raise ValueError("card must contain at most the last four digits")
        return value

    @field_validator("source_url")
    @classmethod
    def safe_url(cls, value):
        if value and not value.startswith("https://"):
            raise ValueError("source_url must be an HTTPS URL")
        return value


class Change(BaseModel):
    """Safety details for a change. Automated callers must supply all of them."""

    model_config = ConfigDict(extra="forbid")
    operation_id: str | None = Field(default=None, min_length=1, max_length=200)
    reason: str | None = Field(default=None, min_length=1, max_length=1000)
    expected_version: int | None = Field(default=None, gt=0)


class Patch(Change):
    merchant: str | None = None
    description: str | None = None
    amount: Decimal | None = None
    currency: str | None = None
    date: DateValue | None = None
    category: str | None = None
    card: str | None = None
    source_url: str | None = None
    needs_review: bool | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def exact_amount(cls, value):
        if isinstance(value, float):
            raise ValueError("send monetary amounts as decimal strings")  # noqa: TRY004
        return value


class Ingest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(min_length=1, max_length=300)
    entry_id: int | None = Field(default=None, gt=0)
    fields: Fields

    @model_validator(mode="before")
    @classmethod
    def accept_queued_legacy_fields(cls, value):
        if isinstance(value, dict) and isinstance(value.get("fields"), dict):
            value = {
                **value,
                "fields": {
                    k: v
                    for k, v in value["fields"].items()
                    if k not in {"status", "kind"}
                },
            }
        return value

    @model_validator(mode="after")
    def validate_url(self):
        return self


class LegacyFields(Fields):
    """For idempotency and queued deliveries from older Chatting releases."""

    status: Literal[
        "unknown", "expected", "ordered", "paid", "cancelled", "refunded", "failed"
    ] = "unknown"
    kind: Literal["payment", "refund", "commitment"] = "payment"


class Merge(Change):
    source_id: int = Field(gt=0)
    expected_source_version: int | None = Field(default=None, gt=0)
