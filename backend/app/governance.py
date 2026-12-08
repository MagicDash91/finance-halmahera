"""Activity log, Exception Queue, and Agent CEO escalation helpers shared by all modules."""
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .auth import Actor
from .database import ActivityLog, Escalation, ExceptionItem


def log(db: Session, actor: Actor, action: str, ref_type: str | None = None, ref_id: Any = None,
        detail: dict | None = None, outcome: str = "ok", thread_id: str | None = None) -> None:
    db.add(ActivityLog(username=actor.username, role=actor.role, channel=actor.channel, action=action,
                       ref_type=ref_type, ref_id=None if ref_id is None else str(ref_id),
                       detail=detail or {}, outcome=outcome, thread_id=thread_id))


def flag(db: Session, kind: str, ref_type: str, ref_id: Any, message: str, severity: str = "medium",
         details: dict | None = None) -> ExceptionItem:
    """Open an exception; an identical OPEN one is reused so repeated checks don't spam the queue."""
    ref_id = str(ref_id)
    existing = db.query(ExceptionItem).filter_by(kind=kind, ref_type=ref_type, ref_id=ref_id, status="OPEN").first()
    if existing:
        existing.message, existing.details, existing.severity = message, details or {}, severity
        return existing
    item = ExceptionItem(kind=kind, ref_type=ref_type, ref_id=ref_id, message=message, severity=severity,
                         details=details or {})
    db.add(item)
    db.flush()
    return item


def auto_resolve(db: Session, kind: str, ref_type: str, ref_id: Any, note: str, by: str) -> None:
    for e in db.query(ExceptionItem).filter_by(kind=kind, ref_type=ref_type, ref_id=str(ref_id), status="OPEN"):
        e.status, e.resolution, e.resolved_by, e.resolved_at = "RESOLVED", note, by, datetime.utcnow()


def escalate(db: Session, actor: Actor, kind: str, ref_type: str, ref_id: Any, title: str, reason: str,
             review: dict | None = None) -> Escalation:
    """Send to the Agent CEO queue. Idempotent per pending (kind, ref)."""
    ref_id = str(ref_id)
    existing = db.query(Escalation).filter_by(kind=kind, ref_type=ref_type, ref_id=ref_id, status="PENDING").first()
    if existing:
        return existing
    esc = Escalation(kind=kind, ref_type=ref_type, ref_id=ref_id, title=title, reason=reason,
                     review=review or {}, created_by=actor.username)
    db.add(esc)
    db.flush()
    log(db, actor, "escalation.create", "escalation", esc.id, {"kind": kind, "ref": f"{ref_type}:{ref_id}"})
    return esc
