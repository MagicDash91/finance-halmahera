"""A. Read bank statements (CSV / Excel / PDF) into BankTransaction rows, with duplicate prevention.

Duplicate safety (UAT: "Pencegahan transaksi bank ganda"):
  * every row gets a fingerprint = sha256(account|date|amount|direction|normalized desc|ref) + '#n',
    where n counts identical rows inside the same file (two genuine identical transfers on one day stay two rows);
  * the fingerprint column is UNIQUE, so re-uploading a file, or an overlapping date range, inserts nothing twice.
"""
import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from ..auth import Actor
from ..database import BankAccount, BankTransaction, ImportBatch
from ..governance import log
from ..util import norm, parse_amount, parse_date

# Header aliases seen in Indonesian bank exports (BCA, Mandiri, BRI, BNI KlikBCA-style CSVs).
ALIASES = {
    "date": ["tanggal", "tgl", "tanggal transaksi", "date", "posting date", "tgl transaksi"],
    "desc": ["keterangan", "deskripsi", "description", "uraian", "remark", "uraian transaksi"],
    "credit": ["kredit", "credit", "cr", "masuk", "mutasi masuk"],
    "debit": ["debet", "debit", "db", "keluar", "mutasi keluar"],
    "amount": ["jumlah", "nominal", "amount", "mutasi"],
    "type": ["jenis", "cr/db", "db/cr", "type", "d/k"],
    "ref": ["referensi", "no referensi", "reference", "ref", "no. ref"],
}


@dataclass
class ParsedRow:
    txn_date: str
    description: str
    amount: int
    direction: str
    reference: str | None = None


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _map_headers(headers: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, h in enumerate(headers):
        h2 = norm(h).replace(" ", "") if h else ""
        for key, names in ALIASES.items():
            if key not in found and any(h2 == norm(n).replace(" ", "") for n in names):
                found[key] = i
    return found


def _rows_from_table(table: list[list], warnings: list[str]) -> list[ParsedRow]:
    # find the header row (first row that has a date column and a description column)
    for hi, row in enumerate(table[:15]):  # noqa: B007 - hi is used after the for/else
        cols = _map_headers([str(c) if c is not None else "" for c in row])
        if "date" in cols and "desc" in cols and ({"credit", "debit"} & cols.keys() or "amount" in cols):
            break
    else:
        warnings.append("Header kolom (Tanggal/Keterangan/Kredit/Debet) tidak ditemukan.")
        return []
    out: list[ParsedRow] = []
    for ri, row in enumerate(table[hi + 1:], start=hi + 2):
        get = lambda k, row=row: row[cols[k]] if k in cols and cols[k] < len(row) else None  # noqa: E731
        d = parse_date(get("date"))
        if not d:
            if any(c not in (None, "") for c in row):
                warnings.append(f"Baris {ri}: tanggal tidak terbaca, dilewati.")
            continue
        desc = str(get("desc") or "").strip()
        ref = str(get("ref")).strip() if get("ref") not in (None, "") else None
        if "credit" in cols or "debit" in cols:
            cr, db = parse_amount(get("credit")), parse_amount(get("debit"))
            if cr:
                out.append(ParsedRow(d, desc, cr, "CR", ref))
            if db:
                out.append(ParsedRow(d, desc, db, "DB", ref))
        else:
            amt = parse_amount(get("amount"))
            t = norm(str(get("type") or ""))
            raw = str(get("amount") or "")
            direction = "DB" if t in ("db", "d", "debet", "debit") or raw.strip().startswith(("-", "(")) else "CR"
            if amt:
                out.append(ParsedRow(d, desc, amt, direction, ref))
    return out


def parse_csv(content: bytes) -> ParseResult:
    res = ParseResult()
    text = content.decode("utf-8-sig", errors="replace")
    dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t|") if text.strip() else csv.excel
    table = list(csv.reader(io.StringIO(text), dialect))
    res.rows = _rows_from_table(table, res.warnings)
    return res


def parse_excel(content: bytes) -> ParseResult:
    from openpyxl import load_workbook

    res = ParseResult()
    wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    for ws in wb.worksheets:
        rows = _rows_from_table([list(r) for r in ws.iter_rows(values_only=True)], res.warnings)
        if rows:
            res.rows = rows
            break
    return res


# "05/12 TRSF E-BANKING CR 0512/FTSCY/WS95031 1,250,000.00 CR 15,000,000.00"
_PDF_LINE = re.compile(
    r"^(?P<date>\d{2}[/-]\d{2}(?:[/-]\d{2,4})?)\s+(?P<desc>.+?)\s+(?P<amt>\d{1,3}(?:[.,]\d{3})+(?:[.,]\d{2})?)\s*(?P<dir>CR|DB|K|D)?\b",
    re.IGNORECASE,
)


def parse_pdf(content: bytes, year: int | None = None) -> ParseResult:
    """Best-effort text-layer parse. Scanned PDFs (no text layer) are reported, not guessed."""
    from pypdf import PdfReader

    res = ParseResult()
    text = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(content)).pages)
    if not text.strip():
        res.warnings.append("PDF tidak memiliki teks (hasil scan). Gunakan export CSV/Excel atau OCR terlebih dulu.")
        return res
    for line in text.splitlines():
        m = _PDF_LINE.match(line.strip())
        if not m:
            continue
        d = parse_date(m["date"], default_year=year)
        if not d:
            continue
        direction = "DB" if (m["dir"] or "").upper() in ("DB", "D") else "CR"
        res.rows.append(ParsedRow(d, m["desc"].strip(), parse_amount(m["amt"]), direction))
    res.warnings.append("PDF dibaca dari teks; mohon cek ulang jumlah baris terhadap mutasi asli.")
    return res


