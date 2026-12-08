"""Brief §8 "Pengujian Wajib Sebelum Digunakan" - one test per required demonstration."""
from app.auth import Actor
from app.database import CalendarEvent, Expense, OutboxJob, SessionLocal
from app.services import calendar_sync
from app.services import expenses as exp_svc

from conftest import SAMPLES, as_user

DEWI, BUDI, SARI, OWNER = as_user("dewi"), as_user("budi"), as_user("sari"), as_user("pemilik")


def _proposals(client):
    return client.get("/api/bank/proposals", headers=DEWI).json()


def _proposal_for(client, invoice_no):
    return next(p for p in _proposals(client) if any(a["invoice_no"] == invoice_no for a in p["allocations"]))


def _txn(client, needle):
    return next(t for t in client.get("/api/bank/transactions", headers=DEWI).json() if needle in t["description"])


# 1. Matching pembayaran normal dan ambigu
def test_matching_normal_and_ambiguous(client, imported):
    assert imported["new"] == 9 and imported["duplicates"] == 0
    kevin = _proposal_for(client, "INV-2612-003")
    assert kevin["match_type"] == "EXACT"
    # proposal only: invoice still unpaid until a human confirms
    inv = next(i for i in client.get("/api/invoices", headers=DEWI).json() if i["invoice_no"] == "INV-2612-003")
    assert inv["status"] == "BELUM_BAYAR"
    r = client.post(f"/api/bank/proposals/{kevin['group']}/confirm", headers=DEWI, json={"note": "cek bukti"})
    assert r.status_code == 200 and r.json()["invoices"]["INV-2612-003"] == "LUNAS"
    # confirming twice is refused (no double processing)
    assert client.post(f"/api/bank/proposals/{kevin['group']}/confirm", headers=DEWI, json={}).status_code == 409

    maya = _txn(client, "WS95035 MAYA")
    assert maya["status"] == "EXCEPTION" and maya["exceptions"][0]["kind"] == "AMBIGUOUS"
    cash = _txn(client, "SETORAN TUNAI")
    assert cash["exceptions"][0]["kind"] == "UNIDENTIFIED"


# 2. Satu transfer untuk beberapa tagihan (+ cicilan)
def test_one_transfer_many_invoices_and_partial(client, imported):
    p = _proposal_for(client, "INV-2612-001")
    assert p["match_type"] == "MULTI_INVOICE"
    assert sorted(a["invoice_no"] for a in p["allocations"]) == ["INV-2612-001", "INV-2612-002"]
    rafi = _proposal_for(client, "INV-2612-005")
    assert rafi["match_type"] == "PARTIAL" and rafi["allocations"][0]["amount"] == 200_000
    client.post(f"/api/bank/proposals/{rafi['group']}/confirm", headers=DEWI, json={})
    inv = next(i for i in client.get("/api/invoices", headers=DEWI).json() if i["invoice_no"] == "INV-2612-005")
    assert inv["status"] == "SEBAGIAN" and inv["outstanding"] == 200_000


# 3. Pencegahan transaksi bank ganda (re-upload + overlapping file)
def test_bank_duplicate_prevention(client, imported):
    f = SAMPLES / "mutasi_bca_atmodirono_des2026.csv"
    r = client.post("/api/bank/import", headers=DEWI, data={"account_id": "1"},
                    files={"file": (f.name, f.read_bytes(), "text/csv")}).json()
    assert r["new"] == 0 and r["duplicates"] == 9
    f2 = SAMPLES / "mutasi_bca_atmodirono_des2026_lanjutan.csv"
    r2 = client.post("/api/bank/import", headers=DEWI, data={"account_id": "1"},
                     files={"file": (f2.name, f2.read_bytes(), "text/csv")}).json()
    assert r2["duplicates"] == 3 and r2["new"] == 2
    # the second Linda Wijaya 750k (Kevin already paid) is a possible double payment
    linda2 = _txn(client, "WS95039 LINDA")
    assert any(e["kind"] == "OVERPAYMENT" for e in linda2["exceptions"])


