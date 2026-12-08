"""A. Payment matching: incoming bank credits -> student invoices.

Rules from the brief:
  * never mark LUNAS just because name + amount match: the engine only PROPOSES; a human confirms;
  * supports instalments (PARTIAL) and one transfer for several invoices (MULTI_INVOICE, e.g. siblings);
  * duplicates, overpayments, ambiguous and unidentified credits go to the Exception Queue;
  * every proposal, confirmation, rejection and manual correction is kept (history).

Matching is deterministic (rapidfuzz + subset-sum), so it is explainable and testable. The LLM is only
used by the assistant to explain results, never to decide a match.
"""
import uuid
from datetime import datetime
from itertools import combinations

from rapidfuzz import fuzz
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..auth import Actor
from ..config import get_settings
from ..database import BankTransaction, PaymentAllocation, Student, StudentInvoice
from ..governance import auto_resolve, flag, log
from ..util import norm, rupiah

MAX_SUBSET = 6


def _reserved(db: Session, invoice_id: int, exclude_txn: int | None = None) -> int:
    q = db.query(func.coalesce(func.sum(PaymentAllocation.amount), 0)).filter(
        PaymentAllocation.invoice_id == invoice_id, PaymentAllocation.status == "PROPOSED")
    if exclude_txn:
        q = q.filter(PaymentAllocation.bank_txn_id != exclude_txn)
    return int(q.scalar() or 0)


def _available(db: Session, inv: StudentInvoice, txn_id: int | None = None) -> int:
    return max(inv.outstanding - _reserved(db, inv.id, txn_id), 0)


def _signal(student: Student, desc_norm: str, desc_compact: str) -> tuple[int, str]:
    """How strongly the bank description points at this student (0-100) and why."""
    if norm(student.code).replace(" ", "") in desc_compact:
        return 100, f"kode siswa {student.code} ada di keterangan"
    best, why = 0, ""
    for label, name in (("nama siswa", student.name), ("nama orang tua", student.parent_name)):
        if not name:
            continue
        n = norm(name)
        # token_set handles "TRSF ... ANDI PRATAMA" and reversed order; partial handles truncation by the bank
        s = max(fuzz.token_set_ratio(n, desc_norm) if len(n.split()) > 1 else 0, fuzz.partial_ratio(n, desc_norm))
        if s > best:
            best, why = int(s), f"{label} '{name}' mirip keterangan ({int(s)}%)"
    return best, why


def _propose(db: Session, txn: BankTransaction, allocs: list[tuple[StudentInvoice, int]], match_type: str,
             confidence: float, reasons: list[str]) -> str:
    group = uuid.uuid4().hex[:12]
    for inv, amt in allocs:
        db.add(PaymentAllocation(bank_txn_id=txn.id, invoice_id=inv.id, amount=amt, group_key=group,
                                 match_type=match_type, confidence=round(confidence, 2), reasons=reasons))
    txn.status = "PROPOSED"
    return group


