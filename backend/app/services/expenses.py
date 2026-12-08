"""B/C/D. Accounts payable, sponsorship/marketing spend, and expense control (anomaly detection).

Status flow (brief): DIAJUKAN -> DIPERIKSA -> DISETUJUI -> DIJADWALKAN -> DIBAYAR -> TERVERIFIKASI
  + MENUNGGU_CEO (escalated, owner decides) and DITOLAK.
Approval date and payment date are separate fields. The agent never pays: DIBAYAR can only be set by a
human with 'expense.pay', through the web channel, after a pre-payment re-check.
"""
import statistics
from datetime import date, datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..auth import Actor
from ..config import get_settings
from ..database import BankTransaction, Budget, Expense, PriceHistory, Vendor
from ..governance import auto_resolve, escalate, flag, log
from ..util import norm, rupiah, today
from . import calendar_sync

FLOW = ["DIAJUKAN", "DIPERIKSA", "DISETUJUI", "DIJADWALKAN", "DIBAYAR", "TERVERIFIKASI"]
TRANSITIONS: dict[str, dict[str, str]] = {
    # from -> {to: permission}
    "DIAJUKAN": {"DIPERIKSA": "expense.check", "DITOLAK": "expense.check"},
    "DIPERIKSA": {"DISETUJUI": "expense.approve", "DITOLAK": "expense.approve"},
    "MENUNGGU_CEO": {},  # only via escalation decision
    "DISETUJUI": {"DIJADWALKAN": "expense.schedule", "DITOLAK": "expense.approve"},
    "DIJADWALKAN": {"DIBAYAR": "expense.pay", "DISETUJUI": "expense.schedule"},
    "DIBAYAR": {"TERVERIFIKASI": "expense.verify"},
}
REQUIRED_DOCS = {
    "sponsorship": ["proposal"], "event": ["proposal"], "vendor": ["invoice"], "reimbursement": ["nota"],
    "operasional": ["nota"], "royalti": ["invoice"], "lms": ["invoice"], "fasilitas": ["invoice"],
}
OPEN_STATES = {"DIAJUKAN", "DIPERIKSA", "MENUNGGU_CEO", "DISETUJUI", "DIJADWALKAN"}
PAID_STATES = {"DIBAYAR", "TERVERIFIKASI"}


def item_key(item_name: str | None, spec: str | None) -> str:
    return f"{norm(item_name)}|{norm(spec)}"


def next_ref(db: Session, category: str) -> str:
    prefix = "SPN" if category in ("sponsorship", "event") else "EXP"
    ym = today().strftime("%Y%m")
    n = db.query(func.count(Expense.id)).filter(Expense.ref_id.like(f"{prefix}-{ym}-%")).scalar() or 0
    return f"{prefix}-{ym}-{n + 1:04d}"


