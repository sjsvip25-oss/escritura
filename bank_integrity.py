# SONE SOURCE WATERMARK | Escritura 2.0
"""Read-only financial evidence for one immutable extraction version.

Source rows are never sorted, joined, split or rewritten. Balance chains are
checked in both possible ledger orientations, but the selected orientation is
reported explicitly. A date-order anomaly is a review warning, not a reason to
ignore an otherwise exact source-order balance chain.
"""
import re
from datetime import date, timedelta


def cents(value):
    if value is None:
        return None
    m = re.fullmatch(r'([+-]?)([0-9]{1,40})(?:\.([0-9]{1,40}))?', str(value))
    if not m or (m[3] or '')[2:].strip('0'):
        return None
    n = int(m[2]) * 100 + int((m[3] or '').ljust(2, '0')[:2])
    return -n if m[1] == '-' else n


def money(n):
    return None if n is None else ('-' if n < 0 else '') + f'{abs(n)//100}.{abs(n)%100:02d}'


def iso(v):
    try:
        return date.fromisoformat(v) if re.fullmatch(r'\d{4}-\d{2}-\d{2}', v or '') else None
    except ValueError:
        return None


def _checkpoint(checkpoints, kind, start, end, span_known):
    candidates = [p for p in checkpoints if p['checkpoint_type'] == kind]
    if not candidates:
        return None, False
    if not span_known:
        return None, True

    def boundary(p):
        d = iso(p['checkpoint_date'])
        if p['checkpoint_date'] and not d:
            return False
        if not d:
            return len(candidates) == 1
        if kind == 'closing':
            return d == end
        return d == start or (start > date.min and d == start - timedelta(days=1))

    found = [p for p in candidates if boundary(p)]
    values = {cents(p['amount_decimal']) for p in found}
    if len(values) != 1 or None in values:
        return None, True
    p = found[0]
    return {
        'value': values.pop(), 'basis': 'checkpoint', 'page': p['source_page'],
        'date': p['checkpoint_date'], 'label': p['source_evidence'],
    }, False


def _date_order_warning(rows):
    dates = [iso(r['transaction_date']) for r in rows]
    if len(dates) < 3 or any(d is None for d in dates):
        return False
    ascending = all(a <= b for a, b in zip(dates, dates[1:]))
    descending = all(a >= b for a, b in zip(dates, dates[1:]))
    return not ascending and not descending


def _chain_candidate(rows, opening, closing):
    """Evaluate a candidate ledger orientation without changing stored order."""
    ordered = list(rows)
    missing_balance = sum(cents(r['running_balance_decimal']) is None for r in ordered)
    adjacent_checked = []
    for previous, current in zip(ordered, ordered[1:]):
        a = cents(previous['running_balance_decimal'])
        b = cents(current['running_balance_decimal'])
        amount = cents(current['amount_decimal'])
        if a is not None and b is not None and amount is not None:
            adjacent_checked.append((a + amount) == b)
        else:
            adjacent_checked.append(None)

    opening_check = None
    if opening is not None and ordered:
        amount = cents(ordered[0]['amount_decimal'])
        balance = cents(ordered[0]['running_balance_decimal'])
        if amount is not None and balance is not None:
            opening_check = opening['value'] + amount == balance

    closing_check = None
    if closing is not None and ordered:
        last_balance = cents(ordered[-1]['running_balance_decimal'])
        if last_balance is not None:
            closing_check = last_balance == closing['value']

    checked = [x for x in adjacent_checked if x is not None]
    passed = sum(x is True for x in checked)
    checked_count = len(checked)
    all_adjacent = len(adjacent_checked) == max(0, len(ordered) - 1) and all(x is True for x in adjacent_checked)
    full = bool(
        ordered and missing_balance == 0 and all_adjacent
        and opening is not None and opening_check is True
        and closing is not None and closing_check is True
    )
    # Prefer complete candidates, then more exact checks; source order wins ties.
    dates = [iso(r['transaction_date']) for r in ordered]
    chronological_ascending = bool(dates) and all(d is not None for d in dates) and all(
        a <= b for a, b in zip(dates, dates[1:])
    )
    boundary_score = int(opening_check is True) + int(closing_check is True)
    score = (int(full), passed + boundary_score, boundary_score, -missing_balance, int(chronological_ascending))
    return {
        'rows': ordered, 'adjacent_checks': adjacent_checked,
        'opening_check': opening_check, 'closing_check': closing_check,
        'checked': checked_count, 'passed': passed,
        'missing_balance': missing_balance, 'full': full, 'score': score,
    }


