"""I. Master Tarif & Promo.

* Every tariff document is versioned with an effective date, source, and approval status.
* Lookups take a date: a calculation for 2025-03 always uses the version effective then, so a new
  version never rewrites history (UAT: "Perubahan tarif tanpa merusak perhitungan historis").
* Only APPROVED versions are used; only the owner approves (tariff.approve). Drafts never apply.
* Promos: Marketing submits -> Finance reviews -> Agent CEO escalation -> owner approves. A promo that
  is not DISETUJUI is ignored by every check (UAT: "Promo belum disetujui tidak dapat digunakan").
"""
from datetime import datetime

from sqlalchemy.orm import Session

from ..auth import Actor
from ..database import Promo, Student, StudentInvoice, TariffVersion
from ..governance import escalate, flag, log
from ..util import rupiah

KINDS = ("kursus", "honor", "royalti", "lms", "lms_honor", "fasilitas")


def effective(db: Session, kind: str, on_date: str) -> TariffVersion | None:
    """Approved version of `kind` in force on `on_date` (YYYY-MM-DD or YYYY-MM)."""
    d = on_date if len(on_date) == 10 else f"{on_date}-01"
    return (db.query(TariffVersion)
            .filter(TariffVersion.kind == kind, TariffVersion.status == "APPROVED", TariffVersion.effective_from <= d)
            .order_by(TariffVersion.effective_from.desc(), TariffVersion.id.desc()).first())


def propose(db: Session, actor: Actor, kind: str, version: str, effective_from: str, source: str, payload: dict,
            notes: str | None = None) -> TariffVersion:
    if kind not in KINDS:
        raise ValueError(f"Jenis tarif harus salah satu dari {KINDS}")
    tv = TariffVersion(kind=kind, version=version, effective_from=effective_from, source=source, payload=payload,
                       notes=notes, created_by=actor.username, status="DRAFT")
    db.add(tv)
    db.flush()
    escalate(db, actor, "TARIFF_CHANGE", "tariff", tv.id, f"Tarif {kind} {version} berlaku {effective_from}",
             "Perubahan tarif membutuhkan persetujuan pemilik.",
             {"kind": kind, "version": version, "effective_from": effective_from, "source": source,
              "current": (lambda c: c and {"version": c.version, "effective_from": c.effective_from})(
                  effective(db, kind, effective_from))})
    log(db, actor, "tariff.propose", "tariff", tv.id, {"kind": kind, "version": version})
    db.commit()
    return tv


def decide_tariff(db: Session, actor: Actor, tv: TariffVersion, approve: bool) -> None:
    tv.status = "APPROVED" if approve else "REJECTED"
    if approve:
        tv.approved_by, tv.approved_at = actor.username, datetime.utcnow()
    log(db, actor, "tariff.decide", "tariff", tv.id, {"status": tv.status})


# ------------------------------------------------------------------ promos
def submit_promo(db: Session, actor: Actor, data: dict) -> Promo:
    p = Promo(**{k: data[k] for k in ("code", "name", "program", "discount_type", "value", "valid_from", "valid_to")},
              submitted_by=actor.username, status="DIAJUKAN")
    db.add(p)
    db.flush()
    log(db, actor, "promo.submit", "promo", p.code, data)
    db.commit()
    return p


def review_promo(db: Session, actor: Actor, p: Promo, ok: bool, note: str | None = None) -> Promo:
    if p.status != "DIAJUKAN":
        raise ValueError("Promo sudah diperiksa")
    p.reviewed_by = actor.username
    if not ok:
        p.status = "DITOLAK"
    else:
        p.status = "MENUNGGU_CEO"
        escalate(db, actor, "PROMO", "promo", p.code, f"Promo {p.code}: {p.name}",
                 note or "Promo baru membutuhkan persetujuan pejabat berwenang.",
                 {"code": p.code, "program": p.program, "discount": f"{p.value}{'%' if p.discount_type == 'pct' else ''}",
                  "valid": f"{p.valid_from} s/d {p.valid_to}", "submitted_by": p.submitted_by})
    log(db, actor, "promo.review", "promo", p.code, {"ok": ok, "note": note})
    db.commit()
    return p


def decide_promo(db: Session, actor: Actor, p: Promo, approve: bool) -> None:
    p.status = "DISETUJUI" if approve else "DITOLAK"
    p.approved_by = actor.username if approve else None
    log(db, actor, "promo.decide", "promo", p.code, {"status": p.status})


def active_promo(db: Session, code: str | None, on_date: str) -> Promo | None:
    if not code:
        return None
    d = on_date if len(on_date) == 10 else f"{on_date}-01"
    return (db.query(Promo).filter(Promo.code == code, Promo.status == "DISETUJUI",
                                   Promo.valid_from <= d, Promo.valid_to >= d).first())


def check_tuition(db: Session, invoice: StudentInvoice) -> dict:
    """Is the invoice amount right for the student's program, period tariff, and (approved) promo?"""
    st: Student = invoice.student
    tv = effective(db, "kursus", invoice.period)
    if not tv:
        return {"ok": None, "message": f"Belum ada tarif kursus disetujui untuk periode {invoice.period}."}
    base = tv.payload.get("programs", {}).get(st.program)
    if base is None:
        return {"ok": None, "message": f"Program {st.program} tidak ada di tarif {tv.version}."}
    promo = active_promo(db, st.promo_code, invoice.period)
    expected = base
    note = f"tarif {st.program} {rupiah(base)} (versi {tv.version}, berlaku {tv.effective_from})"
    if st.promo_code and not promo:
        note += f"; promo {st.promo_code} TIDAK berlaku (belum disetujui / di luar periode), jadi tidak dipotong"
    if promo and promo.program in ("ALL", st.program):
        disc = base * promo.value // 100 if promo.discount_type == "pct" else promo.value
        expected = base - disc
        note += f"; promo {promo.code} -{rupiah(disc)}"
    ok = invoice.amount == expected
    if not ok:
        flag(db, "TARIFF_MISMATCH", "invoice", invoice.invoice_no,
             f"Tagihan {invoice.invoice_no} {rupiah(invoice.amount)} ≠ seharusnya {rupiah(expected)} ({note}).",
             details={"expected": expected, "actual": invoice.amount})
    return {"ok": ok, "expected": expected, "actual": invoice.amount, "message": note,
            "tariff_version": tv.version}