# ------------------------------------------------------------------ checks
def check_expense(db: Session, exp: Expense, vendor_bank_account: str | None = None) -> dict:
    s = get_settings()
    findings: list[dict] = []

    def add(code, severity, message, **extra):
        findings.append({"code": code, "severity": severity, "message": message, **extra})

    # completeness
    docs = {norm(d).split(" ")[0] for d in (exp.documents or [])}
    missing = [d for d in REQUIRED_DOCS.get(exp.category, []) if d not in docs]
    if missing:
        add("INCOMPLETE_DOCS", "medium", f"Dokumen belum lengkap: {', '.join(missing)}.")
    if not exp.due_date and exp.category not in ("reimbursement",):
        add("INCOMPLETE_DOCS", "low", "Tanggal jatuh tempo belum diisi.")
    if exp.category in ("sponsorship", "event") and not exp.purpose:
        add("INCOMPLETE_DOCS", "medium", "Tujuan/target sponsorship belum dijelaskan.")

    # duplicates / already paid (same vendor + same invoice number, or same vendor+amount within 14 days)
    others = db.query(Expense).filter(Expense.id != exp.id, Expense.status != "DITOLAK")
    if exp.vendor_id:
        others = others.filter(Expense.vendor_id == exp.vendor_id)
    for o in others.all():
        same_inv = exp.invoice_no and o.invoice_no and norm(o.invoice_no).replace(" ", "") == norm(exp.invoice_no).replace(" ", "")
        near = (o.amount == exp.amount and exp.vendor_id and o.invoice_date and exp.invoice_date and
                abs((date.fromisoformat(o.invoice_date) - date.fromisoformat(exp.invoice_date)).days) <= 14)
        same_title = (exp.category in ("sponsorship", "event") and norm(o.title) == norm(exp.title)
                      and o.amount == exp.amount)
        if same_inv or near or same_title:
            if o.status in PAID_STATES:
                add("ALREADY_PAID", "high", f"Tagihan serupa {o.ref_id} SUDAH DIBAYAR pada {o.paid_at}. "
                    "Jangan dibayar lagi sebelum diverifikasi.", other=o.ref_id)
            else:
                add("DUPLICATE_INVOICE", "high" if same_inv else "medium",
                    f"Kemungkinan duplikat dengan {o.ref_id} ({o.status}, {rupiah(o.amount)}).", other=o.ref_id)

    # price anomaly vs history + other vendors' prices
    if exp.item_name and exp.unit_price:
        hist = (db.query(PriceHistory).filter(PriceHistory.item_key == item_key(exp.item_name, exp.spec),
                                              PriceHistory.source != exp.ref_id)
                .order_by(PriceHistory.date.desc()).all())
        if hist:
            last = hist[0]
            med = statistics.median(h.unit_price for h in hist[:10])
            pct = (exp.unit_price - last.unit_price) / last.unit_price * 100
            cheapest = min(hist, key=lambda h: h.unit_price)
            if pct >= s.price_anomaly_pct:
                add("PRICE_ANOMALY", "high" if pct >= s.material_anomaly_pct else "medium",
                    f"PRICE ANOMALY — Harga meningkat {pct:.0f}% (sebelumnya {rupiah(last.unit_price)} pada "
                    f"{last.date} dari {last.vendor_name or '-'}, median {rupiah(med)}). Perlu verifikasi "
                    "spesifikasi, vendor, pajak, ongkos kirim, dan alasan kenaikan.",
                    pct=round(pct, 1), previous=last.unit_price, median=med,
                    cheapest={"vendor": cheapest.vendor_name, "price": cheapest.unit_price, "date": cheapest.date})
        else:
            add("NO_PRICE_HISTORY", "low", "Belum ada histori harga untuk barang/jasa ini; harga disetujui akan "
                "menjadi acuan berikutnya. Pertimbangkan minta pembanding dari vendor lain.")

    # budget
    period = (exp.due_date or exp.invoice_date or today().isoformat())[:7]
    budget = (db.query(Budget).filter(Budget.category == exp.category, Budget.period == period,
                                      Budget.outlet.in_([exp.outlet or "ALL", "ALL"]))
              .order_by(Budget.outlet.desc()).first())
    if budget:
        used = (db.query(func.coalesce(func.sum(Expense.amount), 0))
                .filter(Expense.id != exp.id, Expense.category == exp.category,
                        Expense.status.in_(["DISETUJUI", "DIJADWALKAN", "DIBAYAR", "TERVERIFIKASI", "MENUNGGU_CEO"]),
                        func.substr(func.coalesce(Expense.due_date, Expense.invoice_date), 1, 7) == period)
                .scalar()) or 0
        if used + exp.amount > budget.amount:
            add("OVER_BUDGET", "medium", f"Melebihi anggaran {exp.category} {period}: terpakai {rupiah(used)} + "
                f"pengajuan {rupiah(exp.amount)} > anggaran {rupiah(budget.amount)}.",
                budget=budget.amount, used=used)
    # vendor bank account change -> always escalated
    if vendor_bank_account and exp.vendor and exp.vendor.bank_account and \
            norm(vendor_bank_account) != norm(exp.vendor.bank_account):
        add("VENDOR_ACCOUNT_CHANGE", "high", f"Rekening vendor berubah dari {exp.vendor.bank_account} ke "
            f"{vendor_bank_account}. Wajib konfirmasi langsung ke vendor & persetujuan pemilik.",
            new_account=vendor_bank_account)
    if exp.amount >= s.escalation_amount:
        add("LARGE_AMOUNT", "info", f"Nominal ≥ {rupiah(s.escalation_amount)}: persetujuan melalui Agent CEO.")

    blocking = [f for f in findings if f["severity"] == "high"]
    return {"checked_at": datetime.utcnow().isoformat(timespec="seconds"), "findings": findings,
            "blocking": bool(blocking), "summary": "OK" if not findings else
            f"{len(findings)} catatan ({len(blocking)} tinggi)"}


