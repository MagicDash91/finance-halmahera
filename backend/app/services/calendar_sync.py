"""E. Google Calendar payment reminders through an outbox.

* One calendar event per expense (calendar_events.expense_id is UNIQUE; Google event id is deterministic),
  so syncing twice never creates a second event.
* Calls go through outbox_jobs: if Google is down the job stays PENDING/FAILED and is retried; the expense
  itself is never lost or duplicated (UAT: "Kegagalan integrasi tidak menyebabkan transaksi hilang...").
* Event text carries only what the brief allows: name, amount, due date, PIC, status, transaction ID.
  No bank account numbers. Calendar is a reminder, not proof of payment.

Providers: "local" (stored in DB, exportable as .ics - works with no Google account) or "google"
(service account with access to the dedicated HMS Finance calendar).
"""
import hashlib
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import CalendarEvent, Expense, OutboxJob
from ..governance import auto_resolve, flag
from ..util import rupiah

MAX_ATTEMPTS = 5


def _event_body(exp: Expense) -> dict:
    s = get_settings()
    when = exp.scheduled_date or exp.due_date
    paid = exp.status in ("DIBAYAR", "TERVERIFIKASI")
    title = f"{'[LUNAS] ' if paid else ''}Bayar: {exp.title} ({exp.ref_id})"
    desc = "\n".join([
        f"ID transaksi: {exp.ref_id}",
        f"Pengeluaran: {exp.title}",
        f"Nominal: {rupiah(exp.amount)}",
        f"Jatuh tempo: {exp.due_date or '-'}",
        f"Jadwal bayar: {exp.scheduled_date or '-'}",
        f"PIC: {exp.pic or '-'}",
        f"Status: {exp.status}",
        "",
        "Pengingat saja - BUKAN bukti pembayaran. Cek status terbaru di aplikasi Finance HMS.",
    ])
    return {"title": title, "date": when, "description": desc,
            "reminders": [] if paid else s.reminder_list}


def google_event_id(ref_id: str) -> str:
    # Google ids: base32hex chars (a-v, 0-9), 5-1024 long. Deterministic -> natural idempotency.
    return "hms" + hashlib.sha1(ref_id.encode()).hexdigest()


def _enqueue(db: Session, kind: str, exp: Expense) -> OutboxJob | None:
    body = _event_body(exp)
    if not body["date"]:
        return None
    version = hashlib.sha1(f"{kind}|{body}".encode()).hexdigest()[:16]
    key = f"{kind}:{exp.id}:{version}"
    job = db.query(OutboxJob).filter_by(idempotency_key=key).first()
    if job:
        return job  # identical change already queued/applied -> nothing new
    job = OutboxJob(kind=kind, idempotency_key=key, payload={"expense_id": exp.id, **body})
    db.add(job)
    db.flush()
    return job


def enqueue_upsert(db: Session, exp: Expense):
    return _enqueue(db, "calendar.upsert", exp)


def enqueue_cancel(db: Session, exp: Expense):
    if db.query(CalendarEvent).filter_by(expense_id=exp.id).first():
        return _enqueue(db, "calendar.cancel", exp)
    return None


# ------------------------------------------------------------------ providers
class LocalCalendar:
    name = "local"

    def upsert(self, ev: CalendarEvent, payload: dict) -> str:
        return ev.external_id or f"local-{payload['expense_id']}"

    def cancel(self, ev: CalendarEvent) -> None:
        pass


class GoogleCalendar:
    name = "google"

    def __init__(self):
        from google.oauth2 import service_account  # pip install google-api-python-client google-auth
        from googleapiclient.discovery import build

        s = get_settings()
        creds = service_account.Credentials.from_service_account_file(
            s.google_service_account_file, scopes=["https://www.googleapis.com/auth/calendar"])
        self.svc = build("calendar", "v3", credentials=creds, cache_discovery=False)
        self.cal = s.google_calendar_id

    def _body(self, payload: dict) -> dict:
        d = date.fromisoformat(payload["date"])
        return {
            "summary": payload["title"], "description": payload["description"],
            "start": {"date": d.isoformat()}, "end": {"date": (d + timedelta(days=1)).isoformat()},
            "reminders": {"useDefault": False, "overrides": [
                {"method": "popup", "minutes": n * 24 * 60 - 9 * 60} for n in payload["reminders"]]},  # 09:00 WIB
            "extendedProperties": {"private": {"hms_expense_id": str(payload["expense_id"])}},
        }

    def upsert(self, ev: CalendarEvent, payload: dict) -> str:
        from googleapiclient.errors import HttpError

        eid = ev.external_id or google_event_id(payload["ref_id"])
        body = self._body(payload)
        try:
            self.svc.events().update(calendarId=self.cal, eventId=eid, body=body).execute()
        except HttpError as e:
            if e.resp.status != 404:
                raise
            self.svc.events().insert(calendarId=self.cal, body={"id": eid, **body}).execute()
        return eid

    def cancel(self, ev: CalendarEvent) -> None:
        if ev.external_id:
            self.svc.events().delete(calendarId=self.cal, eventId=ev.external_id).execute()