def match_transaction(db: Session, txn: BankTransaction) -> dict:
    s = get_settings()
    desc_norm = norm(txn.description)
    desc_compact = desc_norm.replace(" ", "")

    # 1) Who is this from? Score every student with an open invoice.
    open_invoices = (db.query(StudentInvoice).join(Student)
                     .filter(StudentInvoice.status != "LUNAS").order_by(StudentInvoice.due_date).all())
    invoice_hit = next((i for i in open_invoices if norm(i.invoice_no).replace(" ", "") in desc_compact), None)
    families: dict[str, tuple[int, str]] = {}
    for inv in open_invoices:
        fam = inv.student.family_code or inv.student.code
        sc, why = (100, f"no. tagihan {inv.invoice_no} ada di keterangan") if inv is invoice_hit else \
            _signal(inv.student, desc_norm, desc_compact)
        if sc >= s.match_name_threshold and sc > families.get(fam, (0, ""))[0]:
            families[fam] = (sc, why)

    if not families:
        same_amount = [i for i in open_invoices if _available(db, i, txn.id) == txn.amount]
        if same_amount:
            txn.status = "EXCEPTION"
            flag(db, "AMBIGUOUS", "bank_txn", txn.id,
                 f"{rupiah(txn.amount)} cocok nominal dengan {len(same_amount)} tagihan, tetapi nama pengirim tidak "
                 "teridentifikasi. Nominal saja tidak cukup untuk mencocokkan.",
                 details={"candidates": [i.invoice_no for i in same_amount[:10]], "description": txn.description})
            return {"result": "AMBIGUOUS", "candidates": [i.invoice_no for i in same_amount[:10]]}
        txn.status = "EXCEPTION"
        flag(db, "UNIDENTIFIED", "bank_txn", txn.id,
             f"Pembayaran {rupiah(txn.amount)} tanggal {txn.txn_date} belum teridentifikasi.",
             details={"description": txn.description})
        return {"result": "UNIDENTIFIED"}

    ranked = sorted(families.items(), key=lambda kv: kv[1][0], reverse=True)
    if len(ranked) > 1 and ranked[0][1][0] - ranked[1][1][0] < 8:
        txn.status = "EXCEPTION"
        flag(db, "AMBIGUOUS", "bank_txn", txn.id,
             f"Keterangan transfer cocok dengan beberapa siswa/keluarga: {', '.join(f for f, _ in ranked[:4])}.",
             details={"candidates": {f: w for f, (_, w) in ranked[:4]}, "description": txn.description})
        return {"result": "AMBIGUOUS", "candidates": [f for f, _ in ranked[:4]]}

    fam, (score, why) = ranked[0]
    fam_invoices = [i for i in open_invoices if (i.student.family_code or i.student.code) == fam]
    avail = [(i, _available(db, i, txn.id)) for i in fam_invoices]
    avail = [(i, a) for i, a in avail if a > 0]
    reasons = [why]
    base_conf = 0.6 + 0.4 * (score / 100)

    if not avail:
        txn.status = "EXCEPTION"
        flag(db, "OVERPAYMENT", "bank_txn", txn.id,
             f"Pengirim teridentifikasi ({fam}) tetapi semua tagihannya sudah lunas/diproses. "
             f"Kemungkinan pembayaran ganda {rupiah(txn.amount)}.", severity="high",
             details={"family": fam, "description": txn.description})
        return {"result": "POSSIBLE_DOUBLE_PAYMENT", "family": fam}

    # 2) exact single invoice
    exact = [(i, a) for i, a in avail if a == txn.amount]
    if exact:
        inv, a = exact[0]
        reasons.append(f"nominal sama persis dengan sisa tagihan {inv.invoice_no}")
        g = _propose(db, txn, [(inv, a)], "EXACT", base_conf, reasons)
        return {"result": "PROPOSED", "type": "EXACT", "group": g, "invoices": [inv.invoice_no]}

    # 3) one transfer for several invoices (siblings / several months)
    for k in range(2, min(len(avail), MAX_SUBSET) + 1):
        for combo in combinations(avail, k):
            if sum(a for _, a in combo) == txn.amount:
                reasons.append(f"satu transfer = jumlah {k} tagihan: " + ", ".join(i.invoice_no for i, _ in combo))
                g = _propose(db, txn, list(combo), "MULTI_INVOICE", base_conf - 0.05, reasons)
                return {"result": "PROPOSED", "type": "MULTI_INVOICE", "group": g,
                        "invoices": [i.invoice_no for i, _ in combo]}

    total = sum(a for _, a in avail)
    if txn.amount < total:
        # 4) instalment: allocate oldest-due first
        left, allocs = txn.amount, []
        for inv, a in avail:
            if left <= 0:
                break
            take = min(a, left)
            allocs.append((inv, take))
            left -= take
        reasons.append(f"pembayaran sebagian: {rupiah(txn.amount)} dari sisa {rupiah(total)} (alokasi tagihan tertua dulu)")
        g = _propose(db, txn, allocs, "PARTIAL", base_conf - 0.15, reasons)
        return {"result": "PROPOSED", "type": "PARTIAL", "group": g, "invoices": [i.invoice_no for i, _ in allocs]}

    # 5) overpayment: propose the full outstanding, flag the excess
    excess = txn.amount - total
    reasons.append(f"kelebihan bayar {rupiah(excess)} di atas total sisa tagihan {rupiah(total)}")
    g = _propose(db, txn, avail, "MULTI_INVOICE" if len(avail) > 1 else "EXACT", base_conf - 0.2, reasons)
    flag(db, "OVERPAYMENT", "bank_txn", txn.id,
         f"Kelebihan pembayaran {rupiah(excess)} dari {fam}. Tentukan: deposit bulan depan atau refund.",
         details={"family": fam, "excess": excess, "group": g})
    return {"result": "PROPOSED", "type": "OVERPAYMENT", "group": g, "excess": excess}