_FLAG_KINDS = {"DUPLICATE_INVOICE", "ALREADY_PAID", "PRICE_ANOMALY", "OVER_BUDGET", "INCOMPLETE_DOCS",
               "VENDOR_ACCOUNT_CHANGE"}


def _sync_flags(db: Session, exp: Expense, actor: Actor) -> None:
    current = {f["code"] for f in exp.check_result.get("findings", [])}
    for f in exp.check_result.get("findings", []):
        if f["code"] in _FLAG_KINDS:
            flag(db, f["code"], "expense", exp.ref_id, f"{exp.ref_id} {exp.title}: {f['message']}",
                 severity="high" if f["severity"] == "high" else "medium", details=f)
    for kind in _FLAG_KINDS - current:
        auto_resolve(db, kind, "expense", exp.ref_id, "Tidak muncul lagi pada pemeriksaan ulang", actor.username)


def run_check(db: Session, actor: Actor, exp: Expense, vendor_bank_account: str | None = None) -> dict:
    exp.check_result = check_expense(db, exp, vendor_bank_account)
    _sync_flags(db, exp, actor)
    log(db, actor, "expense.check", "expense", exp.ref_id, {"summary": exp.check_result["summary"]})
    return exp.check_result


# ------------------------------------------------------------------ lifecycle
def create_expense(db: Session, actor: Actor, data: dict) -> Expense:
    vendor = None
    if data.get("vendor_name"):
        vendor = db.query(Vendor).filter(func.lower(Vendor.name) == data["vendor_name"].strip().lower()).first()
        if not vendor:
            vendor = Vendor(name=data["vendor_name"].strip(), bank_account=data.get("vendor_bank_account"))
            db.add(vendor)
            db.flush()
    qty = int(data.get("qty") or 1)
    unit = int(data.get("unit_price") or 0)
    amount = int(data.get("amount") or qty * unit)
    exp = Expense(ref_id=next_ref(db, data["category"]), category=data["category"], title=data["title"],
                  vendor_id=vendor.id if vendor else None, invoice_no=data.get("invoice_no"),
                  item_name=data.get("item_name"), spec=data.get("spec"), qty=qty, unit_price=unit or amount,
                  amount=amount, outlet=data.get("outlet"), invoice_date=data.get("invoice_date"),
                  due_date=data.get("due_date"), pic=data.get("pic") or actor.username,
                  documents=data.get("documents") or [], purpose=data.get("purpose"),
                  submitted_by=actor.username)
    exp.vendor = vendor
    db.add(exp)
    db.flush()
    log(db, actor, "expense.create", "expense", exp.ref_id, {"title": exp.title, "amount": amount,
                                                              "category": exp.category})
    run_check(db, actor, exp, data.get("vendor_bank_account"))
    db.commit()
    return exp


def _needs_ceo(exp: Expense) -> list[str]:
    s = get_settings()
    why = []
    if exp.amount >= s.escalation_amount:
        why.append(f"nominal {rupiah(exp.amount)} ≥ batas kewenangan {rupiah(s.escalation_amount)}")
    for f in exp.check_result.get("findings", []):
        if f["code"] == "PRICE_ANOMALY" and f.get("pct", 0) >= s.material_anomaly_pct:
            why.append(f"anomali harga material (+{f['pct']}%)")
        if f["code"] == "VENDOR_ACCOUNT_CHANGE":
            why.append("perubahan rekening vendor")
    return why


