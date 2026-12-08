"""B/C/D/E. Payables, sponsorship, expense checks, payment schedule, Google Calendar reminders."""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth import Actor, require
from ..database import CalendarEvent, Expense, OutboxJob, PriceHistory, get_db
from ..services import calendar_sync
from ..services import expenses as svc
from ..util import norm

router = APIRouter(prefix="/api", tags=["expenses"])

MARKETING_CATEGORIES = {"sponsorship", "event"}


def exp_out(e: Expense) -> dict:
    return {"id": e.id, "ref_id": e.ref_id, "category": e.category, "title": e.title,
            "vendor": e.vendor.name if e.vendor else None, "invoice_no": e.invoice_no, "item_name": e.item_name,
            "spec": e.spec, "qty": e.qty, "unit_price": e.unit_price, "amount": e.amount, "outlet": e.outlet,
            "invoice_date": e.invoice_date, "due_date": e.due_date, "scheduled_date": e.scheduled_date, "pic": e.pic,
            "documents": e.documents, "purpose": e.purpose, "status": e.status, "submitted_by": e.submitted_by,
            "approved_by": e.approved_by, "approved_at": e.approved_at, "paid_at": e.paid_at, "paid_by": e.paid_by,
            "payment_proof": e.payment_proof, "bank_txn_id": e.bank_txn_id, "check_result": e.check_result,
            "next": list(svc.TRANSITIONS.get(e.status, {}).keys()), "created_at": e.created_at}


def _get(db: Session, ref: str) -> Expense:
    e = db.query(Expense).filter_by(ref_id=ref.upper()).first()
    if not e:
        raise HTTPException(404, f"{ref} tidak ditemukan")
    return e


@router.get("/expenses")
def list_expenses(status: str | None = None, category: str | None = None, db: Session = Depends(get_db),
                  actor: Actor = Depends(require("expense.view"))):
    q = db.query(Expense)
    if status:
        q = q.filter(Expense.status.in_(status.split(",")))
    if category:
        q = q.filter(Expense.category.in_(category.split(",")))
    if actor.role == "marketing":
        q = q.filter(Expense.category.in_(MARKETING_CATEGORIES))
    return [exp_out(e) for e in q.order_by(Expense.id.desc()).limit(300)]


class ExpenseIn(BaseModel):
    category: str
    title: str
    amount: int | None = None
    vendor_name: str | None = None
    vendor_bank_account: str | None = None
    invoice_no: str | None = None
    item_name: str | None = None
    spec: str | None = None
    qty: int | None = 1
    unit_price: int | None = None
    outlet: str | None = None
    invoice_date: str | None = None
    due_date: str | None = None
    pic: str | None = None
    documents: list[str] = Field(default_factory=list)
    purpose: str | None = None


@router.post("/expenses")
def create(body: ExpenseIn, db: Session = Depends(get_db), actor: Actor = Depends(require("expense.create"))):
    if actor.role == "marketing" and body.category not in MARKETING_CATEGORIES:
        raise HTTPException(403, "Marketing hanya dapat mengajukan sponsorship/event.")
    if not body.amount and not body.unit_price:
        raise HTTPException(400, "Isi nominal atau harga satuan.")
    return exp_out(svc.create_expense(db, actor, body.model_dump()))


@router.get("/expenses/{ref}")
def detail(ref: str, db: Session = Depends(get_db), _: Actor = Depends(require("expense.view"))):
    e = _get(db, ref)
    ev = db.query(CalendarEvent).filter_by(expense_id=e.id).first()
    out = exp_out(e)
    out["calendar"] = ev and {"status": ev.status, "date": ev.due_date, "external_id": ev.external_id,
                              "reminders": ev.reminders, "last_synced": ev.last_synced}
    return out


@router.post("/expenses/{ref}/check")
def check(ref: str, db: Session = Depends(get_db), actor: Actor = Depends(require("expense.check"))):
    e = _get(db, ref)
    res = svc.run_check(db, actor, e)
    db.commit()
    return res


class TransitionIn(BaseModel):
    to: str
    note: str | None = None
    scheduled_date: str | None = None
    paid_at: str | None = None
    payment_proof: str | None = None
    bank_txn_id: int | None = None