def fingerprint(account_id: int, r: ParsedRow) -> str:
    base = f"{account_id}|{r.txn_date}|{r.amount}|{r.direction}|{norm(r.description)}|{r.reference or ''}"
    return hashlib.sha256(base.encode()).hexdigest()[:64]


def import_statement(db: Session, actor: Actor, account_id: int, filename: str, content: bytes) -> ImportBatch:
    acct = db.get(BankAccount, account_id)
    if not acct:
        raise ValueError("Rekening tidak ditemukan")
    ext = filename.lower().rsplit(".", 1)[-1]
    if ext == "csv":
        parsed = parse_csv(content)
    elif ext in ("xlsx", "xlsm"):
        parsed = parse_excel(content)
    elif ext == "pdf":
        parsed = parse_pdf(content)
    else:
        raise ValueError("Format tidak didukung (CSV, XLSX, PDF)")

    batch = ImportBatch(account_id=account_id, filename=filename, file_hash=hashlib.sha256(content).hexdigest(),
                        uploaded_by=actor.username, rows_total=len(parsed.rows), warnings=parsed.warnings)
    db.add(batch)
    db.flush()

    seen: Counter[str] = Counter()
    new = dup = 0
    for r in parsed.rows:
        base = fingerprint(account_id, r)
        seen[base] += 1
        fp = f"{base}#{seen[base]}"
        if db.query(BankTransaction.id).filter_by(fingerprint=fp).first():
            dup += 1
            continue
        db.add(BankTransaction(account_id=account_id, batch_id=batch.id, txn_date=r.txn_date,
                               description=r.description, amount=r.amount, direction=r.direction,
                               reference=r.reference, fingerprint=fp, status="UNMATCHED"))
        new += 1
    batch.rows_new, batch.rows_duplicate = new, dup
    log(db, actor, "bank.import", "import_batch", batch.id,
        {"file": filename, "account": acct.account_no, "rows": len(parsed.rows), "new": new, "duplicate": dup})
    db.commit()
    return batch