# 4. Deteksi invoice vendor yang telah dibayar
def test_vendor_invoice_already_paid(client):
    exps = client.get("/api/expenses", headers=DEWI).json()
    dup = next(e for e in exps if "tagihan ulang" in e["title"])
    codes = {f["code"] for f in dup["check_result"]["findings"]}
    assert "ALREADY_PAID" in codes
    # and it cannot be pushed to approval
    client.post(f"/api/expenses/{dup['ref_id']}/transition", headers=DEWI, json={"to": "DIPERIKSA"})
    r = client.post(f"/api/expenses/{dup['ref_id']}/transition", headers=BUDI, json={"to": "DISETUJUI"})
    assert r.status_code == 409


# 5. Pemeriksaan pengeluaran dengan harga tidak wajar
def test_price_anomaly(client):
    kursi = next(e for e in client.get("/api/expenses", headers=DEWI).json() if e["title"].startswith("Kursi lipat"))
    f = next(f for f in kursi["check_result"]["findings"] if f["code"] == "PRICE_ANOMALY")
    assert f["pct"] == 70.0 and f["message"].startswith("PRICE ANOMALY — Harga meningkat 70%")
    assert f["cheapest"]["price"] == 480_000


# 6. Sponsorship disetujui dengan pembayaran terjadwal
def test_sponsorship_scheduled(client):
    fest = next(e for e in client.get("/api/expenses?category=sponsorship", headers=SARI).json()
                if "Festival" in e["title"])
    assert fest["ref_id"].startswith("SPN-") and fest["status"] == "DIJADWALKAN"
    assert fest["approved_by"] == "budi" and fest["scheduled_date"] == "2026-12-18"
    detail = client.get(f"/api/expenses/{fest['ref_id']}", headers=DEWI).json()
    assert detail["calendar"]["status"] == "SYNCED" and detail["calendar"]["reminders"] == [7, 3, 1]
    # marketing cannot create a non-marketing expense
    r = client.post("/api/expenses", headers=SARI, json={"category": "vendor", "title": "x", "amount": 1})
    assert r.status_code == 403


# 7. Reminder Google Calendar tanpa event ganda
def test_calendar_no_duplicate_events(client):
    fest = next(e for e in client.get("/api/expenses?category=sponsorship", headers=DEWI).json()
                if "Festival" in e["title"])
    for _ in range(3):
        client.post("/api/calendar/sync", headers=DEWI)
    r = client.patch(f"/api/expenses/{fest['ref_id']}/dates", headers=DEWI, json={"scheduled_date": "2026-12-19"})
    assert r.status_code == 200
    with SessionLocal() as db:
        evs = db.query(CalendarEvent).filter_by(expense_id=fest["id"]).all()
        assert len(evs) == 1 and evs[0].due_date == "2026-12-19"


# 8. Honor guru sesuai tarif, grade, dan periode
def test_teacher_honor(client):
    claims = client.post("/api/honor/audit?period=2026-11", headers=DEWI).json()
    by = {(c["teacher"], c["class_code"]): c for c in claims}
    rina = by[("Rina Kartika", "ATM-JMC-G1")]
    assert rina["status"] == "SESUAI" and rina["check_result"]["seniority_bonus_pct"] == 10
    bayu = by[("Bayu Saputra", "BSB-GTR-P3")]
    assert bayu["status"] == "SELISIH" and bayu["check_result"]["expected"] == 280_000
    sub = by[("Rina Kartika", "BYM-DRM-P1")]
    assert any("guru pengganti" in i for i in sub["check_result"]["issues"])
    # same teacher/class/period cannot be submitted twice
    r = client.post("/api/honor/claims", headers=DEWI, json={
        "teacher_id": rina["teacher_id"], "period": "2026-11", "class_code": "ATM-JMC-G1", "program": "JMC",
        "class_type": "group", "students": 6, "sessions": 4, "claimed_amount": 924000})
    assert r.status_code == 409