@router.post("/expenses/{ref}/transition")
def transition(ref: str, body: TransitionIn, db: Session = Depends(get_db),
               actor: Actor = Depends(require("expense.view"))):
    e = _get(db, ref)
    try:
        svc.transition(db, actor, e, body.to, body.note, **body.model_dump(exclude={"to", "note"}))
    except PermissionError as err:
        raise HTTPException(403, str(err)) from err
    except ValueError as err:
        raise HTTPException(409, str(err)) from err
    calendar_sync.process_outbox(db)
    return exp_out(e)


class DatesIn(BaseModel):
    due_date: str | None = None
    scheduled_date: str | None = None


@router.patch("/expenses/{ref}/dates")
def reschedule(ref: str, body: DatesIn, db: Session = Depends(get_db), actor: Actor = Depends(require("expense.schedule"))):
    try:
        e = svc.update_dates(db, actor, _get(db, ref), body.due_date, body.scheduled_date)
    except ValueError as err:
        raise HTTPException(409, str(err)) from err
    calendar_sync.process_outbox(db)
    return exp_out(e)


@router.get("/expenses/{ref}/verify-candidates")
def verify_candidates(ref: str, db: Session = Depends(get_db), _: Actor = Depends(require("expense.verify"))):
    return [{"id": t.id, "date": t.txn_date, "amount": t.amount, "description": t.description}
            for t in svc.verification_candidates(db, _get(db, ref))]


@router.get("/payables/upcoming")
def upcoming(days: int = 14, db: Session = Depends(get_db), _: Actor = Depends(require("expense.view"))):
    r = svc.upcoming(db, days)
    return {"overdue": [exp_out(e) for e in r["overdue"]], "upcoming": [exp_out(e) for e in r["upcoming"]]}


@router.get("/price-history")
def price_history(item: str | None = None, db: Session = Depends(get_db), _: Actor = Depends(require("expense.view"))):
    q = db.query(PriceHistory)
    if item:
        q = q.filter(PriceHistory.item_key.like(f"%{norm(item)}%"))
    return [{"item": p.item_name, "spec": p.spec, "vendor": p.vendor_name, "unit_price": p.unit_price, "date": p.date,
             "source": p.source} for p in q.order_by(PriceHistory.date.desc()).limit(200)]


# ------------------------------------------------------------------ calendar
@router.get("/calendar/events")
def cal_events(db: Session = Depends(get_db), _: Actor = Depends(require("expense.view"))):
    out = []
    for ev in db.query(CalendarEvent).order_by(CalendarEvent.due_date):
        e = db.get(Expense, ev.expense_id)
        out.append({"ref_id": e.ref_id, "title": ev.title, "date": ev.due_date, "status": ev.status,
                    "reminders": ev.reminders, "external_id": ev.external_id, "provider": ev.provider,
                    "last_synced": ev.last_synced})
    return out


@router.post("/calendar/sync")
def cal_sync(db: Session = Depends(get_db), _: Actor = Depends(require("calendar.sync"))):
    return calendar_sync.process_outbox(db)


@router.get("/calendar/outbox")
def cal_outbox(db: Session = Depends(get_db), _: Actor = Depends(require("calendar.sync"))):
    return [{"id": j.id, "kind": j.kind, "status": j.status, "attempts": j.attempts, "error": j.last_error,
             "expense_id": j.payload.get("expense_id"), "updated_at": j.updated_at}
            for j in db.query(OutboxJob).order_by(OutboxJob.id.desc()).limit(100)]


@router.get("/calendar/finance.ics", response_class=PlainTextResponse)
def cal_ics(key: str = "", db: Session = Depends(get_db)):
    """Subscribe-able feed for the local provider (URL carries ?key=AUTOMATION_API_KEY).
    Contains only the fields allowed in calendar events."""
    from ..config import get_settings

    if key != get_settings().automation_api_key:
        raise HTTPException(401, "key tidak valid")
    return PlainTextResponse(calendar_sync.to_ics(db.query(CalendarEvent).all()), media_type="text/calendar")
