"""F/G/H/I: receivables, teacher honor, royalty/LMS fees, Master Tarif, promos."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import Actor, require
from ..database import HonorClaim, Promo, StudentInvoice, TariffVersion, Teacher, get_db
from ..governance import log
from ..services import honor as honor_svc
from ..services import receivables as ar
from ..services import tariffs as svc

router = APIRouter(prefix="/api", tags=["master"])


# ------------------------------------------------------------------ tariffs
def tv_out(t: TariffVersion) -> dict:
    return {"id": t.id, "kind": t.kind, "version": t.version, "effective_from": t.effective_from, "source": t.source,
            "payload": t.payload, "status": t.status, "notes": t.notes, "created_by": t.created_by,
            "approved_by": t.approved_by, "approved_at": t.approved_at}


@router.get("/tariffs")
def tariffs(kind: str | None = None, db: Session = Depends(get_db), _: Actor = Depends(require("tariff.view"))):
    q = db.query(TariffVersion)
    if kind:
        q = q.filter_by(kind=kind)
    return [tv_out(t) for t in q.order_by(TariffVersion.kind, TariffVersion.effective_from.desc())]


@router.get("/tariffs/effective")
def tariff_effective(kind: str, date: str, db: Session = Depends(get_db), _: Actor = Depends(require("tariff.view"))):
    t = svc.effective(db, kind, date)
    return tv_out(t) if t else None


class TariffIn(BaseModel):
    kind: str
    version: str
    effective_from: str
    source: str
    payload: dict
    notes: str | None = None


@router.post("/tariffs")
def propose_tariff(body: TariffIn, db: Session = Depends(get_db), actor: Actor = Depends(require("tariff.propose"))):
    """Creates a DRAFT version + Agent CEO escalation. Only the owner's approval makes it effective."""
    try:
        return tv_out(svc.propose(db, actor, **body.model_dump()))
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


# ------------------------------------------------------------------ promos
def promo_out(p: Promo) -> dict:
    return {"id": p.id, "code": p.code, "name": p.name, "program": p.program, "discount_type": p.discount_type,
            "value": p.value, "valid_from": p.valid_from, "valid_to": p.valid_to, "status": p.status,
            "submitted_by": p.submitted_by, "reviewed_by": p.reviewed_by, "approved_by": p.approved_by}


@router.get("/promos")
def promos(db: Session = Depends(get_db), _: Actor = Depends(require("promo.view"))):
    return [promo_out(p) for p in db.query(Promo).order_by(Promo.id.desc())]


class PromoIn(BaseModel):
    code: str
    name: str
    program: str = "ALL"
    discount_type: str
    value: int
    valid_from: str
    valid_to: str


@router.post("/promos")
def submit_promo(body: PromoIn, db: Session = Depends(get_db), actor: Actor = Depends(require("promo.submit"))):
    try:
        return promo_out(svc.submit_promo(db, actor, body.model_dump()))
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"Kode promo {body.code} sudah ada") from e


class ReviewIn(BaseModel):
    ok: bool
    note: str | None = None


@router.post("/promos/{code}/review")
def review_promo(code: str, body: ReviewIn, db: Session = Depends(get_db), actor: Actor = Depends(require("promo.review"))):
    p = db.query(Promo).filter_by(code=code).first()
    if not p:
        raise HTTPException(404, "Promo tidak ditemukan")
    try:
        return promo_out(svc.review_promo(db, actor, p, body.ok, body.note))
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/invoices/{invoice_no}/tariff-check")
def tariff_check(invoice_no: str, db: Session = Depends(get_db), actor: Actor = Depends(require("tariff.view"))):
    inv = db.query(StudentInvoice).filter_by(invoice_no=invoice_no).first()
    if not inv:
        raise HTTPException(404, "Tagihan tidak ditemukan")
    res = svc.check_tuition(db, inv)
    log(db, actor, "tariff.check", "invoice", invoice_no, {"ok": res.get("ok")})
    db.commit()
    return res


