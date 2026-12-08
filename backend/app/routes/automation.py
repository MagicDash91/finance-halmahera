"""Endpoints for n8n (X-Api-Key). n8n owns schedules + WhatsApp delivery; this service owns the logic/state.

  * POST /api/automation/daily          - cron 07:00: process calendar outbox, run matching, flag overdue
  * GET  /api/automation/due-reminders  - payments due at H-7/H-3/H-1 and overdue, grouped per PIC
  * POST /api/automation/wa-inbound     - WhatsApp message from staff -> agent reply text
  * GET  /api/automation/notifications  - pending notify jobs (promo approved, escalations) for n8n to send
  * POST /api/automation/notifications/{id}/done
"""
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import Actor, automation_key
from ..config import get_settings
from ..database import Escalation, Expense, OutboxJob, get_db
from ..governance import flag, log
from ..services import calendar_sync, matching
from ..util import rupiah, today
from .assistant import wa_reply

router = APIRouter(prefix="/api/automation", tags=["automation (n8n)"])


@router.post("/daily")
def daily(db: Session = Depends(get_db), actor: Actor = Depends(automation_key)):
    cal = calendar_sync.process_outbox(db)
    match = matching.run_matching(db, actor)
    overdue = 0
    for e in db.query(Expense).filter(Expense.status.in_(["DISETUJUI", "DIJADWALKAN"]), Expense.due_date.isnot(None),
                                      Expense.due_date < today().isoformat()):
        flag(db, "OVERDUE_PAYABLE", "expense", e.ref_id, f"{e.ref_id} {e.title} {rupiah(e.amount)} lewat jatuh tempo "
             f"{e.due_date} dan belum dibayar.", severity="high")
        overdue += 1
    log(db, actor, "automation.daily", detail={"calendar": cal, "matching": match, "overdue": overdue})
    db.commit()
    return {"calendar": cal, "matching": match, "overdue_flagged": overdue}


@router.get("/due-reminders")
def due_reminders(db: Session = Depends(get_db), _: Actor = Depends(automation_key)):
    t = today()
    days = set(get_settings().reminder_list)
    out: dict[str, list] = {}
    for e in db.query(Expense).filter(Expense.status.in_(["DISETUJUI", "DIJADWALKAN"]), Expense.due_date.isnot(None)):
        d = (date.fromisoformat(e.scheduled_date or e.due_date) - t).days
        if d in days or d < 0:
            label = f"H-{d}" if d >= 0 else f"TERLAMBAT {-d} hari"
            out.setdefault(e.pic or "finance", []).append(
                f"{label}: {e.ref_id} {e.title} {rupiah(e.amount)} (jatuh tempo {e.due_date}, status {e.status})")
    return [{"pic": pic, "text": "Pengingat pembayaran Finance HMS:\n" + "\n".join(lines)} for pic, lines in out.items()]


class WaInbound(BaseModel):
    phone: str
    text: str


@router.post("/wa-inbound")
def wa_inbound(body: WaInbound, db: Session = Depends(get_db), _: Actor = Depends(automation_key)):
    return wa_reply(db, body.phone, body.text)


@router.get("/notifications")
def notifications(db: Session = Depends(get_db), _: Actor = Depends(automation_key)):
    jobs = db.query(OutboxJob).filter(OutboxJob.kind.like("notify.%"), OutboxJob.status == "PENDING").all()
    pending_esc = db.query(Escalation).filter_by(status="PENDING").all()
    return {"notify": [{"id": j.id, "kind": j.kind, **j.payload} for j in jobs],
            "escalations_pending": [{"id": e.id, "title": e.title, "reason": e.reason} for e in pending_esc]}


@router.post("/notifications/{job_id}/done")
def notification_done(job_id: int, db: Session = Depends(get_db), _: Actor = Depends(automation_key)):
    j = db.get(OutboxJob, job_id)
    if not j:
        raise HTTPException(404)
    j.status, j.updated_at = "DONE", datetime.utcnow()
    db.commit()
    return {"ok": True}
