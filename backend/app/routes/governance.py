"""§4/§5: users, dashboard, Exception Queue, Agent CEO escalations, Activity Log, Knowledge Base."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..auth import ROLE_PERMISSIONS, Actor, current_actor, require
from ..database import (ActivityLog, BankTransaction, Escalation, ExceptionItem, Expense, KnowledgeEntry, OutboxJob,
                        PaymentAllocation, Promo, TariffVersion, User, get_db)
from ..governance import log
from ..services import expenses as exp_svc
from ..services import knowledge as kb
from ..services import tariffs as tariff_svc

router = APIRouter(prefix="/api", tags=["governance"])


@router.get("/users")
def users(db: Session = Depends(get_db)):
    """Demo user switcher (no secrets). Replace with SSO login before go-live."""
    return [{"username": u.username, "name": u.name, "role": u.role} for u in db.query(User).filter_by(active=True)]


@router.get("/me")
def me(actor: Actor = Depends(current_actor)):
    return {"username": actor.username, "name": actor.name, "role": actor.role,
            "permissions": sorted(ROLE_PERMISSIONS.get(actor.role, set()))}


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db), actor: Actor = Depends(current_actor)):
    exc = dict(db.query(ExceptionItem.kind, func.count()).filter_by(status="OPEN").group_by(ExceptionItem.kind).all())
    up = exp_svc.upcoming(db, 7)
    return {
        "exceptions_open": sum(exc.values()), "exceptions_by_kind": exc,
        "unmatched_credits": db.query(BankTransaction).filter(BankTransaction.direction == "CR",
                                                              BankTransaction.status.in_(["UNMATCHED", "EXCEPTION"])).count(),
        "proposals_waiting": db.query(PaymentAllocation.group_key).filter_by(status="PROPOSED").distinct().count(),
        "expenses_waiting_check": db.query(Expense).filter(Expense.status.in_(["DIAJUKAN", "DIPERIKSA"])).count(),
        "escalations_pending": db.query(Escalation).filter_by(status="PENDING").count(),
        "payables_overdue": len(up["overdue"]), "payables_due_7d": len(up["upcoming"]),
        "integration_failed": db.query(OutboxJob).filter_by(status="FAILED").count(),
        "knowledge_drafts": db.query(KnowledgeEntry).filter_by(status="DRAFT").count(),
    }


# ------------------------------------------------------------------ exception queue
@router.get("/exceptions")
def exceptions(status: str = "OPEN", kind: str | None = None, db: Session = Depends(get_db),
               _: Actor = Depends(require("exception.manage"))):
    q = db.query(ExceptionItem)
    if status != "ALL":
        q = q.filter(ExceptionItem.status == status)
    if kind:
        q = q.filter(ExceptionItem.kind == kind)
    return [{"id": e.id, "kind": e.kind, "severity": e.severity, "ref_type": e.ref_type, "ref_id": e.ref_id,
             "message": e.message, "details": e.details, "status": e.status, "resolution": e.resolution,
             "resolved_by": e.resolved_by, "created_at": e.created_at}
            for e in q.order_by(ExceptionItem.id.desc()).limit(300)]


class ResolveIn(BaseModel):
    resolution: str
    propose_kb: bool = False
    dismiss: bool = False


@router.post("/exceptions/{exc_id}/resolve")
def resolve(exc_id: int, body: ResolveIn, db: Session = Depends(get_db), actor: Actor = Depends(require("exception.manage"))):
    e = db.get(ExceptionItem, exc_id)
    if not e or e.status != "OPEN":
        raise HTTPException(404, "Exception tidak ditemukan / sudah ditutup")
    entry = kb.resolve_exception(db, actor, e, body.resolution, body.propose_kb, body.dismiss)
    return {"status": e.status, "knowledge_entry": entry.id if entry else None}


# ------------------------------------------------------------------ Agent CEO escalations
@router.get("/escalations")
def escalations(status: str = "PENDING", db: Session = Depends(get_db), _: Actor = Depends(require("escalation.view"))):
    q = db.query(Escalation)
    if status != "ALL":
        q = q.filter(Escalation.status == status)
    return [{"id": e.id, "kind": e.kind, "ref_type": e.ref_type, "ref_id": e.ref_id, "title": e.title,
             "reason": e.reason, "review": e.review, "status": e.status, "created_by": e.created_by,
             "decided_by": e.decided_by, "decided_at": e.decided_at, "decision_note": e.decision_note,
             "created_at": e.created_at} for e in q.order_by(Escalation.id.desc()).limit(200)]


class DecideIn(BaseModel):
    approve: bool
    note: str | None = None


@router.post("/escalations/{esc_id}/decide")
def decide(esc_id: int, body: DecideIn, db: Session = Depends(get_db), actor: Actor = Depends(require("escalation.decide"))):
    """FINAL decision by the owner / authorized human. Applies the effect on the referenced record."""
    esc = db.get(Escalation, esc_id)
    if not esc or esc.status != "PENDING":
        raise HTTPException(404, "Eskalasi tidak ditemukan / sudah diputuskan")
    esc.status = "APPROVED" if body.approve else "REJECTED"
    esc.decided_by, esc.decided_at, esc.decision_note = actor.username, datetime.utcnow(), body.note
    if esc.ref_type == "expense":
        e = db.query(Expense).filter_by(ref_id=esc.ref_id).first()
        if e:
            exp_svc.decide_escalated(db, actor, e, body.approve)
    elif esc.ref_type == "tariff":
        tv = db.get(TariffVersion, int(esc.ref_id))
        if tv:
            tariff_svc.decide_tariff(db, actor, tv, body.approve)
    elif esc.ref_type == "promo":
        p = db.query(Promo).filter_by(code=esc.ref_id).first()
        if p:
            tariff_svc.decide_promo(db, actor, p, body.approve)
            if body.approve:  # Finance, Marketing, Sales, Counter get notified (n8n pulls notify jobs)
                for team in ("finance", "marketing", "sales", "counter"):
                    db.add(OutboxJob(kind="notify.promo", idempotency_key=f"promo:{p.code}:{team}",
                                     payload={"team": team, "text": f"Promo {p.code} ({p.name}) DISETUJUI, berlaku "
                                              f"{p.valid_from} s/d {p.valid_to}, program {p.program}."}))
    log(db, actor, "escalation.decide", "escalation", esc.id, {"kind": esc.kind, "status": esc.status, "note": body.note})
    db.commit()
    from ..services import calendar_sync
    calendar_sync.process_outbox(db)
    return {"id": esc.id, "status": esc.status}


# ------------------------------------------------------------------ activity log
@router.get("/activity")
def activity(username: str | None = None, action: str | None = None, ref_id: str | None = None, limit: int = 200,
             db: Session = Depends(get_db), actor: Actor = Depends(require("activity.view_own"))):
    q = db.query(ActivityLog)
    if not actor.can("activity.view_all"):
        q = q.filter(ActivityLog.username == actor.username)
    elif username:
        q = q.filter(ActivityLog.username == username)
    if action:
        q = q.filter(ActivityLog.action.like(f"{action}%"))
    if ref_id:
        q = q.filter(ActivityLog.ref_id == ref_id)
    return [{"id": a.id, "at": a.at, "username": a.username, "role": a.role, "channel": a.channel, "action": a.action,
             "ref_type": a.ref_type, "ref_id": a.ref_id, "detail": a.detail, "outcome": a.outcome,
             "thread_id": a.thread_id} for a in q.order_by(ActivityLog.id.desc()).limit(min(limit, 1000))]


@router.get("/insights/repetitive")
def repetitive(db: Session = Depends(get_db), _: Actor = Depends(require("activity.view_all"))):
    return kb.repetitive_work(db)


# ------------------------------------------------------------------ knowledge base
@router.get("/knowledge")
def knowledge(q: str | None = None, status: str | None = None, db: Session = Depends(get_db),
              _: Actor = Depends(require("knowledge.view"))):
    if q:
        return kb.search(db, q, limit=20, include_drafts=True)
    qry = db.query(KnowledgeEntry)
    if status:
        qry = qry.filter(KnowledgeEntry.status == status)
    return [{"id": e.id, "title": e.title, "problem": e.problem, "resolution": e.resolution, "tags": e.tags,
             "status": e.status, "created_by": e.created_by, "validated_by": e.validated_by, "created_at": e.created_at}
            for e in qry.order_by(KnowledgeEntry.id.desc())]


class KnowledgeIn(BaseModel):
    title: str
    problem: str
    resolution: str
    tags: list[str] = []


@router.post("/knowledge")
def propose_knowledge(body: KnowledgeIn, db: Session = Depends(get_db), actor: Actor = Depends(require("knowledge.propose"))):
    e = KnowledgeEntry(**body.model_dump(), created_by=actor.username)
    db.add(e)
    db.flush()
    log(db, actor, "knowledge.propose", "knowledge", e.id)
    db.commit()
    return {"id": e.id, "status": e.status}


class ValidateIn(BaseModel):
    ok: bool
    title: str | None = None
    resolution: str | None = None


@router.post("/knowledge/{entry_id}/validate")
def validate_knowledge(entry_id: int, body: ValidateIn, db: Session = Depends(get_db),
                       actor: Actor = Depends(require("knowledge.validate"))):
    e = db.get(KnowledgeEntry, entry_id)
    if not e:
        raise HTTPException(404, "Tidak ditemukan")
    kb.validate(db, actor, e, body.ok, body.model_dump(exclude={"ok"}))
    return {"id": e.id, "status": e.status}