# ------------------------------------------------------------------ receivables
@router.get("/receivables/aging")
def aging(outlet: str | None = None, db: Session = Depends(get_db), _: Actor = Depends(require("ar.view"))):
    return ar.aging(db, outlet)


@router.post("/receivables/{invoice_no}/draft")
def draft(invoice_no: str, db: Session = Depends(get_db), actor: Actor = Depends(require("ar.followup"))):
    inv = db.query(StudentInvoice).filter_by(invoice_no=invoice_no).first()
    if not inv:
        raise HTTPException(404, "Tagihan tidak ditemukan")
    r = ar.draft_followup(db, actor, inv)
    db.commit()
    return r


class FollowupIn(BaseModel):
    result: str
    promise_date: str | None = None


@router.post("/receivables/{invoice_no}/followup")
def followup(invoice_no: str, body: FollowupIn, db: Session = Depends(get_db), actor: Actor = Depends(require("ar.followup"))):
    inv = db.query(StudentInvoice).filter_by(invoice_no=invoice_no).first()
    if not inv:
        raise HTTPException(404, "Tagihan tidak ditemukan")
    ar.record_followup(db, actor, inv, body.result, body.promise_date)
    return {"ok": True, "followups": inv.followups}


# ------------------------------------------------------------------ honor & fees
@router.get("/teachers")
def teachers(db: Session = Depends(get_db), _: Actor = Depends(require("honor.audit"))):
    return [{"id": t.id, "name": t.name, "grade": t.grade, "join_date": t.join_date, "outlet": t.outlet}
            for t in db.query(Teacher).order_by(Teacher.name)]


def claim_out(c: HonorClaim) -> dict:
    return {"id": c.id, "teacher": c.teacher.name, "teacher_id": c.teacher_id, "grade": c.teacher.grade,
            "period": c.period, "class_code": c.class_code, "program": c.program, "class_type": c.class_type,
            "students": c.students, "sessions": c.sessions, "substitute_for": c.substitute_for,
            "claimed_amount": c.claimed_amount, "status": c.status, "check_result": c.check_result}


@router.get("/honor/claims")
def claims(period: str | None = None, db: Session = Depends(get_db), _: Actor = Depends(require("honor.audit"))):
    q = db.query(HonorClaim)
    if period:
        q = q.filter_by(period=period)
    return [claim_out(c) for c in q.order_by(HonorClaim.period.desc(), HonorClaim.id)]


class ClaimIn(BaseModel):
    teacher_id: int
    period: str
    class_code: str
    program: str
    class_type: str
    students: int
    sessions: int
    claimed_amount: int
    substitute_for: int | None = None


@router.post("/honor/claims")
def add_claim(body: ClaimIn, db: Session = Depends(get_db), actor: Actor = Depends(require("honor.audit"))):
    c = HonorClaim(**body.model_dump())
    db.add(c)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, "Honor guru ini untuk kelas & periode yang sama sudah pernah diajukan.") from e
    honor_svc.audit_claim(db, actor, c)
    db.commit()
    return claim_out(c)


@router.post("/honor/audit")
def audit_all(period: str | None = None, db: Session = Depends(get_db), actor: Actor = Depends(require("honor.audit"))):
    q = db.query(HonorClaim)
    if period:
        q = q.filter_by(period=period)
    out = [dict(claim_out(c), check_result=honor_svc.audit_claim(db, actor, c)) for c in q.all()]
    db.commit()
    return out


class FeeIn(BaseModel):
    kind: str
    period: str
    billed_amount: int
    quantity: int


@router.post("/fees/check")
def fee_check(body: FeeIn, db: Session = Depends(get_db), actor: Actor = Depends(require("honor.audit"))):
    r = honor_svc.check_fee(db, **body.model_dump())
    log(db, actor, "fee.check", detail={**body.model_dump(), "ok": r.get("ok")})
    db.commit()
    return r
