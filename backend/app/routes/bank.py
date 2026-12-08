"""A. Bank statements, payment matching, student invoices (Google Sheets/Excel import), Accurate cross-check."""
import csv
import io

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import Actor, require
from ..database import (BankAccount, BankTransaction, ExceptionItem, ImportBatch, PaymentAllocation, Student,
                        StudentInvoice, get_db)
from ..governance import log
from ..services import bank_import, matching
from ..util import parse_amount, parse_date

router = APIRouter(prefix="/api", tags=["bank"])


def txn_out(t: BankTransaction, db: Session) -> dict:
    return {"id": t.id, "account": t.account.account_no, "bank": t.account.bank, "date": t.txn_date,
            "description": t.description, "amount": t.amount, "direction": t.direction, "reference": t.reference,
            "status": t.status, "allocated": t.allocated_amount, "accurate_ref": t.accurate_ref,
            "exceptions": [{"id": e.id, "kind": e.kind, "message": e.message} for e in
                           db.query(ExceptionItem).filter_by(ref_type="bank_txn", ref_id=str(t.id), status="OPEN")]}


@router.get("/bank/accounts")
def accounts(db: Session = Depends(get_db), _: Actor = Depends(require("bank.view"))):
    return [{"id": a.id, "bank": a.bank, "account_no": a.account_no, "name": a.name, "outlet": a.outlet}
            for a in db.query(BankAccount).order_by(BankAccount.id)]


@router.post("/bank/import")
async def import_statement(account_id: int = Form(...), file: UploadFile = File(...),
                           db: Session = Depends(get_db), actor: Actor = Depends(require("bank.import"))):
    """Upload mutasi (CSV/XLSX/PDF). Re-uploading the same or an overlapping file adds no duplicates.
    Matching runs right after import and only produces proposals."""
    content = await file.read()
    try:
        batch = bank_import.import_statement(db, actor, account_id, file.filename or "mutasi.csv", content)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    result = matching.run_matching(db, actor, account_id)
    return {"batch_id": batch.id, "rows": batch.rows_total, "new": batch.rows_new, "duplicates": batch.rows_duplicate,
            "warnings": batch.warnings, "matching": result}


@router.get("/bank/batches")
def batches(db: Session = Depends(get_db), _: Actor = Depends(require("bank.view"))):
    return [{"id": b.id, "filename": b.filename, "account_id": b.account_id, "by": b.uploaded_by, "rows": b.rows_total,
             "new": b.rows_new, "duplicates": b.rows_duplicate, "warnings": b.warnings, "at": b.created_at}
            for b in db.query(ImportBatch).order_by(ImportBatch.id.desc()).limit(50)]


@router.get("/bank/transactions")
def transactions(status: str | None = None, direction: str | None = None, account_id: int | None = None,
                 db: Session = Depends(get_db), _: Actor = Depends(require("bank.view"))):
    q = db.query(BankTransaction)
    if status:
        q = q.filter(BankTransaction.status.in_(status.split(",")))
    if direction:
        q = q.filter(BankTransaction.direction == direction)
    if account_id:
        q = q.filter(BankTransaction.account_id == account_id)
    return [txn_out(t, db) for t in q.order_by(BankTransaction.txn_date.desc(), BankTransaction.id.desc()).limit(500)]


@router.post("/bank/match/run")
def run_match(db: Session = Depends(get_db), actor: Actor = Depends(require("match.manage"))):
    return matching.run_matching(db, actor)


@router.get("/bank/proposals")
def proposals(db: Session = Depends(get_db), _: Actor = Depends(require("bank.view"))):
    groups: dict[str, dict] = {}
    for a in db.query(PaymentAllocation).filter_by(status="PROPOSED").order_by(PaymentAllocation.id):
        g = groups.setdefault(a.group_key, {
            "group": a.group_key, "txn": txn_out(a.bank_txn, db), "match_type": a.match_type,
            "confidence": a.confidence, "reasons": a.reasons, "allocations": []})
        inv = a.invoice
        g["allocations"].append({"invoice_no": inv.invoice_no, "student": inv.student.name, "period": inv.period,
                                 "outlet": inv.student.outlet, "amount": a.amount, "outstanding": inv.outstanding})
    return list(groups.values())


class Decision(BaseModel):
    note: str | None = None