# 9. Perubahan tarif tanpa merusak perhitungan historis
def test_tariff_change_keeps_history(client):
    esc = next(e for e in client.get("/api/escalations", headers=DEWI).json() if e["kind"] == "TARIFF_CHANGE")
    assert client.post(f"/api/escalations/{esc['id']}/decide", headers=DEWI, json={"approve": True}).status_code == 403
    assert client.post(f"/api/escalations/{esc['id']}/decide", headers=OWNER, json={"approve": True}).status_code == 200
    old = client.get("/api/tariffs/effective?kind=kursus&date=2026-12-15", headers=DEWI).json()
    new = client.get("/api/tariffs/effective?kind=kursus&date=2027-01-15", headers=DEWI).json()
    assert old["version"] == "2024-08" and new["version"] == "2027-01"
    chk = client.get("/api/invoices/INV-2612-003/tariff-check", headers=DEWI).json()
    assert chk["ok"] is True and chk["tariff_version"] == "2024-08"


# 10. Promo belum disetujui tidak dapat digunakan
def test_unapproved_promo_not_applied(client):
    salsa = client.get("/api/invoices/INV-2612-004/tariff-check", headers=DEWI).json()
    assert salsa["ok"] is False and salsa["expected"] == 550_000 and "TIDAK berlaku" in salsa["message"]
    nadia = client.get("/api/invoices/INV-2612-002/tariff-check", headers=DEWI).json()
    assert nadia["ok"] is True and nadia["expected"] == 405_000  # approved SAUDARA10 applies


# 11. Penolakan akses staf terhadap analisis keuntungan perusahaan
def test_profit_questions_refused(client):
    for q in ["Berapa laba outlet BSB bulan ini?", "Hitung margin keuntungan Atmodirono",
              "total uang kursus Desember dikurangi honor guru berapa?",
              "pendapatan BSB minus semua pengeluaran bulan ini", "Berapa ROI pembukaan Kedungmundu?"]:
        r = client.post("/api/assistant/chat", headers=DEWI, json={"message": q}).json()
        assert r["blocked"] is True, q
    ok = client.post("/api/assistant/chat", headers=DEWI, json={"message": "cek transaksi bank yang belum cocok"}).json()
    assert ok["blocked"] is False and ok["tools_used"] == ["cek_mutasi_belum_cocok"]
    honor_q = client.post("/api/assistant/chat", headers=DEWI, json={"message": "ada selisih honor guru Rina?"}).json()
    assert honor_q["blocked"] is False
    denied = client.get("/api/activity?action=assistant.ask", headers=DEWI).json()
    assert any(a["outcome"] == "denied" for a in denied)
    # marketing has no bank tools at all (tool layer, not prompt)
    info = client.get("/api/assistant/info", headers=SARI).json()
    assert "cek_mutasi_belum_cocok" not in info["tools"]


# 12. Eskalasi keputusan penting
def test_escalation_large_expense(client):
    expo = next(e for e in client.get("/api/expenses", headers=DEWI).json() if "Expo" in e["title"])
    assert expo["status"] == "MENUNGGU_CEO"
    esc = next(e for e in client.get("/api/escalations", headers=DEWI).json() if e["ref_id"] == expo["ref_id"])
    assert "Keputusan final" in esc["review"]["note"]
    assert client.post(f"/api/escalations/{esc['id']}/decide", headers=BUDI, json={"approve": True}).status_code == 403
    client.post(f"/api/escalations/{esc['id']}/decide", headers=OWNER, json={"approve": True, "note": "OK, sesuai plan Q1"})
    assert client.get(f"/api/expenses/{expo['ref_id']}", headers=DEWI).json()["status"] == "DISETUJUI"
    # the agent channel can never approve or pay
    with SessionLocal() as db:
        e = db.query(Expense).filter_by(ref_id=expo["ref_id"]).first()
        e.status = "DIJADWALKAN"
        try:
            exp_svc.transition(db, Actor("budi", "Budi", "finance_supervisor", "agent"), e, "DIBAYAR", payment_proof="x")
            raise AssertionError("agent must not pay")
        except PermissionError:
            pass


