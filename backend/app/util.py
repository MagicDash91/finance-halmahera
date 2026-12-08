"""Small shared helpers: Indonesian money/date parsing and text normalization."""
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import get_settings

_WS = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^a-z0-9 ]+")


def today() -> date:
    return datetime.now(ZoneInfo(get_settings().timezone)).date()


def norm(text: str | None) -> str:
    """Lowercase, strip punctuation, collapse whitespace."""
    return _WS.sub(" ", _NON_ALNUM.sub(" ", (text or "").lower())).strip()


def rupiah(n: int | float | None) -> str:
    return "Rp" + f"{int(n or 0):,}".replace(",", ".")


def parse_amount(value) -> int:
    """Parse 'Rp 1.250.000,00', '1,250,000.00', 1250000.0, '(500.000)' -> int rupiah (sign dropped)."""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return abs(int(round(value)))
    s = str(value).strip().replace("Rp", "").replace("IDR", "").replace(" ", "").strip("()-+")
    if not s:
        return 0
    # Decide which separator is the decimal one by its position and digit count.
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) <= 2 else s.replace(",", "")
    elif "." in s:
        s = s if len(s.split(".")[-1]) <= 2 and s.count(".") == 1 else s.replace(".", "")
    try:
        return abs(int(round(float(s))))
    except ValueError:
        return 0


_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d-%b-%Y", "%d %b %Y", "%d/%m")


def parse_date(value, default_year: int | None = None) -> str | None:
    """Return YYYY-MM-DD or None. Bank exports often omit the year ('05/12'), hence default_year."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    s = str(value).strip().split(" ")[0] if re.match(r"^\d{4}-\d{2}-\d{2} ", str(value)) else str(value).strip()
    for fmt in _DATE_FORMATS:
        try:
            d = datetime.strptime(s, fmt)
            if fmt == "%d/%m":
                d = d.replace(year=default_year or today().year)
            return d.date().isoformat()
        except ValueError:
            continue
    return None


def days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days
