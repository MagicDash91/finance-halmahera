"""Agent tools (LangChain). Built per user: a tool is only given to the model if the user's role has the
permission, so the restriction lives in the tool layer, not just the prompt (brief §5).

No tool can approve, pay, mark LUNAS, or change tariffs: those are human-only API actions.
No tool returns revenue-minus-cost / margin / P&L figures.
"""
import json
from collections.abc import Callable
from contextlib import contextmanager

from langchain_core.tools import StructuredTool
from sqlalchemy import or_

from ..auth import Actor
from ..database import (BankTransaction, ExceptionItem, Expense, HonorClaim, PaymentAllocation, SessionLocal,
                        Student, StudentInvoice, Teacher, Vendor)
from ..governance import escalate, log
from ..services import expenses as exp_svc
from ..services import honor as honor_svc
from ..services import knowledge as kb
from ..services import matching
from ..services import receivables as ar
from ..services import tariffs as tariff_svc
from ..util import rupiah


@contextmanager
def session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _j(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _exp_row(e: Expense) -> dict:
    return {"ref": e.ref_id, "title": e.title, "category": e.category, "vendor": e.vendor.name if e.vendor else None,
            "invoice_no": e.invoice_no, "item": e.item_name, "qty": e.qty, "unit_price": rupiah(e.unit_price),
            "amount": rupiah(e.amount), "due_date": e.due_date,
            "scheduled_date": e.scheduled_date, "status": e.status, "paid_at": e.paid_at, "pic": e.pic}


def build_tools(actor: Actor, thread_id: str | None = None) -> list[StructuredTool]:
    agent_actor = Actor(actor.username, actor.name, actor.role, channel="agent")

    def audit(db, action: str, detail: dict):
        log(db, agent_actor, f"tool.{action}", detail=detail, thread_id=thread_id)
        db.commit()

    # ---------------------------------------------------------------- A. bank / matching
    def cek_mutasi_belum_cocok(limit: int = 20) -> str:
        """Daftar mutasi bank MASUK yang belum cocok, ambigu, belum teridentifikasi, atau masih menunggu
        konfirmasi Finance (usulan matching). Gunakan untuk 'cek transaksi bank yang belum cocok'."""
        with session() as db:
            txns = (db.query(BankTransaction).filter(BankTransaction.direction == "CR",
                                                     BankTransaction.status.in_(["UNMATCHED", "EXCEPTION", "PROPOSED"]))
                    .order_by(BankTransaction.txn_date).limit(limit).all())
            out = []
            for t in txns:
                props = db.query(PaymentAllocation).filter_by(bank_txn_id=t.id, status="PROPOSED").all()
                exc = db.query(ExceptionItem).filter_by(ref_type="bank_txn", ref_id=str(t.id), status="OPEN").all()
                out.append({"txn_id": t.id, "date": t.txn_date, "amount": rupiah(t.amount), "desc": t.description,
                            "status": t.status, "proposal": [{"invoice": p.invoice.invoice_no, "amount": rupiah(p.amount),
                                                              "type": p.match_type, "confidence": p.confidence,
                                                              "reasons": p.reasons} for p in props],
                            "exceptions": [f"{e.kind}: {e.message}" for e in exc]})
            audit(db, "cek_mutasi_belum_cocok", {"count": len(out)})
            return _j({"count": len(out), "transactions": out,
                       "note": "Usulan (PROPOSED) belum mengubah status tagihan; perlu konfirmasi Finance."})

    def jalankan_matching() -> str:
        """Jalankan pencocokan otomatis untuk semua mutasi masuk yang belum diproses. Hasilnya hanya USULAN
        dan exception; tidak ada tagihan yang ditandai LUNAS tanpa konfirmasi manusia."""
        with session() as db:
            return _j(matching.run_matching(db, agent_actor))

    # ---------------------------------------------------------------- B/C/D. payables
    def cek_invoice_sudah_dibayar(vendor: str = "", invoice_no: str = "", amount: int = 0) -> str:
        """Cek apakah invoice/tagihan vendor sudah pernah diajukan atau dibayar. Isi minimal salah satu:
        nama vendor, nomor invoice, atau nominal (rupiah, angka)."""
        with session() as db:
            q = db.query(Expense).outerjoin(Vendor)
            if vendor:
                q = q.filter(Vendor.name.ilike(f"%{vendor}%"))
            if invoice_no:
                q = q.filter(Expense.invoice_no.ilike(f"%{invoice_no.strip()}%"))
            if amount:
                q = q.filter(Expense.amount == int(amount))
            rows = [_exp_row(e) for e in q.order_by(Expense.created_at.desc()).limit(10)]
            audit(db, "cek_invoice_sudah_dibayar", {"vendor": vendor, "invoice_no": invoice_no, "amount": amount})
            paid = [r for r in rows if r["status"] in ("DIBAYAR", "TERVERIFIKASI")]
            return _j({"found": len(rows), "already_paid": paid, "all_matches": rows})

    def pengeluaran_jatuh_tempo(days: int = 7) -> str:
        """Pengeluaran/tagihan yang sudah disetujui atau dijadwalkan dan jatuh tempo dalam N hari ke depan,
        plus yang sudah lewat jatuh tempo (terlambat)."""
        with session() as db:
            r = exp_svc.upcoming(db, days)
            audit(db, "pengeluaran_jatuh_tempo", {"days": days})
            return _j({"overdue": [_exp_row(e) for e in r["overdue"]], "upcoming": [_exp_row(e) for e in r["upcoming"]]})

    def periksa_pengeluaran(ref_id: str) -> str:
        """Jalankan pemeriksaan lengkap pada satu pengajuan (EXP-/SPN-...): kelengkapan dokumen, duplikat,
        sudah dibayar, anomali harga vs histori & vendor lain, anggaran."""
        with session() as db:
            e = db.query(Expense).filter_by(ref_id=ref_id.strip().upper()).first()
            if not e:
                return _j({"error": f"{ref_id} tidak ditemukan"})
            res = exp_svc.run_check(db, agent_actor, e)
            db.commit()
            return _j({"expense": _exp_row(e), **res})

    def cek_harga_tidak_wajar() -> str:
        """Daftar temuan anomali harga (PRICE ANOMALY) dan pengeluaran di luar anggaran yang masih terbuka."""
        with session() as db:
            items = (db.query(ExceptionItem).filter(ExceptionItem.kind.in_(["PRICE_ANOMALY", "OVER_BUDGET"]),
                                                    ExceptionItem.status == "OPEN").all())
            audit(db, "cek_harga_tidak_wajar", {"count": len(items)})
            return _j([{"kind": i.kind, "ref": i.ref_id, "message": i.message, "severity": i.severity} for i in items])

    def sponsorship_belum_dibayar() -> str:
        """Sponsorship/event marketing yang sudah disetujui atau dijadwalkan tetapi belum dibayar."""
        with session() as db:
            rows = db.query(Expense).filter(Expense.category.in_(["sponsorship", "event"]),
                                            Expense.status.in_(["DISETUJUI", "DIJADWALKAN"])).all()
            audit(db, "sponsorship_belum_dibayar", {"count": len(rows)})
            return _j([_exp_row(e) for e in rows])

    # ---------------------------------------------------------------- F. receivables
    def piutang_siswa(outlet: str = "") -> str:
        """Ringkasan piutang uang kursus per outlet dan umur tunggakan, plus daftar siswa yang belum bayar.
        Siswa dengan transfer yang menunggu konfirmasi ditandai do_not_chase (jangan ditagih dulu)."""
        with session() as db:
            r = ar.aging(db, outlet or None)
            audit(db, "piutang_siswa", {"outlet": outlet})
            r["rows"] = r["rows"][:25]
            return _j(r)

    def buat_draf_penagihan(invoice_no: str) -> str:
        """Siapkan draf pesan WhatsApp follow-up untuk satu tagihan siswa (tidak dikirim otomatis)."""
        with session() as db:
            inv = db.query(StudentInvoice).filter_by(invoice_no=invoice_no.strip().upper()).first()
            if not inv:
                return _j({"error": f"Tagihan {invoice_no} tidak ditemukan"})
            r = ar.draft_followup(db, agent_actor, inv)
            db.commit()
            return _j(r)

    # ---------------------------------------------------------------- G/H/I. honor, fees, tariffs
    def cek_honor_guru(teacher_name: str, period: str = "") -> str:
        """Audit honor guru: grade, tarif per program/level, jumlah siswa, masa kerja, guru pengganti, dan
        klaim ganda. period format YYYY-MM (kosong = semua periode)."""
        with session() as db:
            q = db.query(HonorClaim).join(Teacher, HonorClaim.teacher_id == Teacher.id).filter(
                Teacher.name.ilike(f"%{teacher_name}%"))
            if period:
                q = q.filter(HonorClaim.period == period)
            out = []
            for c in q.all():
                res = honor_svc.audit_claim(db, agent_actor, c)
                out.append({"claim_id": c.id, "teacher": c.teacher.name, "grade": c.teacher.grade, "period": c.period,
                            "class": c.class_code, "program": c.program, "claimed": rupiah(c.claimed_amount),
                            "status": c.status, **{k: v for k, v in res.items() if k != "ok"}})
            db.commit()
            return _j(out or {"error": "Klaim honor tidak ditemukan"})

    def cek_tarif_siswa(student: str, period: str = "") -> str:
        """Cek apakah tagihan uang kursus seorang siswa sesuai tarif yang berlaku dan promo yang SUDAH
        disetujui. student = nama atau kode siswa; period YYYY-MM (opsional)."""
        with session() as db:
            q = db.query(StudentInvoice).join(Student).filter(
                or_(Student.name.ilike(f"%{student}%"), Student.code.ilike(f"%{student}%")))
            if period:
                q = q.filter(StudentInvoice.period == period)
            out = [{"invoice": i.invoice_no, "student": i.student.name, "program": i.student.program,
                    "period": i.period, **tariff_svc.check_tuition(db, i)} for i in q.limit(6)]
            db.commit()
            audit(db, "cek_tarif_siswa", {"student": student, "period": period})
            return _j(out or {"error": "Siswa/tagihan tidak ditemukan"})

    def cek_tagihan_royalti_lms(kind: str, period: str, billed_amount: int, quantity: int) -> str:
        """Bandingkan tagihan royalti/LMS/fasilitas dengan tarif resmi yang berlaku. kind: royalti | lms |
        lms_honor | fasilitas. quantity = dasar perhitungan (mis. jumlah siswa aktif)."""
        with session() as db:
            r = honor_svc.check_fee(db, kind, period, int(billed_amount), int(quantity))
            audit(db, "cek_tagihan_royalti_lms", {"kind": kind, "period": period})
            return _j(r)

    # ---------------------------------------------------------------- governance & knowledge
    def cari_histori_kasus(query: str) -> str:
        """Cari penyelesaian kasus serupa di Knowledge Base Finance yang sudah divalidasi."""
        with session() as db:
            hits = kb.search(db, query)
            audit(db, "cari_histori_kasus", {"query": query, "hits": len(hits)})
            return _j(hits or {"result": "Belum ada kasus tervalidasi yang mirip."})

    def daftar_exception(kind: str = "") -> str:
        """Daftar Exception Queue yang masih terbuka (opsional filter kind, mis. DUPLICATE_INVOICE)."""
        with session() as db:
            q = db.query(ExceptionItem).filter_by(status="OPEN")
            if kind:
                q = q.filter(ExceptionItem.kind == kind.upper())
            items = q.order_by(ExceptionItem.created_at.desc()).limit(30).all()
            return _j([{"id": i.id, "kind": i.kind, "severity": i.severity, "ref": f"{i.ref_type}:{i.ref_id}",
                        "message": i.message} for i in items])

    def ajukan_eskalasi_ceo(ref_type: str, ref_id: str, title: str, reason: str) -> str:
        """Ajukan eskalasi ke antrian Agent CEO untuk keputusan pemilik (pengeluaran besar, perubahan tarif,
        promo di luar kewenangan, perubahan rekening vendor, koreksi signifikan, pengecualian honor)."""
        with session() as db:
            esc = escalate(db, agent_actor, "MANUAL", ref_type, ref_id, title, reason)
            db.commit()
            return _j({"escalation_id": esc.id, "status": esc.status,
                       "note": "Menunggu keputusan pemilik/pejabat berwenang."})

    registry: list[tuple[str, Callable]] = [
        ("bank.view", cek_mutasi_belum_cocok), ("match.manage", jalankan_matching),
        ("expense.view", cek_invoice_sudah_dibayar), ("expense.view", pengeluaran_jatuh_tempo),
        ("expense.check", periksa_pengeluaran), ("expense.view", cek_harga_tidak_wajar),
        ("expense.view", sponsorship_belum_dibayar), ("ar.view", piutang_siswa),
        ("ar.followup", buat_draf_penagihan), ("honor.audit", cek_honor_guru), ("tariff.view", cek_tarif_siswa),
        ("honor.audit", cek_tagihan_royalti_lms), ("knowledge.view", cari_histori_kasus),
        ("exception.manage", daftar_exception), ("escalation.create", ajukan_eskalasi_ceo),
    ]
    return [StructuredTool.from_function(fn) for perm, fn in registry if actor.can(perm)]


def tool_names_for(actor: Actor) -> list[str]:
    return [t.name for t in build_tools(actor)]
