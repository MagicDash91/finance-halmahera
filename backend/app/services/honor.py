"""G/H. Teacher honor audit and Royalty / LMS / facility fee checks against the Master Tarif.

Formula used by the MVP (to be replaced with the validated formula from the official Yamaha table,
efektif Agustus 2024, once the owner uploads it):

    honor = rate[program][grade][class_type] * students(group only) * sessions * (1 + seniority bonus)

The rate table lives in tariff_versions (kind="honor") so it is versioned; the period of the claim picks
the version. Parent tuition payment status is deliberately NOT an input to the honor result (brief G).
The audit never computes HMS margin (tuition minus honor).
"""
from datetime import date

from sqlalchemy.orm import Session

from ..auth import Actor
from ..database import HonorClaim, Teacher
from ..governance import auto_resolve, flag, log
from ..util import rupiah
from .tariffs import effective


def years_of_service(teacher: Teacher, period: str) -> float:
    end = date.fromisoformat(f"{period}-01")
    return max((end - date.fromisoformat(teacher.join_date)).days / 365.25, 0)


def expected_honor(db: Session, claim: HonorClaim) -> dict:
    tv = effective(db, "honor", claim.period)
    if not tv:
        return {"ok": None, "issues": [f"Belum ada tabel honor disetujui untuk {claim.period}."]}
    t: Teacher = claim.teacher
    rates = tv.payload.get("rates", {})
    rate = rates.get(claim.program, {}).get(t.grade, {}).get(claim.class_type)
    if rate is None:
        return {"ok": None, "tariff_version": tv.version,
                "issues": [f"Tarif untuk program {claim.program}, grade {t.grade}, kelas {claim.class_type} "
                           f"tidak ada di tabel {tv.version}."]}
    yrs = years_of_service(t, claim.period)
    bonus = max((b["bonus_pct"] for b in tv.payload.get("seniority", []) if yrs >= b["min_years"]), default=0)
    units = claim.students * claim.sessions if claim.class_type == "group" else claim.sessions
    expected = round(rate * units * (1 + bonus / 100))
    return {"tariff_version": tv.version, "rate": rate, "units": units, "years_of_service": round(yrs, 1),
            "seniority_bonus_pct": bonus, "expected": expected}


def audit_claim(db: Session, actor: Actor, claim: HonorClaim) -> dict:
    res = expected_honor(db, claim)
    issues = list(res.get("issues", []))
    if "expected" in res:
        diff = claim.claimed_amount - res["expected"]
        res["difference"] = diff
        if diff:
            issues.append(f"Honor diajukan {rupiah(claim.claimed_amount)} vs seharusnya {rupiah(res['expected'])} "
                          f"(selisih {'+' if diff > 0 else ''}{rupiah(diff)}).")
    if claim.substitute_for:
        orig = db.get(Teacher, claim.substitute_for)
        issues.append(f"Kelas diajar guru pengganti (menggantikan {orig.name if orig else claim.substitute_for}); "
                      "pastikan honor guru asli untuk sesi ini tidak ikut dibayar.")
        dup = db.query(HonorClaim).filter(HonorClaim.teacher_id == claim.substitute_for,
                                          HonorClaim.period == claim.period,
                                          HonorClaim.class_code == claim.class_code).first()
        if dup:
            issues.append(f"Guru asli juga mengajukan honor kelas {claim.class_code} periode ini (klaim #{dup.id}).")
    # same class counted for another teacher in the same period (double counting)
    others = db.query(HonorClaim).filter(HonorClaim.id != claim.id, HonorClaim.period == claim.period,
                                         HonorClaim.class_code == claim.class_code).all()
    for other in others:
        related = other.teacher_id == claim.substitute_for or other.substitute_for == claim.teacher_id
        if not related:
            issues.append(f"Kelas {claim.class_code} juga diklaim {other.teacher.name} di periode yang sama "
                          f"(klaim #{other.id}): kemungkinan honor dihitung dua kali.")

    res["issues"] = issues
    res["ok"] = not issues and "expected" in res
    claim.status = "SESUAI" if res["ok"] else "SELISIH"
    claim.check_result = res
    if res["ok"]:
        auto_resolve(db, "HONOR_MISMATCH", "honor_claim", claim.id, "Sesuai pada audit ulang", actor.username)
    else:
        flag(db, "HONOR_MISMATCH", "honor_claim", claim.id,
             f"Honor {claim.teacher.name} {claim.period} kelas {claim.class_code}: " + " ".join(issues),
             details=res)
    log(db, actor, "honor.audit", "honor_claim", claim.id, {"status": claim.status})
    return res


def check_fee(db: Session, kind: str, period: str, billed_amount: int, quantity: int) -> dict:
    """Royalty / LMS / facility fee: billed vs per-unit tariff in force for the period."""
    tv = effective(db, kind, period)
    if not tv:
        return {"ok": None, "message": f"Tarif {kind} untuk {period} belum diunggah/disetujui pemilik."}
    unit = tv.payload.get("per_unit")
    expected = unit * quantity if unit is not None else None
    ok = expected == billed_amount
    return {"ok": ok, "expected": expected, "billed": billed_amount, "tariff_version": tv.version,
            "basis": tv.payload.get("basis", "per siswa aktif"),
            "message": "Sesuai tarif." if ok else f"Tagihan {rupiah(billed_amount)} ≠ {rupiah(expected or 0)} "
                       f"({quantity} × {rupiah(unit or 0)}, tarif {tv.version})."}
