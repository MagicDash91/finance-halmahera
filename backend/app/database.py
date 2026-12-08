"""Finance database (SQLAlchemy 2.x). One SQLite file for the MVP; the schema is Postgres-ready.

Tables map to brief modules:
  A  bank_accounts, import_batches, bank_transactions, students, student_invoices, payment_allocations
  B/D expenses (incl. sponsorship), vendors
  C  price_history, budgets
  E  calendar_events, outbox_jobs
  G  teachers, honor_claims
  I  tariff_versions, promos
  §4 activity_log, knowledge_entries          §5 escalations, exceptions, users
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker

from .config import get_settings

settings = get_settings()
_kw = {"connect_args": {"check_same_thread": False}} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, **_kw)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def now() -> datetime:
    return datetime.utcnow()


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------- users / RBAC
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    # finance_staff | finance_supervisor | marketing | owner
    role: Mapped[str] = mapped_column(String(30))
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True, unique=True)  # WhatsApp 62xxx
    active: Mapped[bool] = mapped_column(default=True)


# ---------------------------------------------------------------- A. bank & student billing
class BankAccount(Base):
    __tablename__ = "bank_accounts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bank: Mapped[str] = mapped_column(String(30))
    account_no: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    outlet: Mapped[str | None] = mapped_column(String(40), nullable=True)


class ImportBatch(Base):
    __tablename__ = "import_batches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    filename: Mapped[str] = mapped_column(String(255))
    file_hash: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[str] = mapped_column(String(50))
    rows_total: Mapped[int] = mapped_column(Integer, default=0)
    rows_new: Mapped[int] = mapped_column(Integer, default=0)
    rows_duplicate: Mapped[int] = mapped_column(Integer, default=0)
    warnings: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"))
    batch_id: Mapped[int] = mapped_column(ForeignKey("import_batches.id"))
    txn_date: Mapped[str] = mapped_column(String(10))  # YYYY-MM-DD
    description: Mapped[str] = mapped_column(Text)
    amount: Mapped[int] = mapped_column(Integer)  # rupiah, always positive
    direction: Mapped[str] = mapped_column(String(2))  # CR (masuk) | DB (keluar)
    reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # sha256(account|date|amount|direction|normalized description|ref)#occurrence -> re-uploads never double-count
    fingerprint: Mapped[str] = mapped_column(String(80), unique=True)
    # UNMATCHED | PROPOSED | MATCHED | EXCEPTION | IGNORED
    status: Mapped[str] = mapped_column(String(20), default="UNMATCHED")
    allocated_amount: Mapped[int] = mapped_column(Integer, default=0)
    accurate_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    account: Mapped[BankAccount] = relationship()


class Student(Base):
    __tablename__ = "students"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    parent_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    family_code: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)  # siblings share
    outlet: Mapped[str] = mapped_column(String(40))
    program: Mapped[str] = mapped_column(String(60))
    promo_code: Mapped[str | None] = mapped_column(String(30), nullable=True)


class StudentInvoice(Base):
    __tablename__ = "student_invoices"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(40), unique=True)
    student_id: Mapped[int] = mapped_column(ForeignKey("students.id"))
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM
    description: Mapped[str] = mapped_column(String(200))
    amount: Mapped[int] = mapped_column(Integer)
    paid_amount: Mapped[int] = mapped_column(Integer, default=0)  # only CONFIRMED allocations count
    due_date: Mapped[str] = mapped_column(String(10))
    # BELUM_BAYAR | SEBAGIAN | LUNAS  (LUNAS only after a human confirms allocations)
    status: Mapped[str] = mapped_column(String(20), default="BELUM_BAYAR")
    followups: Mapped[list] = mapped_column(JSON, default=list)
    source: Mapped[str] = mapped_column(String(30), default="sheet")  # sheet | excel | manual

    student: Mapped[Student] = relationship()

    @property
    def outstanding(self) -> int:
        return max(self.amount - self.paid_amount, 0)


class PaymentAllocation(Base):
    __tablename__ = "payment_allocations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bank_txn_id: Mapped[int] = mapped_column(ForeignKey("bank_transactions.id"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("student_invoices.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    group_key: Mapped[str] = mapped_column(String(40))  # one proposal (may span several invoices)
    # EXACT | MULTI_INVOICE | PARTIAL | MANUAL
    match_type: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(default=0.0)
    reasons: Mapped[list] = mapped_column(JSON, default=list)
    # PROPOSED | CONFIRMED | REJECTED
    status: Mapped[str] = mapped_column(String(20), default="PROPOSED")
    proposed_by: Mapped[str] = mapped_column(String(50), default="agent")
    decided_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    bank_txn: Mapped[BankTransaction] = relationship()
    invoice: Mapped[StudentInvoice] = relationship()


# ---------------------------------------------------------------- B/C/D. payables, sponsorship, price control
class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    bank_account: Mapped[str | None] = mapped_column(String(60), nullable=True)
    npwp: Mapped[str | None] = mapped_column(String(30), nullable=True)


class Expense(Base):
    __tablename__ = "expenses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ref_id: Mapped[str] = mapped_column(String(30), unique=True)  # EXP-202612-0001 / SPN-... links everything
    # operasional | vendor | reimbursement | sponsorship | event | royalti | lms | fasilitas
    category: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"), nullable=True)
    invoice_no: Mapped[str | None] = mapped_column(String(60), nullable=True)
    item_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    spec: Mapped[str | None] = mapped_column(String(200), nullable=True)
    qty: Mapped[int] = mapped_column(Integer, default=1)
    unit_price: Mapped[int] = mapped_column(Integer, default=0)
    amount: Mapped[int] = mapped_column(Integer)
    outlet: Mapped[str | None] = mapped_column(String(40), nullable=True)
    invoice_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    due_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    pic: Mapped[str | None] = mapped_column(String(50), nullable=True)
    documents: Mapped[list] = mapped_column(JSON, default=list)  # names of attached proposal/invoice/nota
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)  # sponsorship objective
    # DIAJUKAN -> DIPERIKSA -> DISETUJUI -> DIJADWALKAN -> DIBAYAR -> TERVERIFIKASI  (+ DITOLAK, MENUNGGU_CEO)
    status: Mapped[str] = mapped_column(String(20), default="DIAJUKAN")
    submitted_by: Mapped[str] = mapped_column(String(50))
    approved_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scheduled_date: Mapped[str | None] = mapped_column(String(10), nullable=True)  # may differ from approval date
    paid_at: Mapped[str | None] = mapped_column(String(10), nullable=True)
    paid_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    payment_proof: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bank_txn_id: Mapped[int | None] = mapped_column(ForeignKey("bank_transactions.id"), nullable=True)
    check_result: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)

    vendor: Mapped[Vendor | None] = relationship()


class PriceHistory(Base):
    __tablename__ = "price_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    item_key: Mapped[str] = mapped_column(String(200), index=True)  # normalized item + spec
    item_name: Mapped[str] = mapped_column(String(120))
    spec: Mapped[str | None] = mapped_column(String(200), nullable=True)
    vendor_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit_price: Mapped[int] = mapped_column(Integer)
    date: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(60))  # expense ref / quotation / import


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("category", "outlet", "period"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(30))
    outlet: Mapped[str] = mapped_column(String(40), default="ALL")
    period: Mapped[str] = mapped_column(String(7))
    amount: Mapped[int] = mapped_column(Integer)


# ---------------------------------------------------------------- E. calendar + integration outbox
class CalendarEvent(Base):
    __tablename__ = "calendar_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    expense_id: Mapped[int] = mapped_column(ForeignKey("expenses.id"), unique=True)  # one event per transaction
    provider: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    title: Mapped[str] = mapped_column(String(255))
    due_date: Mapped[str] = mapped_column(String(10))
    description: Mapped[str] = mapped_column(Text, default="")
    reminders: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="SYNCED")  # SYNCED | CANCELLED | FAILED
    last_synced: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class OutboxJob(Base):
    """Every outbound integration call goes through here: retried, never lost, never doubled."""
    __tablename__ = "outbox_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(40))  # calendar.upsert | calendar.cancel | wa.notify
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="PENDING")  # PENDING | DONE | FAILED
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


# ---------------------------------------------------------------- G. teacher honor
class Teacher(Base):
    __tablename__ = "teachers"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    grade: Mapped[str] = mapped_column(String(10))
    join_date: Mapped[str] = mapped_column(String(10))
    outlet: Mapped[str] = mapped_column(String(40))


class HonorClaim(Base):
    __tablename__ = "honor_claims"
    __table_args__ = (UniqueConstraint("teacher_id", "period", "class_code", name="uq_honor_once"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    teacher_id: Mapped[int] = mapped_column(ForeignKey("teachers.id"))
    period: Mapped[str] = mapped_column(String(7))
    class_code: Mapped[str] = mapped_column(String(60))
    program: Mapped[str] = mapped_column(String(60))
    class_type: Mapped[str] = mapped_column(String(20))  # group | private
    students: Mapped[int] = mapped_column(Integer)
    sessions: Mapped[int] = mapped_column(Integer)
    substitute_for: Mapped[int | None] = mapped_column(ForeignKey("teachers.id"), nullable=True)
    claimed_amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="SUBMITTED")  # SUBMITTED | SESUAI | SELISIH
    check_result: Mapped[dict] = mapped_column(JSON, default=dict)

    teacher: Mapped[Teacher] = relationship(foreign_keys=[teacher_id])


# ---------------------------------------------------------------- I. master tariff & promo
class TariffVersion(Base):
    __tablename__ = "tariff_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # kursus | honor | royalti | lms | lms_honor | fasilitas
    kind: Mapped[str] = mapped_column(String(20), index=True)
    version: Mapped[str] = mapped_column(String(30))
    effective_from: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(255))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")  # DRAFT | APPROVED | REJECTED
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String(50))
    approved_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Promo(Base):
    __tablename__ = "promos"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(30), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    program: Mapped[str] = mapped_column(String(60), default="ALL")
    discount_type: Mapped[str] = mapped_column(String(10))  # pct | amount
    value: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[str] = mapped_column(String(10))
    valid_to: Mapped[str] = mapped_column(String(10))
    # DIAJUKAN -> DIPERIKSA -> MENUNGGU_CEO -> DISETUJUI | DITOLAK
    status: Mapped[str] = mapped_column(String(20), default="DIAJUKAN")
    submitted_by: Mapped[str] = mapped_column(String(50))
    reviewed_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(50), nullable=True)


# ---------------------------------------------------------------- §4/§5 governance
class ExceptionItem(Base):
    """Exception Queue: anything that needs a human look."""
    __tablename__ = "exceptions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # UNIDENTIFIED | AMBIGUOUS | OVERPAYMENT | DUPLICATE_TXN | DUPLICATE_INVOICE | ALREADY_PAID
    # PRICE_ANOMALY | OVER_BUDGET | INCOMPLETE_DOCS | HONOR_MISMATCH | TARIFF_MISMATCH | INTEGRATION_FAILED
    kind: Mapped[str] = mapped_column(String(30), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="medium")  # low | medium | high
    ref_type: Mapped[str] = mapped_column(String(30))
    ref_id: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="OPEN")  # OPEN | RESOLVED | DISMISSED
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Escalation(Base):
    """Agent CEO queue: the agent prepares the review; a human owner decides."""
    __tablename__ = "escalations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # EXPENSE_LARGE | PRICE_ANOMALY_MATERIAL | TARIFF_CHANGE | PROMO | VENDOR_ACCOUNT_CHANGE | CORRECTION | HONOR_EXCEPTION
    kind: Mapped[str] = mapped_column(String(30))
    ref_type: Mapped[str] = mapped_column(String(30))
    ref_id: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(255))
    reason: Mapped[str] = mapped_column(Text)
    review: Mapped[dict] = mapped_column(JSON, default=dict)  # Agent CEO brief: facts, risks, questions
    status: Mapped[str] = mapped_column(String(20), default="PENDING")  # PENDING | APPROVED | REJECTED
    created_by: Mapped[str] = mapped_column(String(50))
    decided_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ActivityLog(Base):
    """Append-only audit trail of everything staff and the agent do."""
    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    username: Mapped[str] = mapped_column(String(50), index=True)
    role: Mapped[str] = mapped_column(String(30))
    channel: Mapped[str] = mapped_column(String(20), default="web")  # web | whatsapp | agent | n8n | system
    action: Mapped[str] = mapped_column(String(60), index=True)
    ref_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    outcome: Mapped[str] = mapped_column(String(20), default="ok")  # ok | denied | error
    thread_id: Mapped[str | None] = mapped_column(String(60), nullable=True)


class KnowledgeEntry(Base):
    """Case History -> Validasi Finance -> Knowledge Base. Only VALIDATED entries are reused by the agent."""
    __tablename__ = "knowledge_entries"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    problem: Mapped[str] = mapped_column(Text)
    resolution: Mapped[str] = mapped_column(Text)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    source_exception_id: Mapped[int | None] = mapped_column(ForeignKey("exceptions.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="DRAFT")  # DRAFT | VALIDATED | REJECTED
    created_by: Mapped[str] = mapped_column(String(50))
    validated_by: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
