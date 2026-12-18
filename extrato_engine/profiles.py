from __future__ import annotations
from pathlib import Path
import re

# Legacy filename aliases remain available for human-named files.
# Content-addressed storage names are not bank identification evidence.
FILENAME_ALIASES = [
    ("sisprime", "sisprime"),
    ("pagseguro", "pagseguro"), ("pagbank", "pagseguro"),
    ("stone", "stone"), ("ton ", "stone"), ("ton_", "stone"), ("ton-", "stone"),
    ("sicredi", "sicredi"), ("sicoob", "sicoob"),
    ("santander", "santander"), ("bradesco", "bradesco"),
    ("mercado pago", "mercado_pago"), ("mercadopago", "mercado_pago"),
    ("c6", "c6"), ("cresol", "cresol"),
    ("itau", "itau"), ("itaú", "itau"),
    ("nubank", "nubank"), ("cora", "cora"),
    ("unicred", "unicred"),
    ("banco do brasil", "bb"), ("bb ", "bb"), ("bb-", "bb"), ("bb_", "bb"),
    ("caixa", "caixa"),
]

CONTENT_PATTERNS = [
    (r"PAGSEGURO|PAGBANK", "pagseguro"),
    (r"STONE INSTITUI|TON\b", "stone"),
    (r"SICREDI", "sicredi"),
    (r"SICOOB", "sicoob"),
    (r"SANTANDER", "santander"),
    (r"BRADESCO", "bradesco"),
    (r"MERCADO\s+PAGO", "mercado_pago"),
    (r"C6\s*BANK|BANCO C6", "c6"),
    (r"CRESOL", "cresol"),
    (r"ITA[ÚU]", "itau"),
    (r"NUBANK|NU PAGAMENTOS", "nubank"),
    (r"\bCORA\b", "cora"),
    (r"UNICRED", "unicred"),
    (r"BANCO DO BRASIL|CONSULTAS - EXTRATO DE CONTA CORRENTE", "bb"),
    (r"CAIXA ECON[ÔO]MICA|CAIXA TEM|CEF", "caixa"),
]


# Header evidence must not include a transaction/counterparty line.
_TRANSACTION_LINE = re.compile(r"(?i)(?:\b(?:PIX|TED|DOC|TRANSFER[ÊE]NCIA|PAGAMENTO|RECEBIMENTO|COMPRA|TARIFA|FAVORECIDO|CONTRAPARTE)\b|^\s*\d{1,2}[/.-]\d{1,2})")


def detect_profile(path: str, text: str = "") -> str:
    name = Path(path).name.lower()
    stem = Path(path).stem.lower()
    if re.fullmatch(r"[0-9a-f]{64}", stem):
        name = stem = ""
    up = (text or "").upper()
    # Sisprime requires its distinctive layout, not just a counterparty name.
    sisprime = (re.search(r"(?m)^\s*SISPRIME\s*$|(?:CR[ÉE]D|TAR)\s+CBR\s+SISPRIME", up)
                and "EXTRATO DE CONTA" in up and all(h in up for h in
                    ("DOCUMENTO", "HISTÓRICO", "DESCRIÇÃO", "DÉBITO", "CRÉDITO", "SALDO ANTERIOR")))
    # Limit content evidence to early non-transaction lines; stop at first
    # dated transaction or transaction description. Never scan all histories.
    header = []
    for line in up.splitlines()[:35]:
        if _TRANSACTION_LINE.search(line):
            break
        header.append(line)
    header_text = "\n".join(header)
    matches = {profile for pattern, profile in CONTENT_PATTERNS
               if re.search(pattern, header_text, re.I)}
    # Stone's statement header includes a CNPJ and the legal institution name
    # with the word PAGAMENTO. Both can trip the generic transaction-line guard.
    # Require the distinctive header and an exact institution field BEFORE the
    # transaction-table heading; never match a counterparty further down.
    early = [line.strip() for line in up.splitlines()[:35] if line.strip()]
    if early and early[0] == "EXTRATO DE CONTA CORRENTE" and "DADOS DA CONTA" in early[:12]:
        for i, line in enumerate(early):
            if line in {"DATA", "TIPO", "CONTRAPARTE"} or re.match(r"^\d{2}/\d{2}/\d{2,4}\b", line):
                break
            if line in {"INSTITUIÇÃO", "INSTITUICAO"} and i+1 < len(early) and re.fullmatch(r"STONE INSTITUI[ÇC][ÃA]O DE PAGAMENTO S\.A\.",early[i+1]):
                matches.add("stone")
                break
    if sisprime:
        matches.add("sisprime")
    if len(matches) == 1:
        return next(iter(matches))
    if len(matches) > 1:
        return "generic"  # Ambiguity must not choose by regex ordering.
    padded = f" {name} "
    filename_matches = {profile for alias, profile in FILENAME_ALIASES if alias in padded}
    if re.search(r"(^|[^a-z0-9])bb([^a-z0-9]|$)", stem):
        filename_matches.add("bb")
    if re.search(r"(^|[^a-z0-9])ton([^a-z0-9]|$)", stem):
        filename_matches.add("stone")
    return next(iter(filename_matches)) if len(filename_matches) == 1 else "generic"
