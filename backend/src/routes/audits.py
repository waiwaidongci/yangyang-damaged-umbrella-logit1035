from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Draw, Role
from src.errors import Problem
from src.schemas.audits import (
    AuditDetail,
    AuditInput,
    AuditItem,
    ReceiptInput,
    ReceiptResult,
    SignoffItem,
    UnitItem,
)
from src.security import current_user, require
from src.services import audits


router = APIRouter(prefix="/sampling-audits", tags=["Sampling audits"])


@router.post("", response_model=AuditDetail, status_code=201)
def open_audit(data: AuditInput, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"sampling-open:{user['id']}", 10):
        raise Problem(429, "audit_limited", "Sampling audit quota reached.")
    return audits.open_audit(data, user["id"])


@router.get("", response_model=list[AuditItem])
def list_audits(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return audits.list_audits(limit, offset)


@router.get("/{audit_id}", response_model=AuditDetail)
def detail(audit_id: UUID, _user=Depends(current_user)):
    return audits.detail(audit_id)


@router.get("/{audit_id}/units", response_model=list[UnitItem])
def units(
    audit_id: UUID,
    draw: Draw | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return audits.list_units(audit_id, draw, limit, offset)


@router.post("/{audit_id}/receipts", response_model=ReceiptResult)
def receipt(
    audit_id: UUID,
    data: ReceiptInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    if not write_allowed(f"sampling-receipt:{user['id']}", 120):
        raise Problem(429, "receipt_limited", "Receipt quota reached.")
    return audits.record_receipt(audit_id, data, user["id"], key)


@router.post("/{audit_id}/close", response_model=AuditDetail)
def close(audit_id: UUID, user=Depends(require(Role.ANALYST))):
    if not write_allowed(f"sampling-close:{user['id']}", 20):
        raise Problem(429, "audit_limited", "Sampling audit quota reached.")
    return audits.close(audit_id, user["id"])


@router.post("/{audit_id}/signoffs", response_model=SignoffItem, status_code=201)
def signoff(audit_id: UUID, user=Depends(require(Role.REVIEWER))):
    if not write_allowed(f"sampling-signoff:{user['id']}", 20):
        raise Problem(429, "audit_limited", "Sampling audit quota reached.")
    return audits.signoff(audit_id, user["id"])


@router.get("/{audit_id}/signoffs", response_model=list[SignoffItem])
def signoffs(audit_id: UUID, _user=Depends(current_user)):
    return audits.list_signoffs(audit_id)
