"""HTTP routes: layouts. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    DocumentStorageError = runtime.DocumentStorageError
    File = runtime.File
    Path = runtime.Path
    Response = runtime.Response
    UploadFile = runtime.UploadFile
    auth = runtime.auth
    bank_layouts = runtime.bank_layouts
    db = runtime.db
    hashlib = runtime.hashlib
    json = runtime.json
    org = runtime.org

    @router.get('/api/bank-layouts')
    def custom_layouts(organization:str|None=None,u=Depends(auth)):
        with db() as c:return org.list_layouts(c,u,organization) if organization is not None else bank_layouts.list_layouts(c,u)

    @router.post('/api/bank-layouts')
    def import_layout(body:dict,organization:str|None=None,u=Depends(auth)):
        with db() as c:return org.save(c,u,organization,body.get('layout')) if organization is not None else bank_layouts.save(c,u,body.get('layout'))

    @router.get('/api/bank-layouts/{layout_id}/{version}')
    def get_layout(layout_id:str,version:int,organization:str|None=None,u=Depends(auth)):
        with db() as c:
            if organization is not None:
                r=org.get(c,u,organization,layout_id,version);return {'layout':json.loads(r['spec']),'history':org.history(c,u,organization,layout_id,version)}
            r=bank_layouts.get(c,u,layout_id,version)
            return {'layout':json.loads(r['spec']),'history':bank_layouts.history(c,u,layout_id,version)}

    @router.get('/api/bank-layouts/{layout_id}/{version}/download')
    def download_layout(layout_id:str,version:int,organization:str|None=None,u=Depends(auth)):
        with db() as c:r=org.get(c,u,organization,layout_id,version) if organization is not None else bank_layouts.get(c,u,layout_id,version);spec=r['spec']
        return Response(spec,media_type='application/json',headers={'Content-Disposition':f'attachment; filename="{layout_id}_v{version}.eslayout"'})

    @router.post('/api/bank-layouts/{layout_id}/{version}/test')
    def test_layout(layout_id:str,version:int,file:UploadFile=File(...),organization:str|None=None,u=Depends(auth)):
        import tempfile
        from document_storage import inspect_pdf
        from extrato_engine.pdf_source import load_pdf
        try:
            with db() as c:
                r=org.get(c,u,organization,layout_id,version,org.CONTRIBUTE) if organization is not None else bank_layouts.get(c,u,layout_id,version)
                spec=bank_layouts.validate(r['spec'])
            raw=file.file.read(10*1024*1024+1)
            bank_layouts.require(0<len(raw)<=10*1024*1024,'PDF de teste deve ter até 10 MiB.')
            with tempfile.TemporaryDirectory(prefix='ei-layout-') as folder:
                path=Path(folder)/'sample.pdf';path.write_bytes(raw)
                try:
                    count=inspect_pdf(path,max_pages=min(30,runtime.PDF_STORAGE.max_pages))
                    pages,_=load_pdf(str(path))
                    bank_layouts.require(len(pages)==count,'Cobertura física divergente.')
                    parsed=bank_layouts.parse_pages(spec,pages)
                except (DocumentStorageError,ValueError) as e:
                    if isinstance(e,bank_layouts.LayoutError):raise
                    raise bank_layouts.LayoutError('PDF inválido ou não pôde ser extraído.') from e
            with db() as c:
                if organization is not None:return org.test_record(c,u,organization,layout_id,version,parsed)
                return bank_layouts.test_record(c,u,layout_id,version,hashlib.sha256(raw).hexdigest(),parsed)
        finally:file.file.close()

    @router.post('/api/bank-layouts/{layout_id}/{version}/activate')
    def activate_layout(layout_id:str,version:int,body:dict,organization:str|None=None,u=Depends(auth)):
        with db() as c:
            if organization is not None:org.activate(c,u,organization,layout_id,version,body.get('test_id'),body.get('confirmed'))
            else:bank_layouts.activate(c,u,layout_id,version,body.get('test_id'),body.get('confirmed'))
        return {'active':True}

    @router.post('/api/bank-layouts/{layout_id}/{version}/deactivate')
    def deactivate_layout(layout_id:str,version:int,organization:str|None=None,u=Depends(auth)):
        with db() as c:
            if organization is not None:org.deactivate(c,u,organization,layout_id,version)
            else:bank_layouts.deactivate(c,u,layout_id,version)
        return {'active':False}

    return router, {'activate_layout': activate_layout, 'custom_layouts': custom_layouts, 'deactivate_layout': deactivate_layout, 'download_layout': download_layout, 'get_layout': get_layout, 'import_layout': import_layout, 'test_layout': test_layout}
