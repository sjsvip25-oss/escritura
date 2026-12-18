"""Read-only operational overview, scoped to the authenticated company owner."""
import company_access as ca
from datetime import date
from calendar import monthrange
import re
from engine import Invalid

def competence_bounds(month):
    if month is None: return None, None
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month): raise Invalid("Competência inválida. Use AAAA-MM.")
    y,m=map(int,month.split("-"))
    if y<1: raise Invalid("Competência inválida.")
    return date(y,m,1).isoformat(), date(y,m,monthrange(y,m)[1]).isoformat()

def consultation_date(value):
    """Canonicalize an ISO or Brazilian calendar date, never guess a month."""
    if not isinstance(value, str):
        raise Invalid("Informe as datas inicial e final do período.")
    value = value.strip()
    br = re.fullmatch(r"([0-9]{2})/([0-9]{2})/([0-9]{4})", value)
    if br:
        value = '-'.join(reversed(br.groups()))
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise Invalid("Data inválida. Use DD/MM/AAAA ou AAAA-MM-DD.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise Invalid("Data inválida no intervalo de consulta.")


def consultation_bounds(value=None, date_from=None, date_to=None):
    if date_from is not None or date_to is not None:
        start, end = consultation_date(date_from), consultation_date(date_to)
        if value is not None and consultation_bounds(value) != (start, end):
            raise Invalid("O período informado diverge da competência recebida. Selecione novamente as datas.")
    elif value is None:
        return None, None
    else:
        value = value.strip()
        if re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value):
            return competence_bounds(value)
        # Legacy ISO range, or Brazilian dates copied from a calendar.
        parts = re.split(r"\s+(?:até|a)\s+", value, flags=re.IGNORECASE)
        if len(parts) == 1:
            parts = value.split('/')
        if len(parts) != 2:
            raise Invalid("Período inválido. Selecione as datas inicial e final no calendário.")
        start, end = map(consultation_date, parts)
    if start > end:
        raise Invalid("Data inicial posterior à final.")
    return start, end


def consultation_key(value=None, date_from=None, date_to=None):
    start, end = consultation_bounds(value, date_from, date_to)
    if start is None:
        return None
    month = start[:7]
    return month if competence_bounds(month) == (start, end) else start + '/' + end


from extrato_engine.profiles import FILENAME_ALIASES


