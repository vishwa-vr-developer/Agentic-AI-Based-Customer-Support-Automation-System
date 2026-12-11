from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from app.core.authorization import Actor
from app.core.logging import current_request_id
from app.models import AuditLog


def record(
    session: Session,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None = None,
    *,
    outcome: str = "OK",
    **details: Any,
) -> None:
    """Write an audit row in the caller's transaction. Pass codes and ids only, no PII."""
    details.setdefault("request_id", current_request_id())
    session.add(
        AuditLog(
            actor_type=actor.type,
            actor_id=actor.audit_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            details={k: v for k, v in details.items() if v is not None},
        )
    )
    session.flush()


def record_many(
    session: Session, actor: Actor, action: str, entity_type: str, entity_ids: list[uuid.UUID]
) -> None:
    """One audit row per entity, inserted together (a listing can cover a hundred records)."""
    if not entity_ids:
        return
    details = {k: v for k, v in {"request_id": current_request_id()}.items() if v is not None}
    session.execute(insert(AuditLog), [
        {"actor_type": actor.type, "actor_id": actor.audit_id, "action": action,
         "entity_type": entity_type, "entity_id": entity_id, "outcome": "OK", "details": details}
        for entity_id in entity_ids
    ])


def for_entity(session: Session, entity_type: str, entity_id: uuid.UUID) -> list[AuditLog]:
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
            .order_by(AuditLog.created_at)
        )
    )