def run_matching(db: Session, actor: Actor, account_id: int | None = None) -> dict:
    q = db.query(BankTransaction).filter(BankTransaction.direction == "CR", BankTransaction.status == "UNMATCHED")
    if account_id:
        q = q.filter(BankTransaction.account_id == account_id)
    results = {"PROPOSED": 0, "AMBIGUOUS": 0, "UNIDENTIFIED": 0, "POSSIBLE_DOUBLE_PAYMENT": 0}
    for txn in q.order_by(BankTransaction.txn_date, BankTransaction.id).all():
        r = match_transaction(db, txn)
        results[r["result"]] = results.get(r["result"], 0) + 1
        db.flush()
    log(db, actor, "match.run", detail=results)
    db.commit()
    return results


def _apply_invoice_status(inv: StudentInvoice) -> None:
    inv.status = "LUNAS" if inv.paid_amount >= inv.amount else ("SEBAGIAN" if inv.paid_amount > 0 else "BELUM_BAYAR")


def confirm_group(db: Session, actor: Actor, group_key: str, note: str | None = None) -> dict:
    allocs = db.query(PaymentAllocation).filter_by(group_key=group_key).all()
    if not allocs:
        raise ValueError("Usulan matching tidak ditemukan")
    if any(a.status != "PROPOSED" for a in allocs):
        raise ValueError("Usulan ini sudah diputuskan sebelumnya (tidak diproses dua kali).")
    txn = allocs[0].bank_txn
    for a in allocs:  # re-check at confirmation time: invoice may have been paid meanwhile
        if a.amount > a.invoice.outstanding:
            raise ValueError(f"Sisa tagihan {a.invoice.invoice_no} sekarang {rupiah(a.invoice.outstanding)}, "
                             f"lebih kecil dari alokasi {rupiah(a.amount)}. Jalankan ulang matching.")
    for a in allocs:
        a.status, a.decided_by, a.decided_at = "CONFIRMED", actor.username, datetime.utcnow()
        a.invoice.paid_amount += a.amount
        _apply_invoice_status(a.invoice)
        txn.allocated_amount += a.amount
    txn.status = "MATCHED" if txn.allocated_amount >= txn.amount else "EXCEPTION"
    for kind in ("AMBIGUOUS", "UNIDENTIFIED"):
        auto_resolve(db, kind, "bank_txn", txn.id, f"Dikonfirmasi {actor.username}", actor.username)
    log(db, actor, "match.confirm", "bank_txn", txn.id,
        {"group": group_key, "invoices": [a.invoice.invoice_no for a in allocs], "note": note,
         "status_after": {a.invoice.invoice_no: a.invoice.status for a in allocs}})
    db.commit()
    return {"txn_status": txn.status, "invoices": {a.invoice.invoice_no: a.invoice.status for a in allocs}}


def reject_group(db: Session, actor: Actor, group_key: str, reason: str) -> dict:
    allocs = db.query(PaymentAllocation).filter_by(group_key=group_key, status="PROPOSED").all()
    if not allocs:
        raise ValueError("Tidak ada usulan aktif dengan ID ini")
    txn = allocs[0].bank_txn
    for a in allocs:
        a.status, a.decided_by, a.decided_at = "REJECTED", actor.username, datetime.utcnow()
    txn.status = "EXCEPTION"
    flag(db, "UNIDENTIFIED", "bank_txn", txn.id, f"Usulan agent ditolak staf: {reason}. Perlu alokasi manual.",
         details={"description": txn.description, "rejected_group": group_key})
    log(db, actor, "match.reject", "bank_txn", txn.id, {"group": group_key, "reason": reason})
    db.commit()
    return {"txn_status": txn.status}