def evaluate(doc, run, rows, checkpoints, issues, latest):
    rows = list(rows or [])
    checkpoints = list(checkpoints or [])
    start, end = iso(doc['statement_start']), iso(doc['statement_end'])
    current = bool(latest and run and run['id'] == latest)
    if not current:
        start = end = None
    span_known = bool(start and end and start <= end)

    totals_valid = True
    credits = debits = 0
    bad_rows = dates_bad = 0
    for r in rows:
        n = cents(r['amount_decimal'])
        expected_direction = 'credit' if n is not None and n > 0 else 'debit' if n is not None and n < 0 else 'unknown'
        if n is None or r['currency'] != 'BRL' or r['direction'] != expected_direction:
            totals_valid = False
            bad_rows += 1
        elif n > 0:
            credits += n
        elif n < 0:
            debits -= n
        d = iso(r['transaction_date'])
        if not d or (span_known and not start <= d <= end):
            dates_bad += 1

    reasons = []
    if bad_rows:
        reasons.append(f'{bad_rows} movimentação(ões) com valor, moeda ou sinal incompatível; totais indisponíveis.')
    if dates_bad:
        reasons.append(f'{dates_bad} movimentação(ões) sem data válida ou fora do período declarado.')
    if not span_known:
        reasons.append('Período documental não confirmado para esta versão.')
    if not current:
        reasons.append('Versão histórica ou alternativa: não representa o estado atual do documento.')

    opening, op_conflict = _checkpoint(checkpoints, 'opening', start, end, span_known)
    closing, cl_conflict = _checkpoint(checkpoints, 'closing', start, end, span_known)
    if op_conflict or cl_conflict:
        reasons.append('Checkpoint inicial/final ambíguo, inválido ou sem vínculo seguro com o período.')

    # Try both ledger orientations, but preserve original source_order in storage/UI.
    candidates = [_chain_candidate(rows, opening, closing)]
    if len(rows) > 1:
        candidates.append(_chain_candidate(list(reversed(rows)), opening, closing))
    selected = max(enumerate(candidates), key=lambda item: (item[1]['score'], -item[0]))[1]
    chain = selected['rows']
    checked = selected['checked']
    passed = selected['passed']
    failed = checked - passed
    source_order_chain_complete = bool(candidates[0]['full'])
    chain_complete = bool(selected['full'])
    chain_orientation = 'source' if selected is candidates[0] else 'reverse'
    opening_check = selected['opening_check']
    closing_check = selected['closing_check']

    date_order_warning = _date_order_warning(rows)
    if date_order_warning:
        reasons.append('As datas apresentam mudança de sequência no PDF. A ordem física original foi preservada e os saldos foram conferidos nessa ordem.')

    first_balance = cents(chain[0]['running_balance_decimal']) if chain else None
    first_amount = cents(chain[0]['amount_decimal']) if chain else None
    last_balance = cents(chain[-1]['running_balance_decimal']) if chain else None
    if opening is None and not op_conflict and first_balance is not None and first_amount is not None:
        inferred = first_balance - first_amount
        opening = {
            'value': inferred, 'basis': 'derived', 'page': chain[0]['source_page'],
            'date': chain[0]['transaction_date'],
            'label': 'Saldo após a primeira movimentação menos seu valor',
        }
        reasons.append('Saldo inicial deduzido da primeira movimentação; não é saldo de abertura explicitamente informado.')
    if closing is None and not cl_conflict and last_balance is not None:
        closing = {
            'value': last_balance, 'basis': 'running_balance', 'page': chain[-1]['source_page'],
            'date': chain[-1]['transaction_date'],
            'label': 'Saldo da última movimentação',
        }
        reasons.append('Saldo final de referência é o da última movimentação, não um checkpoint independente de encerramento.')

    boundary_mismatch = opening_check is False or closing_check is False
    if failed:
        reasons.append(f'{failed} de {checked} verificações de saldo apresentam diferença exata em centavos.')
    calc = opening['value'] + credits - debits if opening and totals_valid and rows else None
    diff = calc - closing['value'] if calc is not None and closing else None
    if diff:
        reasons.append('Saldo calculado menos saldo de referência difere de zero.')
    if not rows:
        reasons.append('Nenhuma movimentação disponível para validar o documento.')
    if not opening or not closing:
        reasons.append('Não há evidência suficiente dos dois saldos para uma conferência completa.')
    if issues:
        reasons.append(f'{issues} pendência(s) aberta(s) nesta extração.')
    if doc['status'] != 'reconciled':
        reasons.append('O estado do documento ainda não é conciliado.')

    if failed or boundary_mismatch or (diff is not None and diff != 0):
        status = 'divergent'
    elif not run or not rows or not totals_valid or diff is None:
        status = 'insufficient'
    elif not current or not span_known or dates_bad or issues or run['status'] != 'completed':
        status = 'review'
    elif doc['status'] != 'reconciled':
        status = 'review'
    elif opening['basis'] != 'checkpoint' or closing['basis'] != 'checkpoint':
        status = 'partial'
    elif date_order_warning:
        status = 'balanced_with_warning'
    else:
        status = 'balanced'

    def display(x):
        return {**x, 'value': money(x['value'])} if x else None

    return {
        'status': status, 'extraction_run_id': run['id'] if run else None,
        'current_run': current,
        'period_start': start.isoformat() if span_known else None,
        'period_end': end.isoformat() if span_known else None,
        'finished_at': run['finished_at'] if run else None,
        'transactions': len(rows), 'open_issues': issues,
        'opening': display(opening), 'closing': display(closing),
        'credits': money(credits) if totals_valid and rows else None,
        'debits': money(debits) if totals_valid and rows else None,
        'calculated': money(calc), 'difference': money(diff),
        'pairs_checked': checked, 'pairs_passed': passed,
        'opening_check_passed': opening_check is True,
        'closing_check_passed': closing_check is True,
        'chain_complete': chain_complete,
        'source_order_chain_complete': source_order_chain_complete,
        'chain_orientation': chain_orientation,
        'date_order_warning': date_order_warning,
        'bad_rows': bad_rows, 'dates_bad': dates_bad, 'reasons': reasons,
    }