def ceo_review(exp: Expense) -> dict:
    """The 'Agent CEO' brief: facts + risks + questions for the human decision maker (no decision)."""
    return {
        "ref": exp.ref_id, "title": exp.title, "category": exp.category, "amount": exp.amount,
        "vendor": exp.vendor.name if exp.vendor else None, "due_date": exp.due_date, "submitted_by": exp.submitted_by,
        "findings": exp.check_result.get("findings", []),
        "questions": ["Apakah pengeluaran ini sesuai rencana/anggaran?",
                      "Apakah vendor & harga sudah dibandingkan?",
                      "Apakah jadwal pembayaran sesuai arus kas?"],
        "note": "Agent hanya menyiapkan ringkasan. Keputusan final oleh pemilik/pejabat berwenang.",
    }


def transition(db: Session, actor: Actor, exp: Expense, to: str, note: str | None = None, **kw) -> Expense:
    allowed = TRANSITIONS.get(exp.status, {})
    if to not in allowed:
        raise ValueError(f"Status {exp.status} tidak bisa diubah ke {to}.")
    if not actor.can(allowed[to]):
        log(db, actor, f"expense.{to.lower()}", "expense", exp.ref_id, {"reason": "permission"}, outcome="denied")
        db.commit()
        raise PermissionError(f"Peran '{actor.role}' tidak berwenang mengubah ke {to} (butuh {allowed[to]}).")
    if actor.channel in ("agent", "whatsapp") and to in ("DISETUJUI", "DIBAYAR"):
        raise PermissionError("Persetujuan dan pembayaran hanya bisa dilakukan manusia melalui aplikasi, bukan oleh agent.")
    frm = exp.status

    if to == "DIPERIKSA":
        run_check(db, actor, exp)
        exp.status = to
    elif to == "DISETUJUI":
        run_check(db, actor, exp)
        if exp.check_result["blocking"] and actor.role != "owner":
            raise ValueError("Ada temuan tingkat tinggi (duplikat/sudah dibayar/anomali). Selesaikan dulu atau "
                             "eskalasikan ke pemilik.")
        why = _needs_ceo(exp)
        if why and actor.role != "owner":
            exp.status = "MENUNGGU_CEO"
            escalate(db, actor, "EXPENSE_APPROVAL", "expense", exp.ref_id, f"Persetujuan {exp.ref_id}: {exp.title}",
                     "; ".join(why), ceo_review(exp))
            log(db, actor, "expense.escalate", "expense", exp.ref_id, {"why": why})
            db.commit()
            return exp
        _approve(db, actor, exp)
    elif to == "DIJADWALKAN":
        sched = kw.get("scheduled_date") or exp.due_date
        if not sched:
            raise ValueError("Tanggal jadwal pembayaran wajib diisi.")
        exp.scheduled_date = sched
        exp.status = to
        calendar_sync.enqueue_upsert(db, exp)
    elif to == "DIBAYAR":
        # pre-payment re-check: never pay twice
        run_check(db, actor, exp)
        if any(f["code"] in ("ALREADY_PAID", "DUPLICATE_INVOICE") and f["severity"] == "high"
               for f in exp.check_result["findings"]):
            raise ValueError("Pemeriksaan ulang sebelum bayar menemukan tagihan yang sama sudah dibayar/diajukan. "
                             "Pembayaran diblokir.")
        if not kw.get("payment_proof"):
            raise ValueError("Bukti pembayaran (nama file/nomor referensi transfer) wajib diisi.")
        exp.paid_at = kw.get("paid_at") or today().isoformat()
        exp.paid_by = actor.username
        exp.payment_proof = kw["payment_proof"]
        exp.status = to
        calendar_sync.enqueue_upsert(db, exp)
    elif to == "TERVERIFIKASI":
        txn_id = kw.get("bank_txn_id")
        txn = db.get(BankTransaction, txn_id) if txn_id else None
        if not txn or txn.direction != "DB" or txn.amount != exp.amount:
            raise ValueError("Pilih mutasi keluar (DB) dengan nominal yang sama untuk verifikasi.")
        if db.query(Expense).filter(Expense.bank_txn_id == txn.id, Expense.id != exp.id).first():
            raise ValueError("Mutasi ini sudah dipakai untuk memverifikasi pengeluaran lain.")
        exp.bank_txn_id = txn.id
        txn.status = "MATCHED"
        txn.allocated_amount = txn.amount
        exp.status = to
    elif to == "DITOLAK":
        exp.status = to
        calendar_sync.enqueue_cancel(db, exp)
    else:
        exp.status = to
    log(db, actor, "expense.transition", "expense", exp.ref_id, {"from": frm, "to": exp.status, "note": note})
    db.commit()
    return exp


