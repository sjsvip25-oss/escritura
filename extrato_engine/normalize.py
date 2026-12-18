from __future__ import annotations
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from calendar import monthrange

DATE_FULL_RE = re.compile(r"\b(\d{2})[/.\-](\d{2})[/.\-](\d{2,4})\b")
DATE_SHORT_RE = re.compile(r"\b(\d{2})[/.\-](\d{2})\b")


def normalize_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u00a0", " ")).strip()


def upper_description(s: str) -> str:
    return normalize_text(s).upper()


def parse_date(text: str, default_year: int | None = None) -> date | None:
    if not text:
        return None
    m = DATE_FULL_RE.search(text)
    if m:
        d, mo, y = map(int, m.groups())
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d)
        except ValueError:
            return None
    m = DATE_SHORT_RE.search(text)
    if m and default_year:
        d, mo = map(int, m.groups())
        try:
            return date(default_year, mo, d)
        except ValueError:
            return None
    return None


def parse_month_period(text: str) -> tuple[date | None, date | None]:
    # e.g. 01 / 2026
    m = re.search(r"\b(0?[1-9]|1[0-2])\s*/\s*(20\d{2})\b", text)
    if not m:
        return None, None
    month, year = map(int, m.groups())
    return date(year, month, 1), date(year, month, monthrange(year, month)[1])


def parse_money(raw: str) -> Decimal | None:
    if raw is None:
        return None
    s = str(raw).strip().replace("\u00a0", " ")
    if not s:
        return None
    neg = False
    up = s.upper()
    if re.search(r"(^|\s)-\s*(?:R\$\s*)?\d", s) or s.strip().startswith("-"):
        neg = True
    if re.search(r"\(\s*(?:R\$\s*)?[\d.,]+\s*\)", s):
        neg = True
    if re.search(r"\bD\b\s*$", up) or re.search(r"\dD\s*$", up):
        neg = True
    if re.search(r"\(-\)", up):
        neg = True
    if re.search(r"\(\+\)", up) or re.search(r"\bC\b\s*$", up) or re.search(r"\dC\s*$", up):
        # explicit positive; only overrides if no explicit negative marker
        if not ("-" in s or "(" in s and "+" not in s):
            neg = False
    # trailing minus
    if re.search(r"[\d.,]\s*-$", s):
        neg = True

    # find numeric token, preferring one with cents
    nums = re.findall(r"\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}|\d{1,3}(?:,\d{3})*\.\d{2}|\d+\.\d{2}", s)
    if not nums:
        return None
    token = nums[-1]
    # locale inference per token
    if "," in token and "." in token:
        if token.rfind(",") > token.rfind("."):
            token = token.replace(".", "").replace(",", ".")
        else:
            token = token.replace(",", "")
    elif "," in token:
        token = token.replace(".", "").replace(",", ".")
    else:
        # dot decimal or integer-like
        if token.count(".") > 1:
            token = token.replace(".", "")
    try:
        val = Decimal(token)
    except InvalidOperation:
        return None
    return -val if neg and val != 0 else val


def money_tokens(text: str) -> list[str]:
    # broad, keeps sign/C/D markers where possible
    pattern = re.compile(
        r"(?:[-+]?\s*R\$\s*)?[-+]?\s*\d{1,3}(?:\.\d{3})*,\d{2}\s*(?:[CD]|\(\+\)|\(-\)|-)?"
        r"|(?:[-+]?\s*R\$\s*)?[-+]?\s*\d+,\d{2}\s*(?:[CD]|\(\+\)|\(-\)|-)?"
        r"|(?:[-+]?\s*R\$\s*)?[-+]?\s*\d+(?:\.\d{2})\s*(?:[CD]|-)?",
        re.I,
    )
    return [m.group(0).strip() for m in pattern.finditer(text or "")]


def parse_period(text: str) -> tuple[date | None, date | None]:
    """Extract the statement period, preferring explicitly labelled ranges.

    Many bank PDFs print transaction dates before the period label.  Taking the
    first two dates in the document therefore mistakes the first transaction
    for the statement period.  Explicit numeric and Portuguese long-month
    ranges are evaluated before the conservative legacy fallback.
    """
    source = text or ""

    # Portuguese long form, e.g. "01 de Novembro de 2026 a 30 de Novembro de 2026".
    months = {
        "janeiro": 1, "fevereiro": 2, "marco": 3, "março": 3,
        "abril": 4, "maio": 5, "junho": 6, "julho": 7,
        "agosto": 8, "setembro": 9, "outubro": 10,
        "novembro": 11, "dezembro": 12,
    }
    long_date = r"(\d{1,2})\s+de\s+([A-Za-zÀ-ÿ]+)\s+de\s+(\d{4})"
    long_range = re.compile(long_date + r"\s*(?:a|até|ate|até o dia|ate o dia)\s*" + long_date, re.I)
    for match in long_range.finditer(source):
        d1, m1, y1, d2, m2, y2 = match.groups()
        month1 = months.get(m1.casefold())
        month2 = months.get(m2.casefold())
        if month1 and month2:
            try:
                return date(int(y1), month1, int(d1)), date(int(y2), month2, int(d2))
            except ValueError:
                pass

    # Prefer dates attached to an explicit period/range label over dates in
    # transaction rows.  Search each line so a repeated footer is harmless.
    for line in source.splitlines():
        if re.search(r"(?i)\b(?:per[ií]odo|periodo|movimento|movimentação)\b", line):
            dates = [parse_date(m.group(0)) for m in DATE_FULL_RE.finditer(line)]
            dates = [d for d in dates if d]
            if len(dates) >= 2:
                return dates[0], dates[1]

    # Explicit numeric date ranges anywhere in the text.
    numeric_range = re.compile(
        r"(\d{2}[/.-]\d{2}[/.-]\d{2,4})\s*(?:a|até|ate|até o dia|ate o dia)\s*(\d{2}[/.-]\d{2}[/.-]\d{2,4})",
        re.I,
    )
    match = numeric_range.search(source)
    if match:
        start, end = parse_date(match.group(1)), parse_date(match.group(2))
        if start and end:
            return start, end

    # Conservative fallback for older statement formats without a period label.
    ds = []
    for m in DATE_FULL_RE.finditer(source):
        d = parse_date(m.group(0))
        if d:
            ds.append(d)
    if len(ds) >= 2:
        return ds[0], ds[1]
    return parse_month_period(source)