def manual_allocate(db: Session, actor: Actor, txn_id: int, allocations: list[dict], note: str) -> dict:
    """Human correction: staff decides the allocation; recorded as MANUAL and confirmed in one step."""
    txn = db.get(BankTransaction, txn_id)
    if not txn or txn.direction != "CR":
        raise ValueError("Transaksi masuk tidak ditemukan")
    total = sum(int(a["amount"]) for a in allocations)
    if txn.allocated_amount + total > txn.amount:
        raise ValueError(f"Alokasi melebihi nominal transfer ({rupiah(txn.amount)}).")
    for p in db.query(PaymentAllocation).filter_by(bank_txn_id=txn.id, status="PROPOSED"):
        p.status, p.decided_by, p.decided_at = "REJECTED", actor.username, datetime.utcnow()
    group = uuid.uuid4().hex[:12]
    for a in allocations:
        inv = db.query(StudentInvoice).filter_by(invoice_no=a["invoice_no"]).first()
        if not inv:
            raise ValueError(f"Tagihan {a['invoice_no']} tidak ada")
        if int(a["amount"]) > inv.outstanding:
            raise ValueError(f"Alokasi ke {inv.invoice_no} melebihi sisa tagihan {rupiah(inv.outstanding)}")
        db.add(PaymentAllocation(bank_txn_id=txn.id, invoice_id=inv.id, amount=int(a["amount"]), group_key=group,
                                 match_type="MANUAL", confidence=1.0, reasons=[f"koreksi manual: {note}"],
                                 status="CONFIRMED", proposed_by=actor.username, decided_by=actor.username,
                                 decided_at=datetime.utcnow()))
        inv.paid_amount += int(a["amount"])
        _apply_invoice_status(inv)
    txn.allocated_amount += total
    txn.status = "MATCHED" if txn.allocated_amount >= txn.amount else "EXCEPTION"
    for kind in ("AMBIGUOUS", "UNIDENTIFIED", "OVERPAYMENT"):
        if txn.status == "MATCHED":
            auto_resolve(db, kind, "bank_txn", txn.id, f"Alokasi manual oleh {actor.username}: {note}", actor.username)
    log(db, actor, "match.manual", "bank_txn", txn.id, {"allocations": allocations, "note": note})
    db.commit()
    return {"txn_status": txn.status}


def accurate_crosscheck(db: Session, actor: Actor, rows: list[dict]) -> dict:
    """Cross-check MATCHED bank credits against an Accurate Online receipts export (date, amount, number).

    MVP uses the Accurate CSV export; swap for the Accurate Online API (OAuth) once credentials exist.
    """
    pool = [dict(r, used=False) for r in rows]
    missing_in_accurate = []
    for txn in db.query(BankTransaction).filter(BankTransaction.direction == "CR",
                                                BankTransaction.status == "MATCHED"):
        hit = next((r for r in pool if not r["used"] and r["amount"] == txn.amount
                    and abs((datetime.fromisoformat(r["date"]) - datetime.fromisoformat(txn.txn_date)).days) <= 3),
                   None)
        if hit:
            hit["used"] = True
            txn.accurate_ref = hit.get("number")
        else:
            missing_in_accurate.append(txn.id)
            flag(db, "NOT_IN_ACCURATE", "bank_txn", txn.id,
                 f"Penerimaan {rupiah(txn.amount)} ({txn.txn_date}) sudah dicocokkan tetapi belum ada di Accurate.",
                 severity="low")
    only_in_accurate = [r for r in pool if not r["used"]]
    log(db, actor, "accurate.crosscheck", detail={"missing_in_accurate": len(missing_in_accurate),
                                                  "only_in_accurate": len(only_in_accurate)})
    db.commit()
    return {"missing_in_accurate": missing_in_accurate,
            "only_in_accurate": [{k: v for k, v in r.items() if k != "used"} for r in only_in_accurate]}