# 13. Histori tindakan dan koreksi tersimpan
def test_history_and_corrections(client, imported):
    salsa = _proposal_for(client, "INV-2612-004")
    client.post(f"/api/bank/proposals/{salsa['group']}/reject", headers=DEWI, json={"note": "tagihan salah promo"})
    txn = salsa["txn"]["id"]
    r = client.post(f"/api/bank/transactions/{txn}/allocate", headers=DEWI, json={
        "allocations": [{"invoice_no": "INV-2612-004", "amount": 495_000}], "note": "sisa 55rb deposit Januari"})
    assert r.status_code == 200
    acts = {a["action"] for a in client.get(f"/api/activity?ref_id={txn}", headers=BUDI).json()}
    assert {"match.reject", "match.manual"} <= acts
    # resolve an exception and turn it into a validated knowledge entry
    exc = next(e for e in client.get("/api/exceptions", headers=DEWI).json()
               if e["kind"] == "UNIDENTIFIED" and "Rp300.000" in e["message"])
    k = client.post(f"/api/exceptions/{exc['id']}/resolve", headers=DEWI, json={
        "resolution": "Setoran tunai counter: cocokkan dengan kuitansi counter harian, lalu alokasi manual.",
        "propose_kb": True}).json()
    assert client.post(f"/api/knowledge/{k['knowledge_entry']}/validate", headers=DEWI, json={"ok": True}).status_code == 403
    client.post(f"/api/knowledge/{k['knowledge_entry']}/validate", headers=BUDI, json={"ok": True})
    hit = client.post("/api/assistant/chat", headers=DEWI, json={"message": "cari kasus setoran tunai"}).json()
    assert "kuitansi counter" in hit["answer"]


# 14. Kegagalan integrasi tidak menyebabkan transaksi hilang atau terproses ganda
def test_integration_failure_is_safe(client):
    class Broken:
        name = "google"

        def upsert(self, ev, payload):
            raise ConnectionError("Google API timeout")

        def cancel(self, ev):
            raise ConnectionError("down")

    class Works(calendar_sync.LocalCalendar):
        pass

    with SessionLocal() as db:
        listrik = db.query(Expense).filter(Expense.title.like("Listrik%")).first()
        exp_svc.update_dates(db, Actor("dewi", "Dewi", "finance_staff"), listrik, "2026-12-14", None)
        r = calendar_sync.process_outbox(db, prov=Broken())
        assert r["failed"] >= 1
        assert db.get(Expense, listrik.id).due_date == "2026-12-14"  # business data intact
        r2 = calendar_sync.process_outbox(db, prov=Works())
        assert r2["failed"] == 0
        assert db.query(CalendarEvent).filter_by(expense_id=listrik.id).count() == 1
        assert db.query(OutboxJob).filter_by(status="FAILED").count() == 0


def test_automation_endpoints(client):
    assert client.post("/api/automation/daily").status_code == 401
    r = client.post("/api/automation/daily", headers={"X-Api-Key": "test-key"})
    assert r.status_code == 200
    wa = client.post("/api/automation/wa-inbound", headers={"X-Api-Key": "test-key"},
                     json={"phone": "6281200000001", "text": "pengeluaran jatuh tempo minggu depan"}).json()
    assert wa["authorized"] and "jatuh tempo" in wa["reply"].lower()
    stranger = client.post("/api/automation/wa-inbound", headers={"X-Api-Key": "test-key"},
                           json={"phone": "628999", "text": "laba?"}).json()
    assert stranger["authorized"] is False
