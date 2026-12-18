"""R5 authenticated additive endpoints."""
from fastapi import APIRouter, Depends, File, UploadFile, Form, HTTPException
from fastapi.responses import Response
import accounting_r5 as r5
import balance86 as bal
import exports


def build_router(runtime):
    router=APIRouter(prefix='/api/evolution')
    @router.post('/companies/{company}/accumulated/preview')
    def preview(company:str,chart:str=Form(...),current:UploadFile=File(...),previous:UploadFile=File(...),u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN');return r5.conversion(c,u,company,chart,current.file.read(bal.MAX_BYTES+1),previous.file.read(bal.MAX_BYTES+1))
    @router.post('/companies/{company}/accumulated/confirm')
    def confirm(company:str,chart:str=Form(...),token:str=Form(...),current:UploadFile=File(...),previous:UploadFile=File(...),u=Depends(runtime.auth)):
        if len(token)!=64:raise HTTPException(400,'Token de conferência inválido.')
        with runtime.db() as c:
            c.execute('BEGIN IMMEDIATE');return r5.conversion(c,u,company,chart,current.file.read(bal.MAX_BYTES+1),previous.file.read(bal.MAX_BYTES+1),token)
    @router.get('/layout-library')
    def library(u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN');return r5.catalog(c,u)
    @router.get('/companies/{company}/templates/{segment}')
    def template(company:str,segment:str,chart:str,u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN');return r5.template(c,u,company,chart,segment)
    @router.post('/companies/{company}/exports/{batch}/neutral')
    def neutral(company:str,batch:str,u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN IMMEDIATE');data=r5.neutral_export(c,u,company,batch);runtime.audit(c,u,company,None,'accounting_export_downloaded',{'batch_id':batch,'format':'neutral-v1'});return Response(exports.canonical(data),media_type='application/json',headers={'Content-Disposition':f'attachment; filename="escritura_{batch[:10]}_neutral.json"'})
    return router,{}
