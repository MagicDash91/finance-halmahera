"""Synthetic demo data (fictional people & numbers). Runs once on an empty database.

!! Tariff/honor/royalty figures are PLACEHOLDERS for the demo. Replace them with the official
   "Tabel Uang Kursus & Honor Guru Yamaha Daerah (Agustus 2024)" and the Yamaha royalty document
   (Agustus 2022) through Master Tarif once the owner provides them.
"""
from sqlalchemy.orm import Session

from .auth import Actor
from .database import (BankAccount, Budget, HonorClaim, PriceHistory, Promo, Student, StudentInvoice,
                       TariffVersion, Teacher, User, Vendor)
from .services import expenses as exp_svc
from .services import honor as honor_svc
from .services import tariffs as tariff_svc

PLACEHOLDER = "CONTOH/PLACEHOLDER - ganti dengan dokumen resmi"


def seed(db: Session) -> None:
    if db.query(User).count():
        return
    db.add_all([
        User(username="dewi", name="Dewi (Staf Finance)", role="finance_staff", phone="6281200000001"),
        User(username="budi", name="Budi (Supervisor Finance)", role="finance_supervisor", phone="6281200000002"),
        User(username="sari", name="Sari (Marketing)", role="marketing", phone="6281200000003"),
        User(username="pemilik", name="Pemilik HMS", role="owner", phone="6281200000009"),
    ])
    db.add_all([
        BankAccount(bank="BCA", account_no="0123456789", name="HMS Atmodirono (penerimaan)", outlet="Atmodirono"),
        BankAccount(bank="BCA", account_no="0123456790", name="HMS BSB (penerimaan)", outlet="BSB"),
        BankAccount(bank="Mandiri", account_no="1350000123456", name="HMS Operasional", outlet=None),
    ])

    # ---------------- master tarif (versioned)
    db.add_all([
        TariffVersion(kind="kursus", version="2024-08", effective_from="2024-08-01", status="APPROVED",
                      source=f"Tabel Uang Kursus Yamaha Daerah Agustus 2024 ({PLACEHOLDER})", created_by="pemilik",
                      approved_by="pemilik",
                      payload={"programs": {"JMC": 450_000, "Piano Private": 750_000, "Electone": 550_000,
                                            "Guitar": 400_000, "Drum": 500_000}}),
        TariffVersion(kind="honor", version="2024-08", effective_from="2024-08-01", status="APPROVED",
                      source=f"Tabel Honor Guru Yamaha Daerah Agustus 2024 ({PLACEHOLDER})", created_by="pemilik",
                      approved_by="pemilik",
                      payload={"rates": {
                          "JMC": {"A": {"group": 35_000}, "B": {"group": 30_000}},
                          "Piano Private": {"A": {"private": 90_000}, "B": {"private": 80_000}},
                          "Electone": {"A": {"private": 85_000}, "B": {"private": 75_000}},
                          "Guitar": {"A": {"private": 80_000}, "B": {"private": 70_000}},
                          "Drum": {"A": {"private": 80_000}, "B": {"private": 70_000}}},
                          "seniority": [{"min_years": 0, "bonus_pct": 0}, {"min_years": 3, "bonus_pct": 5},
                                        {"min_years": 5, "bonus_pct": 10}]}),
        TariffVersion(kind="royalti", version="2022-08", effective_from="2022-08-01", status="APPROVED",
                      source=f"Dokumen royalti Yamaha Agustus 2022 ({PLACEHOLDER})", created_by="pemilik",
                      approved_by="pemilik", payload={"per_unit": 25_000, "basis": "per siswa aktif per bulan"}),
    ])
    db.flush()
    supervisor = Actor("budi", "Budi", "finance_supervisor", "system")
    tariff_svc.propose(db, supervisor, "kursus", "2027-01", "2027-01-01",
                       f"Usulan kenaikan tarif 2027 ({PLACEHOLDER})",
                       {"programs": {"JMC": 480_000, "Piano Private": 800_000, "Electone": 590_000,
                                     "Guitar": 430_000, "Drum": 540_000}},
                       "Belum berlaku sampai disetujui pemilik. Tagihan 2026 tetap memakai versi 2024-08.")

    db.add_all([
        Promo(code="SAUDARA10", name="Diskon 10% kakak-adik JMC", program="JMC", discount_type="pct", value=10,
              valid_from="2026-01-01", valid_to="2026-12-31", status="DISETUJUI", submitted_by="sari",
              reviewed_by="budi", approved_by="pemilik"),
        Promo(code="XMAS10", name="Promo Natal 10%", program="ALL", discount_type="pct", value=10,
              valid_from="2026-12-01", valid_to="2026-12-31", status="DIAJUKAN", submitted_by="sari"),
    ])

    # ---------------- students & invoices (December 2026, due 10th)
    students = [
        ("HMS-ATM-001", "Andi Pratama", "Hendra Pratama", "F001", "Atmodirono", "JMC", None),
        ("HMS-ATM-002", "Nadia Pratama", "Hendra Pratama", "F001", "Atmodirono", "JMC", "SAUDARA10"),
        ("HMS-PRA-003", "Kevin Wijaya", "Linda Wijaya", "F002", "Puri Anjasmoro", "Piano Private", None),
        ("HMS-BSB-004", "Salsa Putri", "Rudi Hartono", "F003", "BSB", "Electone", "XMAS10"),
        ("HMS-BSB-005", "Rafi Ananda", "Agus Setiawan", "F004", "BSB", "Guitar", None),
        ("HMS-BYM-006", "Maya Sari", "Joko Susilo", "F005", "Banyumanik", "Drum", None),
        ("HMS-BYM-007", "Maya Lestari", "Dimas Lestari", "F006", "Banyumanik", "Drum", None),
        ("HMS-ATM-008", "Citra Dewi", "Bambang Wibowo", "F007", "Atmodirono", "JMC", None),
    ]
    st = {}
    for code, name, parent, fam, outlet, prog, promo in students:
        st[code] = Student(code=code, name=name, parent_name=parent, family_code=fam, outlet=outlet, program=prog,
                           promo_code=promo)
        db.add(st[code])
    db.flush()
    inv = [  # (no, student, period, amount, due, paid)
        ("INV-2611-008", "HMS-ATM-008", "2026-11", 450_000, "2026-11-10", 0),
        ("INV-2611-003", "HMS-PRA-003", "2026-11", 750_000, "2026-11-10", 750_000),
        ("INV-2612-001", "HMS-ATM-001", "2026-12", 450_000, "2026-12-10", 0),
        ("INV-2612-002", "HMS-ATM-002", "2026-12", 405_000, "2026-12-10", 0),
        ("INV-2612-003", "HMS-PRA-003", "2026-12", 750_000, "2026-12-10", 0),
        # wrong: XMAS10 promo applied although it was never approved -> tariff check flags it
        ("INV-2612-004", "HMS-BSB-004", "2026-12", 495_000, "2026-12-10", 0),
        ("INV-2612-005", "HMS-BSB-005", "2026-12", 400_000, "2026-12-10", 0),
        ("INV-2612-006", "HMS-BYM-006", "2026-12", 500_000, "2026-12-10", 0),
        ("INV-2612-007", "HMS-BYM-007", "2026-12", 500_000, "2026-12-10", 0),
        ("INV-2612-008", "HMS-ATM-008", "2026-12", 450_000, "2026-12-10", 0),
    ]
    for no, code, period, amount, due, paid in inv:
        db.add(StudentInvoice(invoice_no=no, student_id=st[code].id, period=period,
                              description=f"Uang kursus {st[code].program} {period}", amount=amount, paid_amount=paid,
                              due_date=due, status="LUNAS" if paid >= amount else "BELUM_BAYAR"))

    # ---------------- teachers & honor claims (November 2026)
    rina = Teacher(name="Rina Kartika", grade="A", join_date="2019-07-01", outlet="Atmodirono")
    bayu = Teacher(name="Bayu Saputra", grade="B", join_date="2024-02-01", outlet="BSB")
    tono = Teacher(name="Tono Hidayat", grade="B", join_date="2021-01-10", outlet="Banyumanik")
    db.add_all([rina, bayu, tono])
    db.flush()
    claims = [
        HonorClaim(teacher_id=rina.id, period="2026-11", class_code="ATM-JMC-G1", program="JMC", class_type="group",
                   students=6, sessions=4, claimed_amount=924_000),           # 35k*24*1.10 -> SESUAI
        HonorClaim(teacher_id=bayu.id, period="2026-11", class_code="BSB-GTR-P3", program="Guitar", class_type="private",
                   students=1, sessions=4, claimed_amount=320_000),           # grade A rate used -> SELISIH
        HonorClaim(teacher_id=tono.id, period="2026-11", class_code="BYM-DRM-P1", program="Drum", class_type="private",
                   students=1, sessions=4, claimed_amount=308_000),           # 70k*4*1.10 (5.8 yrs) -> SESUAI
        HonorClaim(teacher_id=rina.id, period="2026-11", class_code="BYM-DRM-P1", program="Drum", class_type="private",
                   students=1, sessions=1, claimed_amount=88_000, substitute_for=tono.id),  # substitute -> check
    ]
    db.add_all(claims)

    # ---------------- vendors, price history, budgets
    mebel = Vendor(name="CV Mebel Semarang", bank_account="BCA 8800112233")
    sejuk = Vendor(name="CV Sejuk Abadi", bank_account="Mandiri 1360099887766")
    jaya = Vendor(name="Toko Musik Jaya", bank_account="BCA 8800445566")
    db.add_all([mebel, sejuk, jaya])
    db.add_all([
        PriceHistory(item_key=exp_svc.item_key("Kursi lipat", "Chitose besi, hitam"), item_name="Kursi lipat",
                     spec="Chitose besi, hitam", vendor_name="Toko Furnitur Maju", unit_price=480_000,
                     date="2026-02-14", source="import"),
        PriceHistory(item_key=exp_svc.item_key("Kursi lipat", "Chitose besi, hitam"), item_name="Kursi lipat",
                     spec="Chitose besi, hitam", vendor_name="CV Mebel Semarang", unit_price=500_000,
                     date="2026-05-20", source="import"),
        PriceHistory(item_key=exp_svc.item_key("Senar gitar", "D'Addario EXL110 set"), item_name="Senar gitar",
                     spec="D'Addario EXL110 set", vendor_name="Toko Musik Jaya", unit_price=85_000,
                     date="2026-06-02", source="import"),
        PriceHistory(item_key=exp_svc.item_key("Servis AC", "1 PK cuci + freon"), item_name="Servis AC",
                     spec="1 PK cuci + freon", vendor_name="CV Sejuk Abadi", unit_price=150_000,
                     date="2026-08-11", source="import"),
    ])
    db.add_all([Budget(category="operasional", outlet="ALL", period="2026-12", amount=5_000_000),
                Budget(category="sponsorship", outlet="ALL", period="2026-12", amount=20_000_000),
                Budget(category="vendor", outlet="ALL", period="2026-12", amount=6_000_000)])
    db.commit()

    # ---------------- expenses through the real service (so checks, logs, calendar all run)
    dewi = Actor("dewi", "Dewi", "finance_staff", "system")
    sari = Actor("sari", "Sari", "marketing", "system")
    budi = Actor("budi", "Budi", "finance_supervisor", "system")

    ac = exp_svc.create_expense(db, dewi, dict(
        category="vendor", title="Servis AC 4 unit Atmodirono", vendor_name="CV Sejuk Abadi", invoice_no="INV-SMG-2211",
        item_name="Servis AC", spec="1 PK cuci + freon", qty=4, unit_price=150_000, outlet="Atmodirono",
        invoice_date="2026-11-15", due_date="2026-11-25", documents=["invoice INV-SMG-2211.pdf"]))
    exp_svc.transition(db, dewi, ac, "DIPERIKSA")
    exp_svc.transition(db, budi, ac, "DISETUJUI")
    exp_svc.transition(db, dewi, ac, "DIJADWALKAN", scheduled_date="2026-11-24")
    exp_svc.transition(db, budi, ac, "DIBAYAR", paid_at="2026-12-08", payment_proof="Bukti TRF Mandiri 08-12-2026")

    exp_svc.create_expense(db, dewi, dict(  # same invoice resubmitted -> ALREADY_PAID
        category="vendor", title="Servis AC Atmodirono (tagihan ulang)", vendor_name="CV Sejuk Abadi",
        invoice_no="INV/SMG/2211", amount=600_000, outlet="Atmodirono", invoice_date="2026-11-15",
        due_date="2026-12-15", documents=["invoice.pdf"]))

    exp_svc.create_expense(db, dewi, dict(  # the brief's example: 500k -> 850k = +70%
        category="operasional", title="Kursi lipat ruang tunggu BSB", vendor_name="CV Mebel Semarang",
        item_name="Kursi lipat", spec="Chitose besi, hitam", qty=4, unit_price=850_000, outlet="BSB",
        invoice_date="2026-12-05", due_date="2026-12-19", documents=["nota penawaran.pdf"]))

    fest = exp_svc.create_expense(db, sari, dict(
        category="sponsorship", title="Sponsorship Festival Musik Pelajar Semarang 2027", amount=7_500_000,
        vendor_name="Panitia FMPS 2027", due_date="2026-12-20", invoice_date="2026-12-01",
        documents=["proposal FMPS 2027.pdf"], purpose="Booth + logo HMS di panggung utama; target 50 leads trial class.",
        pic="dewi"))
    exp_svc.transition(db, dewi, fest, "DIPERIKSA")
    exp_svc.transition(db, budi, fest, "DISETUJUI")
    exp_svc.transition(db, dewi, fest, "DIJADWALKAN", scheduled_date="2026-12-18")

    expo = exp_svc.create_expense(db, sari, dict(
        category="sponsorship", title="Booth Yamaha Music Expo Semarang", amount=15_000_000,
        vendor_name="EO Expo Jateng", due_date="2027-01-10", invoice_date="2026-12-03",
        documents=["proposal expo.pdf"], purpose="Pameran produk + pendaftaran kursus di lokasi."))
    exp_svc.transition(db, dewi, expo, "DIPERIKSA")
    exp_svc.transition(db, budi, expo, "DISETUJUI")  # >= 10 jt -> MENUNGGU_CEO + escalation

    listrik = exp_svc.create_expense(db, dewi, dict(
        category="operasional", title="Listrik PLN Atmodirono Des 2026", amount=2_350_000, vendor_name="PLN",
        due_date="2026-12-12", invoice_date="2026-12-01", documents=["nota tagihan PLN.pdf"], outlet="Atmodirono"))
    exp_svc.transition(db, dewi, listrik, "DIPERIKSA")
    exp_svc.transition(db, budi, listrik, "DISETUJUI")

    exp_svc.create_expense(db, dewi, dict(
        category="royalti", title="Royalti Yamaha Nov 2026 (125 siswa)", amount=3_250_000, vendor_name="Yamaha Musik Indonesia",
        due_date="2026-12-15", invoice_date="2026-12-02", documents=["invoice royalti nov.pdf"]))

    for c in db.query(HonorClaim).all():
        honor_svc.audit_claim(db, dewi, c)
    db.commit()
    from .services import calendar_sync
    calendar_sync.process_outbox(db)