def _approve(db: Session, actor: Actor, exp: Expense) -> None:
    exp.status = "DISETUJUI"
    exp.approved_by, exp.approved_at = actor.username, datetime.utcnow()
    if exp.item_name and exp.unit_price:
        db.add(PriceHistory(item_key=item_key(exp.item_name, exp.spec), item_name=exp.item_name, spec=exp.spec,
                            vendor_name=exp.vendor.name if exp.vendor else None, unit_price=exp.unit_price,
                            date=(exp.invoice_date or today().isoformat()), source=exp.ref_id))
    for f in exp.check_result.get("findings", []):
        if f["code"] == "VENDOR_ACCOUNT_CHANGE" and exp.vendor:
            exp.vendor.bank_account = f["new_account"]
    if exp.due_date:
        calendar_sync.enqueue_upsert(db, exp)


def decide_escalated(db: Session, actor: Actor, exp: Expense, approve: bool) -> None:
    """Called when the owner decides an EXPENSE_APPROVAL escalation."""
    if exp.status != "MENUNGGU_CEO":
        return
    if approve:
        _approve(db, actor, exp)
    else:
        exp.status = "DITOLAK"
    log(db, actor, "expense.transition", "expense", exp.ref_id, {"from": "MENUNGGU_CEO", "to": exp.status})


def update_dates(db: Session, actor: Actor, exp: Expense, due_date: str | None, scheduled_date: str | None) -> Expense:
    if exp.status in PAID_STATES:
        raise ValueError("Pengeluaran yang sudah dibayar tidak bisa diubah jadwalnya.")
    before = {"due_date": exp.due_date, "scheduled_date": exp.scheduled_date}
    if due_date:
        exp.due_date = due_date
    if scheduled_date:
        exp.scheduled_date = scheduled_date
    log(db, actor, "expense.reschedule", "expense", exp.ref_id, {"before": before, "after": {
        "due_date": exp.due_date, "scheduled_date": exp.scheduled_date}})
    if exp.status in ("DISETUJUI", "DIJADWALKAN"):
        calendar_sync.enqueue_upsert(db, exp)
    db.commit()
    return exp


def upcoming(db: Session, days: int = 7) -> dict:
    t = today()
    horizon = (t + timedelta(days=days)).isoformat()
    rows = (db.query(Expense).filter(Expense.status.in_(["DISETUJUI", "DIJADWALKAN", "MENUNGGU_CEO"]),
                                     Expense.due_date.isnot(None)).order_by(Expense.due_date).all())
    return {"overdue": [e for e in rows if e.due_date < t.isoformat()],
            "upcoming": [e for e in rows if t.isoformat() <= e.due_date <= horizon]}


def verification_candidates(db: Session, exp: Expense) -> list[BankTransaction]:
    q = db.query(BankTransaction).filter(BankTransaction.direction == "DB", BankTransaction.amount == exp.amount,
                                         BankTransaction.status == "UNMATCHED")
    if exp.paid_at:
        q = q.filter(BankTransaction.txn_date >= (date.fromisoformat(exp.paid_at) - timedelta(days=3)).isoformat())
    return q.order_by(BankTransaction.txn_date).limit(10).all()
