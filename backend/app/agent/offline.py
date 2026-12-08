"""Offline assistant: keyword router over the same role-filtered tools, used when no ANTHROPIC_API_KEY is
set (demo / UAT without LLM cost) or when the LLM call fails. Same guard, same permissions, same logging."""
import json
import re

from ..auth import Actor
from ..services import guard
from ..util import rupiah
from .tools import build_tools

ROUTES = [  # (regex, tool, kwargs-builder)
    (r"(belum cocok|belum match|mutasi|transaksi bank)", "cek_mutasi_belum_cocok", lambda t: {}),
    (r"(jalankan|run).{0,10}(match|cocok)", "jalankan_matching", lambda t: {}),
    (r"(sudah (pernah )?dibayar|invoice .*dibayar|tagihan .*dibayar)", "cek_invoice_sudah_dibayar",
     lambda t: {"invoice_no": (re.search(r"(inv[\w/-]+)", t, re.I) or [None, ""])[1] or ""}),
    (r"jatuh tempo", "pengeluaran_jatuh_tempo", lambda t: {"days": 14 if "minggu depan" in t else 7}),
    (r"(harga|tidak wajar|anomali)", "cek_harga_tidak_wajar", lambda t: {}),
    (r"sponsor", "sponsorship_belum_dibayar", lambda t: {}),
    (r"(piutang|belum bayar|tunggakan)", "piutang_siswa", lambda t: {}),
    (r"honor", "cek_honor_guru", lambda t: {"teacher_name": (re.search(r"honor (?:guru )?([A-Z][a-z]+)", t) or [None, ""])[1]}),
    (r"(tarif|promo)", "cek_tarif_siswa", lambda t: {"student": (re.search(r"siswa ([A-Z][\w ]+?)(?:\s+sesuai|\?|$)", t) or [None, ""])[1]}),
    (r"(kasus|histori|pernah terjadi)", "cari_histori_kasus", lambda t: {"query": t}),
    (r"(exception|antrian|masalah)", "daftar_exception", lambda t: {}),
]

HELP = ("Mode offline (tanpa LLM). Contoh perintah: 'cek transaksi bank yang belum cocok', 'jalankan matching', "
        "'pengeluaran jatuh tempo minggu depan', 'ada harga tidak wajar?', 'sponsorship yang belum dibayar', "
        "'piutang siswa', 'honor guru Rina', 'cek tarif siswa Andi', 'cari kasus kelebihan bayar'.")


def _fmt(tool: str, data) -> str:
    if isinstance(data, dict) and data.get("error"):
        return data["error"]
    if tool == "cek_mutasi_belum_cocok":
        lines = [f"{data['count']} mutasi masuk perlu perhatian:"]
        for t in data["transactions"]:
            extra = "; ".join(t["exceptions"]) or (
                "usulan: " + ", ".join(f"{p['invoice']} ({p['type']})" for p in t["proposal"]) if t["proposal"] else "")
            lines.append(f"• txn #{t['txn_id']} {t['date']} {t['amount']} — {t['desc'][:50]} [{t['status']}] {extra}")
        lines.append(data["note"])
        return "\n".join(lines)
    if tool == "pengeluaran_jatuh_tempo":
        f = lambda e: f"• {e['ref']} {e['title']} {e['amount']} jatuh tempo {e['due_date']} [{e['status']}]"  # noqa: E731
        return "\n".join(["Terlambat:", *([f(e) for e in data["overdue"]] or ["-"]), "Akan jatuh tempo:",
                          *([f(e) for e in data["upcoming"]] or ["-"])])
    if tool == "piutang_siswa":
        rows = data["rows"][:10]
        return "\n".join([f"Piutang per {data['as_of']}:"] + [
            f"• {r['invoice_no']} {r['student']} ({r['outlet']}) {rupiah(r['outstanding'])}, {r['bucket']}"
            + (" — ada transfer menunggu konfirmasi, jangan ditagih dulu" if r["do_not_chase"] else "") for r in rows])
    return json.dumps(data, ensure_ascii=False, indent=1)[:3000]


def run(actor: Actor, text: str) -> dict:
    ok, _ = guard.check(text, actor.role)
    if not ok:
        return {"answer": guard.REFUSAL, "tools_used": [], "blocked": True, "mode": "offline"}
    tools = {t.name: t for t in build_tools(actor)}
    for pattern, name, kw in ROUTES:
        if re.search(pattern, text, re.I):
            if name not in tools:
                return {"answer": f"Peran Anda ({actor.role}) tidak memiliki akses ke fungsi ini.",
                        "tools_used": [], "blocked": True, "mode": "offline"}
            data = json.loads(tools[name].invoke(kw(text)))
            return {"answer": _fmt(name, data), "tools_used": [name], "blocked": False, "mode": "offline"}
    return {"answer": HELP, "tools_used": [], "blocked": False, "mode": "offline"}