@router.post("/bank/proposals/{group}/confirm")
def confirm(group: str, body: Decision, db: Session = Depends(get_db), actor: Actor = Depends(require("match.manage"))):
    try:
        return matching.confirm_group(db, actor, group, body.note)
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/bank/proposals/{group}/reject")
def reject(group: str, body: Decision, db: Session = Depends(get_db), actor: Actor = Depends(require("match.manage"))):
    try:
        return matching.reject_group(db, actor, group, body.note or "tidak sesuai")
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


class Allocation(BaseModel):
    invoice_no: str
    amount: int


class ManualAlloc(BaseModel):
    allocations: list[Allocation]
    note: str


@router.post("/bank/transactions/{txn_id}/allocate")
def allocate(txn_id: int, body: ManualAlloc, db: Session = Depends(get_db), actor: Actor = Depends(require("match.manage"))):
    try:
        return matching.manual_allocate(db, actor, txn_id, [a.model_dump() for a in body.allocations], body.note)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/bank/accurate-crosscheck")
async def accurate_crosscheck(file: UploadFile = File(...), db: Session = Depends(get_db),
                              actor: Actor = Depends(require("match.manage"))):
    """Upload Accurate Online receipts export (CSV: tanggal, nominal, nomor)."""
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    rows = []
    for r in csv.DictReader(io.StringIO(text)):
        r = {k.strip().lower(): v for k, v in r.items() if k}
        d = parse_date(r.get("tanggal") or r.get("date"))
        if d:
            rows.append({"date": d, "amount": parse_amount(r.get("nominal") or r.get("amount")),
                         "number": r.get("nomor") or r.get("number")})
    return matching.accurate_crosscheck(db, actor, rows)


# ------------------------------------------------------------------ student invoices
def inv_out(i: StudentInvoice) -> dict:
    s = i.student
    return {"id": i.id, "invoice_no": i.invoice_no, "student": s.name, "student_code": s.code, "parent": s.parent_name,
            "family_code": s.family_code, "outlet": s.outlet, "program": s.program, "period": i.period,
            "description": i.description, "amount": i.amount, "paid": i.paid_amount, "outstanding": i.outstanding,
            "due_date": i.due_date, "status": i.status, "followups": i.followups, "promo_code": s.promo_code}


@router.get("/invoices")
def invoices(status: str | None = None, q: str | None = None, db: Session = Depends(get_db),
             _: Actor = Depends(require("ar.view"))):
    qry = db.query(StudentInvoice).join(Student)
    if status:
        qry = qry.filter(StudentInvoice.status.in_(status.split(",")))
    if q:
        qry = qry.filter(Student.name.ilike(f"%{q}%") | StudentInvoice.invoice_no.ilike(f"%{q}%"))
    return [inv_out(i) for i in qry.order_by(StudentInvoice.due_date.desc()).limit(500)]


@router.post("/invoices/import")
async def import_invoices(file: UploadFile = File(...), db: Session = Depends(get_db),
                          actor: Actor = Depends(require("bank.import"))):
    """Import tagihan siswa from a Google Sheets / Excel export (CSV). Upserts by invoice_no and never touches
    paid_amount (payments only change through confirmed matching).
    Columns: invoice_no, student_code, student_name, parent_name, family_code, outlet, program, period, amount, due_date
    """
    text = (await file.read()).decode("utf-8-sig", errors="replace")
    created = updated = 0
    for r in csv.DictReader(io.StringIO(text)):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        st = db.query(Student).filter_by(code=r["student_code"]).first()
        if not st:
            st = Student(code=r["student_code"], name=r["student_name"], parent_name=r.get("parent_name") or None,
                         family_code=r.get("family_code") or None, outlet=r["outlet"], program=r["program"])
            db.add(st)
            db.flush()
        inv = db.query(StudentInvoice).filter_by(invoice_no=r["invoice_no"]).first()
        if inv:
            if inv.paid_amount == 0:
                inv.amount = parse_amount(r["amount"])
            inv.due_date = parse_date(r["due_date"]) or inv.due_date
            updated += 1
        else:
            db.add(StudentInvoice(invoice_no=r["invoice_no"], student_id=st.id, period=r["period"],
                                  description=f"Uang kursus {r['program']} {r['period']}", amount=parse_amount(r["amount"]),
                                  due_date=parse_date(r["due_date"]) or f"{r['period']}-10", source="sheet"))
            created += 1
    log(db, actor, "invoice.import", detail={"file": file.filename, "created": created, "updated": updated})
    db.commit()
    return {"created": created, "updated": updated}
