"""F. Accounts receivable: student tuition aging, follow-up drafts, and the 'don't chase who already paid' rule."""
from collections import defaultdict
from datetime import date

from sqlalchemy.orm import Session

from ..auth import Actor
from ..database import PaymentAllocation, StudentInvoice
from ..governance import log
from ..util import rupiah, today

BUCKETS = [("belum jatuh tempo", -10_000, 0), ("1-30 hari", 1, 30), ("31-60 hari", 31, 60),
           ("61-90 hari", 61, 90), (">90 hari", 91, 100_000)]


def _bucket(days_late: int) -> str:
    return next(name for name, lo, hi in BUCKETS if lo <= days_late <= hi)


def pending_payment(db: Session, invoice_id: int) -> int:
    """Amount already seen in the bank and proposed for this invoice, waiting for a human to confirm."""
    return sum(a.amount for a in db.query(PaymentAllocation).filter_by(invoice_id=invoice_id, status="PROPOSED"))


def aging(db: Session, outlet: str | None = None) -> dict:
    t = today()
    q = db.query(StudentInvoice).filter(StudentInvoice.status != "LUNAS")
    rows = []
    summary: dict = defaultdict(lambda: defaultdict(int))
    for inv in q.all():
        st = inv.student
        if outlet and st.outlet != outlet:
            continue
        late = (t - date.fromisoformat(inv.due_date)).days
        pend = pending_payment(db, inv.id)
        b = _bucket(late)
        rows.append({"invoice_no": inv.invoice_no, "student": st.name, "student_code": st.code, "outlet": st.outlet,
                     "parent": st.parent_name, "period": inv.period, "amount": inv.amount,
                     "outstanding": inv.outstanding, "days_late": max(late, 0), "bucket": b, "status": inv.status,
                     "pending_bank_match": pend, "followups": inv.followups,
                     # don't chase a family whose transfer is already in the bank waiting for confirmation
                     "do_not_chase": pend >= inv.outstanding})
        summary[st.outlet][b] += inv.outstanding
    rows.sort(key=lambda r: -r["days_late"])
    return {"as_of": t.isoformat(), "rows": rows, "by_outlet": {k: dict(v) for k, v in summary.items()},
            "buckets": [b[0] for b in BUCKETS]}


def followup_message(inv: StudentInvoice) -> str:
    st = inv.student
    return (f"Selamat siang Bapak/Ibu {st.parent_name or ''}, kami dari Halmahera Music {st.outlet}. "
            f"Mengingatkan uang kursus {st.name} ({st.program}) periode {inv.period} sebesar "
            f"{rupiah(inv.outstanding)} yang jatuh tempo {inv.due_date}. Jika sudah transfer, mohon abaikan "
            "pesan ini atau kirimkan bukti transfer agar dapat kami cocokkan. Terima kasih 🙏")


def draft_followup(db: Session, actor: Actor, inv: StudentInvoice) -> dict:
    if inv.status == "LUNAS":
        return {"blocked": True, "reason": "Tagihan sudah LUNAS - tidak perlu ditagih."}
    pend = pending_payment(db, inv.id)
    if pend >= inv.outstanding:
        return {"blocked": True, "reason": f"Ada transfer {rupiah(pend)} di mutasi yang menunggu konfirmasi Finance. "
                "Konfirmasi matching dulu sebelum menagih."}
    log(db, actor, "ar.followup_draft", "invoice", inv.invoice_no)
    return {"blocked": False, "message": followup_message(inv)}


def record_followup(db: Session, actor: Actor, inv: StudentInvoice, result: str, promise_date: str | None) -> None:
    inv.followups = [*(inv.followups or []), {"at": today().isoformat(), "by": actor.username, "result": result,
                                              "promise_date": promise_date}]
    log(db, actor, "ar.followup", "invoice", inv.invoice_no, {"result": result, "promise_date": promise_date})
    db.commit()
