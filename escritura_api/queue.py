"""Additive HTTP endpoints for durable extraction jobs."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, StrictInt, StrictStr
from job_queue import enqueue, public, visible
from document_engine import DocumentEngine, DocumentEngineError

class ExtractionJobInput(BaseModel):
    request_key: StrictStr = Field(min_length=16,max_length=100,pattern=r'^[a-zA-Z0-9_-]+$')
    force_ocr_pages: list[StrictInt] = Field(default_factory=list,max_length=500)
    profile_override: StrictStr | None = Field(default=None,max_length=50)


def build_router(runtime):
    router=APIRouter()
    @router.post('/api/queue/documents/{document_id}',status_code=202)
    def enqueue_extraction(document_id:str,body:ExtractionJobInput,u=Depends(runtime.auth)):
        try:
            with runtime.db() as c:
                return enqueue(c,DocumentEngine(c,runtime.PDF_STORAGE),document_id,u,body.request_key,body.force_ocr_pages,body.profile_override)
        except DocumentEngineError as exc: raise HTTPException(exc.status_code,str(exc)) from None

    @router.get('/api/queue/jobs/{job_id}')
    def get_queue_job(job_id:str,u=Depends(runtime.auth)):
        try:
            with runtime.db() as c:
                row=c.execute('SELECT * FROM ei_work_queue WHERE id=?',(job_id,)).fetchone()
                return public(visible(c,DocumentEngine(c,runtime.PDF_STORAGE),row,u),c)
        except DocumentEngineError as exc: raise HTTPException(exc.status_code,str(exc)) from None

    @router.get('/api/queue/jobs')
    def list_queue_jobs(u=Depends(runtime.auth)):
        with runtime.db() as c:
            engine=DocumentEngine(c,runtime.PDF_STORAGE); out=[]
            for row in c.execute('SELECT * FROM ei_work_queue WHERE actor=? ORDER BY created_at DESC,id DESC LIMIT 100',(u,)):
                try: out.append(public(visible(c,engine,row,u),c))
                except DocumentEngineError: continue
            return out
    return router,{}
