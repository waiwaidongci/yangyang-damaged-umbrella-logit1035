from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.enums import AuditState, Draw, ReceiptOutcome, UnitStatus


class AuditInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    dataset_id: UUID
    sample_size: int = Field(ge=1, le=5000)


class AuditItem(BaseModel):
    id: UUID
    name: str
    dataset_id: UUID
    population_size: int
    sample_size: int
    state: AuditState
    revision: int
    created_at: datetime
    closed_at: datetime | None


class AuditDetail(AuditItem):
    dataset_sha256: str
    seed: str
    design: dict[str, Any]
    estimate: dict[str, Any] | None


class UnitItem(BaseModel):
    umbrella_id: str
    frame_family: str
    draw: Draw
    inclusion_probability: float
    status: UnitStatus
    missed: bool | None
    replaces: str | None
    measured_at: datetime | None


class ReceiptInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    umbrella_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    outcome: ReceiptOutcome
    missed: bool | None = None

    @model_validator(mode="after")
    def outcome_fields(self):
        if self.outcome == ReceiptOutcome.MEASURED and self.missed is None:
            raise ValueError("missed is required when outcome is measured.")
        if self.outcome == ReceiptOutcome.UNRETRIEVABLE and self.missed is not None:
            raise ValueError("missed must be omitted when outcome is unretrievable.")
        return self


class ReceiptResult(BaseModel):
    unit: UnitItem
    revision: int
    estimate: dict[str, Any] | None
    supplementary: UnitItem | None


class SignoffItem(BaseModel):
    id: UUID
    audit_id: UUID
    revision: int
    payload: dict[str, Any]
    signer: str | None
    created_at: datetime
