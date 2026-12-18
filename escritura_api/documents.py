"""HTTP routes: documents. Business behavior retained from M.11."""
from fastapi import APIRouter
from validation_models import explicit_confirmation


def build_router(runtime):
    router = APIRouter()
    BatchService = runtime.BatchService
    Depends = runtime.Depends
    DocumentEngine = runtime.DocumentEngine
    DocumentEngineError = runtime.DocumentEngineError
    DocumentStorageError = runtime.DocumentStorageError
    File = runtime.File
    FileResponse = runtime.FileResponse
    HTTPException = runtime.HTTPException
    Invalid = runtime.Invalid
    Response = runtime.Response
    UploadFile = runtime.UploadFile
    WorkflowError = runtime.WorkflowError
    auth = runtime.auth
    ca = runtime.ca
    clean = runtime.clean
    consultation_bounds = runtime.consultation_bounds
    db = runtime.db
    json = runtime.json
    now = runtime.now
    own = runtime.own
    sqlite3 = runtime.sqlite3
    uid = runtime.uid

    @router.post('/api/batches')
    def create_processing_batch(b:dict,u=Depends(auth)):
        company=clean(b.get('company_id'),80);bank=clean(b.get('bank_id'),80)
        if not company or not bank:raise Invalid('Selecione a empresa e a conta bancária.')
        try:
            with db() as c:c.execute('BEGIN IMMEDIATE');batch_id=BatchService(c).create(company,bank,u)
        except WorkflowError as exc:raise Invalid(str(exc))
        return {'id':batch_id,'status':'created'}

    @router.get('/api/batches')
    def list_processing_batches(company_id:str,u=Depends(auth)):
        with db() as c:
            own(c,u,company_id)
            return [dict(r) for r in c.execute('SELECT id,company_id,bank_id,status,document_count,created_by,created_at,updated_at FROM ei_processing_batches WHERE company_id=? AND ei_access(company_id,?,created_by) ORDER BY created_at DESC LIMIT 100',(company_id,u))]

    @router.get('/api/batches/{batch_id}')
    def get_processing_batch(batch_id,u=Depends(auth)):
        with db() as c:
            row=c.execute('SELECT b.* FROM ei_processing_batches b JOIN companies e ON e.id=b.company_id WHERE b.id=? AND ei_access(e.id,?,b.created_by) AND e.active=1',(batch_id,u)).fetchone()
            if not row:raise HTTPException(404,'Lote não encontrado.')
            result=dict(row)
            result['documents']=[dict(r) for r in c.execute('SELECT id,original_filename,content_sha256,media_type,byte_size,page_count,status,created_by,created_at FROM ei_statement_documents WHERE batch_id=? ORDER BY created_at',(batch_id,))]
            return result


    @router.post('/api/batches/{batch_id}/documents')
    async def upload_statement_document(batch_id: str, file: UploadFile = File(...), u=Depends(auth)):
        # Authorize the batch/company/bank scope before consuming disk space.
        try:
            with db() as c:
                BatchService(c).assert_can_receive_document(batch_id, u)
            # Starlette has already parsed multipart at this point. The storage
            # layer enforces the actual file-size limit while reading bounded chunks.
            stored = runtime.PDF_STORAGE.store_chunks(
                iter(lambda: file.file.read(64 * 1024), b''),
                filename=file.filename,
            )
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                doc_id = BatchService(c).add_stored_document(
                    batch_id,
                    u,
                    stored.original_filename,
                    content_sha256=stored.sha256,
                    storage_key=stored.storage_key,
                    media_type='application/pdf',
                    byte_size=stored.byte_size,
                    page_count=stored.page_count,
                )
        except DocumentStorageError as exc:
            status = 413 if exc.code == 'file_too_large' or exc.code == 'pdf_too_many_pages' else 400
            raise HTTPException(status, {'code': exc.code, 'message': str(exc)})
        except WorkflowError as exc:
            raise Invalid(str(exc))
        except sqlite3.IntegrityError as exc:
            raise Invalid('Este arquivo já foi adicionado ao lote ou o registro conflitou.') from exc
        finally:
            await file.close()
        return {
            'id': doc_id,
            'filename': stored.original_filename,
            'sha256': stored.sha256,
            'byte_size': stored.byte_size,
            'page_count': stored.page_count,
            'status': 'uploaded',
        }


    @router.post('/api/documents/{document_id}/extraction-runs')
    def create_document_extraction_run(document_id: str, body: dict | None = None, u=Depends(auth)):
        pages = (body or {}).get("force_ocr_pages", [])
        profile = (body or {}).get("profile_override")
        if profile is not None and not isinstance(profile, str):
            raise HTTPException(400, "Perfil bancário inválido.")
        if not isinstance(pages, list) or len(pages) > runtime.PDF_STORAGE.max_pages or any(type(n) is not int for n in pages):
            raise HTTPException(400, "Páginas de OCR inválidas.")
        try:
            with db() as c:
                result = DocumentEngine(c, runtime.PDF_STORAGE).extract(document_id, u, force_ocr_pages=pages, profile_override=profile)
        except DocumentEngineError as exc:
            raise HTTPException(exc.status_code, str(exc))
        return result


    @router.get('/api/documents/{document_id}')
    def get_statement_document(document_id: str, u=Depends(auth)):
        with db() as c:
            row = c.execute(
                """SELECT d.id,d.batch_id,d.company_id,d.bank_id,d.original_filename,
                          d.content_sha256,d.media_type,d.byte_size,d.page_count,
                          d.institution,d.statement_start,d.statement_end,d.status,d.created_by,d.created_at
                   FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not row:
                raise HTTPException(404, 'Documento não encontrado.')
            return dict(row)


    @router.get('/api/documents/{document_id}/file')
    def download_statement_document_original(document_id: str, u=Depends(auth)):
        with db() as c:
            row = c.execute(
                """SELECT d.storage_key,d.media_type,d.original_filename FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not row:
                raise HTTPException(404, 'Documento não encontrado.')
            try:
                original_path = runtime.PDF_STORAGE.resolve(row["storage_key"])
            except DocumentStorageError as exc:
                raise HTTPException(404, 'Arquivo original não encontrado.') from exc
            c.execute(
                """INSERT INTO ei_audit_events
                   (id,company_id,batch_id,document_id,actor,event_type,detail_json,occurred_at)
                   SELECT ?,company_id,batch_id,id,?,'document_original_opened','{}',?
                   FROM ei_statement_documents WHERE id=?""",
                (uid(), u, now(), document_id),
            )
        return FileResponse(original_path, media_type=row['media_type'], **({'filename':row['original_filename']} if row['media_type']!='application/pdf' else {}))


    @router.get('/api/documents/{document_id}/pages/{page_number}/preview')
    def preview_statement_page(document_id:str,page_number:int,u=Depends(auth)):
        """Render a bounded PNG instead of embedding an active PDF in the app."""
        import fitz
        import math
        with db() as c:
            row=c.execute("""SELECT d.storage_key,d.page_count,d.media_type FROM ei_statement_documents d
              JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id JOIN companies e ON e.id=d.company_id
              JOIN banks k ON k.id=d.bank_id AND k.company=d.company_id
              WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1""",(document_id,u)).fetchone()
            if not row:raise HTTPException(404,'Documento não encontrado.')
            if row['media_type']!='application/pdf':raise HTTPException(400,'Prévia visual disponível apenas para PDF; baixe o original.')
            if not 1<=page_number<=(row['page_count'] or 0):raise HTTPException(404,'Página não encontrada.')
            try: path=runtime.PDF_STORAGE.resolve(row['storage_key'])
            except DocumentStorageError as exc:raise HTTPException(404,'Arquivo original não encontrado.') from exc
        try:
            with fitz.open(str(path)) as pdf:
                if pdf.is_encrypted and not pdf.authenticate(''):raise ValueError('encrypted')
                page=pdf.load_page(page_number-1); w,h=page.rect.width,page.rect.height
                if not all(math.isfinite(x) and x>0 for x in (w,h)):raise ValueError('dimensions')
                scale=min(2,1200/w,1600/h)
                if not math.isfinite(scale) or scale<=0:raise ValueError('scale')
                pix=page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False)
                if pix.width>1202 or pix.height>1602:raise ValueError('dimensions')
                return Response(pix.tobytes('png'),media_type='image/png')
        except Exception as exc:raise HTTPException(422,'Não foi possível gerar a prévia desta página.') from exc

    @router.get('/api/documents/{document_id}/pages')
    def list_statement_document_pages(
        document_id: str, extraction_run_id: str | None = None, u=Depends(auth)
    ):
        with db() as c:
            owned = c.execute(
                """SELECT 1 FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not owned:
                raise HTTPException(404, 'Documento não encontrado.')
            latest = c.execute(
                "SELECT id FROM ei_extraction_runs WHERE document_id=? AND method!='ai_recovery' ORDER BY started_at DESC LIMIT 1",
                (document_id,),
            ).fetchone()
            selected_run = extraction_run_id or (latest["id"] if latest else None)
            if selected_run:
                run = c.execute(
                    "SELECT 1 FROM ei_extraction_runs WHERE id=? AND document_id=?",
                    (selected_run, document_id),
                ).fetchone()
                if not run:
                    raise HTTPException(404, 'Processamento não encontrado.')
                return [
                    dict(row) for row in c.execute(
                        """SELECT page_number,source_mode,processing_status,
                                  warning_json,candidate_count,extracted_text_sha256
                           FROM ei_extraction_page_results
                           WHERE document_id=? AND extraction_run_id=? ORDER BY page_number""",
                        (document_id, selected_run),
                    )
                ]
            return [
                dict(row) for row in c.execute(
                    """SELECT page_number,source_mode,processing_status,
                              warning_json,candidate_count,extracted_text_sha256
                       FROM ei_document_pages WHERE document_id=? ORDER BY page_number""",
                    (document_id,),
                )
            ]


    @router.get('/api/documents/{document_id}/transactions')
    def list_statement_document_transactions(
        document_id: str,
        extraction_run_id: str | None = None,
        page: int = 1,
        page_size: int = 100,
        search: str = "",
        direction: str | None = None,
        source_page: int | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        u=Depends(auth),
    ):
        if page < 1 or page_size < 1 or page_size > 200:
            raise Invalid('Paginação inválida.')
        if len(search) > 120 or direction not in (None, 'credit', 'debit', 'unknown') or (source_page is not None and source_page < 1):
            raise Invalid('Filtros de movimentações inválidos.')
        start,end=consultation_bounds(date_from=date_from,date_to=date_to)
        with db() as c:
            owned = c.execute(
                """SELECT 1 FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not owned:
                raise HTTPException(404, 'Documento não encontrado.')
            latest = c.execute(
                """SELECT id FROM ei_extraction_runs WHERE document_id=? AND method!='ai_recovery'
                   ORDER BY started_at DESC,id DESC LIMIT 1""",
                (document_id,),
            ).fetchone()
            selected_run = extraction_run_id or (latest['id'] if latest else None)
            if not selected_run:
                return {'items': [], 'page': page, 'page_size': page_size, 'total': 0, 'document_total': 0}
            run = c.execute(
                "SELECT 1 FROM ei_extraction_runs WHERE id=? AND document_id=?",
                (selected_run, document_id),
            ).fetchone()
            if not run:
                raise HTTPException(404, 'Processamento não encontrado.')
            document_total = c.execute(
                "SELECT COUNT(*) FROM ei_extracted_transactions WHERE extraction_run_id=?", (selected_run,),
            ).fetchone()[0]
            clauses = ['extraction_run_id=?']
            params = [selected_run]
            if search.strip():
                from extrato_engine.normalize import normalize_text
                import unicodedata
                def search_key(value):
                    return ''.join(ch for ch in unicodedata.normalize('NFD', normalize_text(value or '').casefold()) if not unicodedata.combining(ch))
                c.create_function('ei_ui4_search_key', 1, search_key, deterministic=True)
                term = search_key(search)
                clauses.append("(instr(ei_ui4_search_key(normalized_description), ?) > 0 OR instr(ei_ui4_search_key(reference), ?) > 0)")
                params.extend([term, term])
            if direction is not None:
                clauses.append('direction=?')
                params.append(direction)
            if source_page is not None:
                clauses.append('source_page=?')
                params.append(source_page)
            if start is not None:
                clauses.append('transaction_date BETWEEN ? AND ?')
                params.extend([start,end])
            where = ' AND '.join(clauses)
            total = c.execute('SELECT COUNT(*) FROM ei_extracted_transactions WHERE '+where, params).fetchone()[0]
            items = [
                dict(row) for row in c.execute(
                    f"""SELECT id,source_order,transaction_date,original_description,
                              normalized_description,amount_decimal,currency,direction,
                              running_balance_decimal,counterparty,reference,source_page,
                              extraction_origin,uncertainty_json,is_candidate
                       FROM ei_extracted_transactions
                       WHERE {where} ORDER BY source_order,id LIMIT ? OFFSET ?""",
                    (*params, page_size, (page - 1) * page_size),
                )
            ]
            return {
                'extraction_run_id': selected_run,
                'items': items,
                'page': page,
                'page_size': page_size,
                'total': total,
                'document_total': document_total,
            }


    def _statement_integrity_snapshot(c, document_id, actor, extraction_run_id=None, *, require_approval=False):
        from bank_integrity import evaluate, cents, iso
        doc = c.execute("""SELECT d.id,d.batch_id,d.company_id,d.bank_id,d.created_by,d.page_count,
                d.content_sha256,d.statement_start,d.statement_end,d.status,b.created_by batch_creator
            FROM ei_statement_documents d
            JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
            JOIN companies e ON e.id=d.company_id
            JOIN banks k ON k.id=d.bank_id AND k.company=d.company_id
            WHERE d.id=? AND e.active=1 AND k.active=1""", (document_id,)).fetchone()
        mode = 'approve' if require_approval else 'read'
        if not doc or not ca.allowed(c, actor, doc['company_id'], doc['created_by'], doc['batch_creator'], mode=mode):
            raise HTTPException(404, 'Documento não encontrado ou sem permissão.')
        latest = c.execute("SELECT id FROM ei_extraction_runs WHERE document_id=? AND method!='ai_recovery' ORDER BY started_at DESC,id DESC LIMIT 1", (document_id,)).fetchone()
        latest_id = latest['id'] if latest else None
        run_id = extraction_run_id or latest_id
        run = c.execute("SELECT id,status,finished_at,warnings_json,metrics_json FROM ei_extraction_runs WHERE id=? AND document_id=?", (run_id,document_id)).fetchone() if run_id else None
        if run_id and not run:
            raise HTTPException(404, 'Processamento não encontrado.')
        rows = c.execute("""SELECT transaction_date,amount_decimal,currency,direction,running_balance_decimal,
                source_page,source_order,is_candidate,extraction_origin,original_description
            FROM ei_extracted_transactions WHERE document_id=? AND extraction_run_id=? ORDER BY source_order,id""", (document_id,run_id)).fetchall() if run else []
        checkpoints = c.execute("SELECT checkpoint_type,checkpoint_date,amount_decimal,source_page,source_evidence FROM ei_balance_checkpoints WHERE document_id=? AND extraction_run_id=? ORDER BY source_page,id", (document_id,run_id)).fetchall() if run else []
        issue_rows = c.execute("SELECT severity,category,evidence FROM ei_extraction_issues WHERE document_id=? AND extraction_run_id=? AND status='open'", (document_id,run_id)).fetchall() if run else []
        page_rows = c.execute("""SELECT page_number,source_mode,processing_status,extracted_text_sha256,candidate_count
            FROM ei_extraction_page_results WHERE document_id=? AND extraction_run_id=? ORDER BY page_number""", (document_id,run_id)).fetchall() if run else []
        integrity = evaluate(doc,run,rows,checkpoints,len(issue_rows),latest_id)

        metrics = {}
        warnings = []
        if run:
            try: metrics = json.loads(run['metrics_json'] or '{}')
            except (TypeError, ValueError): metrics = {}
            try: warnings = json.loads(run['warnings_json'] or '[]')
            except (TypeError, ValueError): warnings = []
        expected_warning = 'Mudança de direção das datas na ordem física do PDF; a ordem original será preservada.'
        page_numbers = [int(p['page_number']) for p in page_rows]
        pages_complete = (
            len(page_rows) == int(doc['page_count'] or 0)
            and page_numbers == list(range(1, int(doc['page_count'] or 0) + 1))
            and all(p['source_mode'] == 'digital_text' and p['processing_status'] == 'processed'
                    and bool(p['extracted_text_sha256']) and int(p['candidate_count'] or 0) == 0 for p in page_rows)
        )
        rows_valid = bool(rows) and all(
            not int(r['is_candidate'] or 0)
            and r['extraction_origin'] == 'digital_text'
            and r['currency'] == 'BRL'
            and cents(r['amount_decimal']) not in (None, 0)
            and cents(r['running_balance_decimal']) is not None
            and iso(r['transaction_date']) is not None
            and isinstance(r['source_page'], int) and 1 <= r['source_page'] <= int(doc['page_count'] or 0)
            for r in rows
        )
        warning_set = [str(x) for x in warnings if x]
        can_confirm = bool(
            doc['status'] == 'review_required'
            and run and run['id'] == latest_id and run['status'] == 'completed'
            and pages_complete and not issue_rows and rows_valid
            and len(rows) == int(metrics.get('persisted_transactions', -1))
            and len(rows) == int(metrics.get('parsed_transactions', -2))
            and int(metrics.get('discarded_blocks', -1)) == 0
            and not bool(metrics.get('used_generic_fallback'))
            and int(metrics.get('open_issues', -1)) == 0
            and integrity.get('date_order_warning') is True
            and integrity.get('source_order_chain_complete') is True
            and integrity.get('pairs_checked', 0) > 0
            and integrity.get('pairs_passed') == integrity.get('pairs_checked')
            and integrity.get('opening', {}).get('basis') == 'checkpoint'
            and integrity.get('closing', {}).get('basis') == 'checkpoint'
            and integrity.get('difference') == '0.00'
            and integrity.get('bad_rows') == 0 and integrity.get('dates_bad') == 0
            and warning_set == [expected_warning]
        )
        integrity['can_confirm_manual_review'] = can_confirm
        integrity['manual_review_message'] = (
            'A única ressalva é a sequência de datas impressa no PDF. A ordem original foi preservada; todas as movimentações, saldos individuais e os saldos de abertura e encerramento fecham exatamente.'
            if can_confirm else None
        )
        integrity['manual_review_blockers'] = [] if can_confirm else (
            ['A confirmação manual não está disponível: existem pendências, evidências incompletas ou divergências que precisam ser resolvidas.']
            if doc['status'] == 'review_required' else []
        )
        # A forced confirmation is a human exception to balance/completeness
        # checks, not a waiver of valid transactions, source coverage or access.
        force_blockers = []
        pending = doc['status'] in ('review_required', 'incomplete')
        if pending:
            if not run or run['id'] != latest_id or run['status'] != 'completed':
                force_blockers.append('Selecione a última extração concluída.')
            if not (page_numbers and len(page_rows) == int(doc['page_count'] or 0)
                    and page_numbers == list(range(1, int(doc['page_count'] or 0) + 1))
                    and all(p['source_mode'] in ('digital_text', 'ocr', 'mixed')
                            and p['processing_status'] in ('processed', 'review_required')
                            and p['extracted_text_sha256'] for p in page_rows)):
                force_blockers.append('Existem páginas ausentes ou sem extração utilizável.')
            if not rows or any(not str(r['original_description'] or '').strip()
                    or r['is_candidate'] or r['extraction_origin'] not in ('digital_text', 'ocr', 'manual')
                    or cents(r['amount_decimal']) in (None, 0)
                    or abs(cents(r['amount_decimal']) or 0) > 99999999999999999
                    or not isinstance(r['source_page'], int)
                    or not 1 <= r['source_page'] <= int(doc['page_count'] or 0) for r in rows):
                force_blockers.append('Existem movimentações ausentes, candidatas ou inválidas.')
            if integrity['bad_rows'] or integrity['dates_bad'] or not integrity['period_start'] or not integrity['period_end']:
                force_blockers.append('Existem datas, valores, moeda, sinal ou período inválidos.')
            if c.execute("""SELECT 1 FROM ei_extraction_issues WHERE document_id=?
                    AND (extraction_run_id=? OR extraction_run_id IS NULL) AND status='open'
                    AND severity IN ('blocking','error') LIMIT 1""", (document_id,run_id)).fetchone():
                force_blockers.append('Existem ocorrências impeditivas de extração; corrija-as antes de liberar.')
            if len(rows) != metrics.get('persisted_transactions') or len(rows) != metrics.get('parsed_transactions') or metrics.get('discarded_blocks') != 0:
                force_blockers.append('Há registros descartados ou a quantidade extraída não foi comprovada.')
            from reconciliation import excluded
            if document_id in excluded(c, actor, doc['company_id']):
                force_blockers.append('Extrato redundante confirmado; utilize o documento principal.')
        integrity['can_force_manual_review'] = bool(pending and not force_blockers)
        integrity['force_manual_review_blockers'] = force_blockers
        integrity['force_manual_review'] = None
        if run_id and doc['status'] == 'reconciled' and run_id == latest_id:
            event = c.execute("""SELECT actor,occurred_at,detail_json FROM ei_audit_events
                WHERE document_id=? AND event_type='document_manual_review_forced'
                AND json_extract(detail_json,'$.extraction_run_id')=?
                ORDER BY occurred_at DESC,id DESC LIMIT 1""", (document_id,run_id)).fetchone()
            if event:
                detail = json.loads(event['detail_json'])
                integrity['force_manual_review'] = {'actor':event['actor'], 'at':event['occurred_at'], 'reason':detail['reason']}
        return doc, run, rows, checkpoints, issue_rows, page_rows, integrity


    @router.get('/api/documents/{document_id}/integrity')
    def statement_integrity(document_id: str, extraction_run_id: str | None = None, u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN')
            *_, integrity = _statement_integrity_snapshot(c, document_id, u, extraction_run_id)
            return integrity


    @router.post('/api/documents/{document_id}/confirm-review')
    def confirm_statement_manual_review(document_id: str, body: dict, u=Depends(auth)):
        acknowledged = explicit_confirmation(body.get('acknowledged'))
        force = explicit_confirmation(body.get('force'))
        if force and not explicit_confirmation(body.get('acknowledge_override')):
            raise HTTPException(400, 'Confirme expressamente a aprovação forçada e as ressalvas da extração.')
        reason = body.get('reason')
        run_id = body.get('extraction_run_id')
        if not acknowledged:
            raise HTTPException(400, 'Confirme expressamente a leitura do PDF original e da ressalva apresentada.')
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 500:
            raise HTTPException(400, 'Informe uma justificativa de 10 a 500 caracteres para a auditoria.')
        if not isinstance(run_id, str) or not run_id:
            raise HTTPException(400, 'Versão de extração não informada. Atualize a conferência.')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            doc, run, rows, checkpoints, issue_rows, page_rows, integrity = _statement_integrity_snapshot(
                c, document_id, u, run_id, require_approval=True
            )
            if force:
                if not integrity['can_force_manual_review']:
                    raise HTTPException(409, 'A aprovação forçada não está disponível. ' + ' '.join(integrity['force_manual_review_blockers']))
            elif not integrity.get('can_confirm_manual_review'):
                raise HTTPException(409, 'A conferência manual não pode ser confirmada. Resolva as divergências ou pendências e atualize a conferência.')
            changed = c.execute("UPDATE ei_statement_documents SET status='reconciled' WHERE id=? AND status=?", (document_id,doc['status'])).rowcount
            if changed != 1:
                raise HTTPException(409, 'O estado do documento mudou. Atualize a tela antes de confirmar.')
            detail = {
                'extraction_run_id': run_id,
                'reason': reason.strip(),
                'acknowledged_warning': 'Liberação manual excepcional; não equivale à conciliação automática.' if force else 'Mudança de direção das datas na ordem física do PDF; a ordem original será preservada.',
                'transactions': len(rows),
                'opening': (integrity['opening'] or {}).get('value'),
                'credits': integrity['credits'],
                'debits': integrity['debits'],
                'closing': (integrity['closing'] or {}).get('value'),
                'difference': integrity['difference'],
                'pairs_checked': integrity['pairs_checked'],
                'pairs_passed': integrity['pairs_passed'],
                'source_sha256': doc['content_sha256'],
            }
            if force:
                detail.update({'forced': True, 'prior_status': doc['status'], 'integrity_status': integrity['status'],
                               'integrity_reasons': integrity['reasons'], 'open_issues': [dict(i) for i in issue_rows],
                               'extraction_warnings': json.loads(run['warnings_json'] or '[]')})
            event_type = 'document_manual_review_forced' if force else 'document_manual_review_confirmed'
            c.execute("INSERT INTO ei_audit_events(id,company_id,batch_id,document_id,actor,event_type,detail_json,occurred_at) VALUES(?,?,?,?,?,?,?,?)",
                      (uid(), doc['company_id'], doc['batch_id'], document_id, u, event_type, json.dumps(detail,ensure_ascii=False,sort_keys=True), now()))
            return {'ok': True, 'document_id': document_id, 'extraction_run_id': run_id,
                    'status': 'reconciled', 'next': 'accounting_review', 'forced': force}


    @router.get('/api/documents/{document_id}/extraction-runs')
    def list_document_extraction_runs(document_id: str, u=Depends(auth)):
        with db() as c:
            owned = c.execute(
                """SELECT 1 FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not owned:
                raise HTTPException(404, 'Documento não encontrado.')
            return [
                dict(row) for row in c.execute(
                    """SELECT id,method,parser_name,parser_version,profile_version_id,
                              status,started_at,finished_at,metrics_json,warnings_json,
                              supersedes_run_id
                       FROM ei_extraction_runs WHERE document_id=?
                       ORDER BY started_at DESC""",
                    (document_id,),
                )
            ]


    @router.get('/api/documents/{document_id}/issues')
    def list_document_extraction_issues(
        document_id: str,
        extraction_run_id: str | None = None,
        page: int = 1,
        page_size: int = 100,
        issue_status: str | None = None,
        severity: str | None = None,
        u=Depends(auth),
    ):
        if page < 1 or page_size < 1 or page_size > 200:
            raise Invalid('Paginação inválida.')
        if issue_status not in (None,'open','resolved','dismissed') or severity not in (None,'info','warning','error','blocking'):
            raise Invalid('Filtro de pendências inválido.')
        with db() as c:
            c.execute('BEGIN')
            owned = c.execute(
                """SELECT 1 FROM ei_statement_documents d
                   JOIN ei_processing_batches b ON b.id=d.batch_id AND b.company_id=d.company_id AND b.bank_id=d.bank_id
                   JOIN companies e ON e.id=d.company_id
                   JOIN banks k ON k.id=d.bank_id
                   WHERE d.id=? AND ei_access(e.id,?,d.created_by,b.created_by) AND e.active=1 AND k.active=1 AND k.company=d.company_id""",
                (document_id, u),
            ).fetchone()
            if not owned:
                raise HTTPException(404, 'Documento não encontrado.')
            if extraction_run_id:
                run = c.execute(
                    "SELECT id FROM ei_extraction_runs WHERE id=? AND document_id=?",
                    (extraction_run_id, document_id),
                ).fetchone()
                if not run:
                    raise HTTPException(404, 'Processamento não encontrado.')
                run_id = extraction_run_id
            else:
                latest = c.execute(
                    """SELECT id FROM ei_extraction_runs WHERE document_id=? AND method!='ai_recovery'
                       ORDER BY started_at DESC,id DESC LIMIT 1""",
                    (document_id,),
                ).fetchone()
                if not latest:
                    return {'items': [], 'page': page, 'page_size': page_size, 'total': 0}
                run_id = latest['id']
            where = 'document_id=? AND extraction_run_id=?'
            args = [document_id,run_id]
            if issue_status is not None:
                where += ' AND status=?';args.append(issue_status)
            if severity is not None:
                where += ' AND severity=?';args.append(severity)
            total = c.execute('SELECT COUNT(*) FROM ei_extraction_issues WHERE '+where,args).fetchone()[0]
            items = [
                dict(row) for row in c.execute(
                    """SELECT id,page_number,category,severity,evidence,status,
                              resolved_by,resolution,created_at,resolved_at
                       FROM ei_extraction_issues
                       WHERE """+where+" ORDER BY created_at,id LIMIT ? OFFSET ?",
                    (*args, page_size, (page - 1) * page_size),
                )
            ]
            return {
                'extraction_run_id': run_id,
                'items': items,
                'page': page,
                'page_size': page_size,
                'total': total,
            }

    return router, {'_statement_integrity_snapshot': _statement_integrity_snapshot, 'confirm_statement_manual_review': confirm_statement_manual_review, 'create_document_extraction_run': create_document_extraction_run, 'create_processing_batch': create_processing_batch, 'download_statement_document_original': download_statement_document_original, 'get_processing_batch': get_processing_batch, 'get_statement_document': get_statement_document, 'list_document_extraction_issues': list_document_extraction_issues, 'list_document_extraction_runs': list_document_extraction_runs, 'list_processing_batches': list_processing_batches, 'list_statement_document_pages': list_statement_document_pages, 'list_statement_document_transactions': list_statement_document_transactions, 'preview_statement_page': preview_statement_page, 'statement_integrity': statement_integrity, 'upload_statement_document': upload_statement_document}
