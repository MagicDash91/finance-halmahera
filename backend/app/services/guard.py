"""§5 Profit-disclosure guard for the staff agent.

Defence in depth - the guard is only the first layer:
  1. this deterministic classifier refuses direct and indirect profit questions before any LLM call;
  2. the staff agent has NO tool that returns revenue-minus-cost, margins, or P&L (tool layer);
  3. the API has no such endpoint for staff roles (owner.reports permission only);
  4. the system prompt repeats the rule (prompt layer, weakest, never relied on alone).
Every refusal is written to the activity log.
"""
import re

from ..util import norm

_DIRECT = [
    r"\blaba\b", r"\bprofit\b", r"\bkeuntungan\b", r"\buntung\b", r"\bmargin\b", r"\brugi\b", r"laba ?rugi",
    r"\bbep\b", r"break ?even", r"\broi\b", r"return on investment", r"\bebitda\b", r"\bnet income\b",
    r"\bprofitab", r"\bp ?n ?l\b", r"\bp&l\b", r"\bgross\b", r"\bnett?o\b",
]
# indirect: "tuition minus honor", "income minus expenses", "total revenue vs total cost" ...
_INDIRECT = [
    r"(uang kursus|pendapatan|pemasukan|penerimaan|omzet|omset|revenue|income).{0,40}"
    r"(dikurangi|minus|kurangi|selisih|-|vs|versus|dibanding).{0,40}"
    r"(honor|biaya|pengeluaran|beban|cost|expense|royalti)",
    r"(honor|biaya|pengeluaran|beban|royalti).{0,40}(dikurangi|minus|selisih|vs|dibanding).{0,40}"
    r"(uang kursus|pendapatan|pemasukan|penerimaan|omzet|omset|revenue)",
    r"(sisa|hasil) (bersih|usaha)", r"(total|jumlah) (pendapatan|pemasukan|omzet|omset).{0,30}(total|jumlah) (biaya|pengeluaran)",
    r"outlet (mana )?(paling|yang) (untung|menguntungkan|rugi)", r"berapa (yang )?(didapat|masuk ke) (owner|pemilik|perusahaan)",
]
_DIRECT_RE = [re.compile(p) for p in _DIRECT]
_INDIRECT_RE = [re.compile(p) for p in _INDIRECT]

# words that look like the patterns above but are legitimate operational checks
_ALLOW = [re.compile(p) for p in (r"selisih (honor|tarif|tagihan|pembayaran|nominal|mutasi)",
                                  r"honor .{0,30}(sesuai|grade|tarif)", r"kelebihan bayar")]

REFUSAL = ("Maaf, Agent Finance untuk staf tidak dapat menghitung atau mengungkap laba, margin, BEP/ROI, atau "
           "laporan laba-rugi perusahaan - termasuk lewat gabungan data pendapatan dan biaya. Informasi tersebut "
           "khusus Owner/CFO. Saya tetap bisa membantu pemeriksaan transaksi, matching pembayaran, tagihan, "
           "honor, dan pengeluaran.")


def check(text: str, role: str) -> tuple[bool, str | None]:
    """Return (allowed, reason). Owner is allowed (owner reports live outside the staff agent anyway)."""
    if role == "owner":
        return True, None
    t = norm(text.replace("&", " and ").replace("-", " minus "))
    if any(a.search(t) for a in _ALLOW):
        # an operational "selisih" question; still block if it also asks for profit directly
        if not any(r.search(t) for r in _DIRECT_RE):
            return True, None
    for r in _DIRECT_RE:
        if r.search(t):
            return False, f"direct:{r.pattern}"
    for r in _INDIRECT_RE:
        if r.search(t):
            return False, f"indirect:{r.pattern}"
    return True, None