def provider():
    return GoogleCalendar() if get_settings().calendar_provider == "google" else LocalCalendar()


# ------------------------------------------------------------------ worker
def process_outbox(db: Session, limit: int = 50, prov=None) -> dict:
    """Run pending calendar jobs. Safe to call repeatedly (n8n cron, startup, after each change)."""
    jobs = (db.query(OutboxJob).filter(OutboxJob.kind.like("calendar.%"),
                                       OutboxJob.status.in_(["PENDING", "FAILED"]),
                                       OutboxJob.attempts < MAX_ATTEMPTS)
            .order_by(OutboxJob.id).limit(limit).all())
    done = failed = 0
    if not jobs:
        return {"done": 0, "failed": 0}
    try:
        prov = prov or provider()
    except Exception as e:  # provider misconfigured: keep jobs, surface the problem
        for j in jobs:
            j.attempts += 1
            j.status, j.last_error = "FAILED", f"provider: {e}"
        flag(db, "INTEGRATION_FAILED", "integration", "calendar", f"Google Calendar tidak bisa dihubungi: {e}",
             severity="high")
        db.commit()
        return {"done": 0, "failed": len(jobs)}
    for j in jobs:
        p = dict(j.payload)
        exp = db.get(Expense, p["expense_id"])
        p["ref_id"] = exp.ref_id
        ev = db.query(CalendarEvent).filter_by(expense_id=p["expense_id"]).first()
        try:
            if j.kind == "calendar.upsert":
                if not ev:
                    ev = CalendarEvent(expense_id=p["expense_id"], provider=prov.name, title=p["title"],
                                       due_date=p["date"])
                    db.add(ev)
                ev.external_id = prov.upsert(ev, p)
                ev.title, ev.due_date, ev.description, ev.reminders = p["title"], p["date"], p["description"], p["reminders"]
                ev.status = "SYNCED"
            elif j.kind == "calendar.cancel" and ev:
                prov.cancel(ev)
                ev.status = "CANCELLED"
            if ev:
                ev.last_synced = datetime.utcnow()
                db.flush()  # later jobs for the same expense in this batch must see this row
            j.status, j.last_error = "DONE", None
            done += 1
        except Exception as e:  # noqa: BLE001 - any provider error must be retried, not lost
            j.status, j.last_error = "FAILED", str(e)[:500]
            failed += 1
            if ev:
                ev.status = "FAILED"
            if j.attempts + 1 >= MAX_ATTEMPTS:
                flag(db, "INTEGRATION_FAILED", "expense", exp.ref_id,
                     f"Sinkronisasi Calendar untuk {exp.ref_id} gagal {MAX_ATTEMPTS}x: {e}", severity="high")
        finally:
            j.attempts += 1
            j.updated_at = datetime.utcnow()
    if failed == 0:
        auto_resolve(db, "INTEGRATION_FAILED", "integration", "calendar", "Sinkronisasi pulih", "system")
    db.commit()
    return {"done": done, "failed": failed}


def to_ics(events: list[CalendarEvent]) -> str:
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Halmahera Music//Finance//ID", "CALSCALE:GREGORIAN"]
    for ev in events:
        if ev.status == "CANCELLED":
            continue
        d = date.fromisoformat(ev.due_date)
        lines += ["BEGIN:VEVENT", f"UID:{ev.external_id}@hms-finance", f"DTSTART;VALUE=DATE:{d:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}", f"SUMMARY:{ev.title}",
                  "DESCRIPTION:" + ev.description.replace("\n", "\\n")]
        for n in ev.reminders or []:
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"TRIGGER:-P{n}D", f"DESCRIPTION:H-{n} {ev.title}", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)