def overview(c, actor, company, bank=None, page=1, page_size=100, status=None, q=None, competence=None):
    ca.require(c,actor,company)
    start,end=consultation_bounds(competence)
    args = (company, actor, actor, ca.shared(c,company), bank, bank)
    # The same ownership and active-bank checks as the document API.
    cte = '''WITH scoped AS (
      SELECT d.*, k.code bank_code,k.label bank_label FROM ei_statement_documents d
      JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
      JOIN companies e ON e.id=d.company_id JOIN banks k ON k.id=d.bank_id AND k.company=d.company_id
      WHERE d.company_id=? AND (d.created_by=? AND b.created_by=? OR ?)
        AND e.active=1 AND k.active=1 AND (? IS NULL OR d.bank_id=?)
    ), docs AS (
      SELECT * FROM scoped WHERE (? IS NULL OR (statement_start>=? AND statement_end<=?
      AND statement_start<=statement_end AND date(statement_start)=statement_start AND date(statement_end)=statement_end))
    ), latest AS (
      SELECT d.*, (SELECT r.id FROM ei_extraction_runs r WHERE r.document_id=d.id AND r.method!='ai_recovery'
      ORDER BY r.started_at DESC,r.id DESC LIMIT 1) run_id FROM docs d
    ), counts AS (
      SELECT d.id, COUNT(t.id) transactions,
      COUNT(CASE WHEN a.id IS NOT NULL THEN 1 END) approved
      FROM latest d LEFT JOIN ei_extracted_transactions t ON d.status='reconciled' AND t.extraction_run_id=d.run_id
      LEFT JOIN ei_accounting_entries a ON a.transaction_id=t.id AND a.decision_status='approved'
      GROUP BY d.id
    ) '''
    args += (start,start,end)
    totals = dict(c.execute(cte+'''SELECT COUNT(*) documents,
      COALESCE(SUM(CASE WHEN status='reconciled' THEN 1 ELSE 0 END),0) reconciled,
      COALESCE(SUM(CASE WHEN status IN ('review_required','incomplete','failed') THEN 1 ELSE 0 END),0) attention,
      COALESCE(SUM(CASE WHEN status IN ('uploaded','queued','processing') THEN 1 ELSE 0 END),0) processing,
      COALESCE(SUM(CASE WHEN status='reconciled' THEN transactions-approved ELSE 0 END),0) pending,
      COALESCE(SUM(CASE WHEN status='reconciled' THEN approved ELSE 0 END),0) approved
      FROM latest JOIN counts USING(id)''', args).fetchone())
    where = ''' WHERE (? IS NULL OR d.status=?) AND (? IS NULL OR instr(lower(d.original_filename||' '||COALESCE(d.institution,'')||' '||d.bank_code),lower(?))>0) '''
    filters=(status,status,q,q)
    matched = totals['documents'] if status is None and q is None else c.execute(
        cte+'SELECT COUNT(*) FROM docs d'+where,args+filters).fetchone()[0]
    # Count transaction details only for the filtered page. Totals above
    # intentionally cover the full period, independent of the search.
    page_cte = cte + ", page_docs AS (SELECT * FROM latest d" + where + """
        ORDER BY d.created_at DESC,d.id DESC LIMIT ? OFFSET ?)
    """
    documents = [dict(r) for r in c.execute(page_cte+'''SELECT d.id,d.original_filename,d.status,d.created_at,d.created_by,d.institution,d.page_count,
      d.statement_start,d.statement_end,d.bank_id,d.bank_code,d.bank_label,d.media_type,
      COUNT(t.id) transactions, COUNT(a.id) approved
      FROM page_docs d LEFT JOIN ei_extracted_transactions t ON t.extraction_run_id=d.run_id
      LEFT JOIN ei_accounting_entries a ON a.transaction_id=t.id AND a.decision_status='approved'
      GROUP BY d.id ORDER BY d.created_at DESC,d.id DESC''',args+filters+(page_size,(page-1)*page_size))]
    result={'totals':totals,'documents':documents,'limit':page_size,'page':page,'matched':matched}
    if competence is not None:
        # Unknown or overlapping periods are not silently attributed to a month.
        # They remain visible in the unrestricted queue.
        uncertain=c.execute(cte+'''SELECT COUNT(*) FROM scoped WHERE
          (statement_start IS NULL OR statement_end IS NULL OR date(statement_start) IS NULL OR date(statement_end) IS NULL
           OR date(statement_start)!=statement_start OR date(statement_end)!=statement_end OR statement_start>statement_end
           OR (statement_start<=? AND statement_end>=? AND (statement_start<? OR statement_end>?)))''',args+(end,start,start,end)).fetchone()[0]
        result['overlapping_documents']=[dict(r) for r in c.execute(cte+'''SELECT id,original_filename,bank_id,bank_code,media_type,statement_start,statement_end FROM scoped WHERE
          statement_start<=? AND statement_end>=? AND statement_start<=statement_end
          AND date(statement_start)=statement_start AND date(statement_end)=statement_end
          AND (statement_start<? OR statement_end>?) ORDER BY created_at DESC,id DESC LIMIT 25''',args+(end,start,start,end))]
        result['scope']={'competence':competence,'start':start,'end':end,'uncertain_documents':uncertain,'basis':'document_period'}
    return result


def layout_catalog():
    # Profile presence is not a claim of real-statement homologation.
    names = {'bb':'Banco do Brasil','caixa':'Caixa Econômica','sisprime':'Sisprime','pagseguro':'PagBank / PagSeguro',
             'mercado_pago':'Mercado Pago','itau':'Itaú','c6':'C6 Bank'}
    return [{'id':p,'name':names.get(p,p.title()),'status':'Perfil cadastrado',
             'validation':'Amostra Sisprime validada na fase 3.1' if p=='sisprime' else 'Homologação por layout pendente'}
            for p in sorted({v for _,v in FILENAME_ALIASES},key=lambda p:names.get(p,p.title()).lower())]
