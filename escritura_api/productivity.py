"""R4 endpoints. Existing accounting routes and approvals are unchanged."""
from typing import Literal
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, StrictBool, StrictInt, StrictStr, ConfigDict
import productivity as p

Stage=Literal['documents','reconciliation','review','exports','closing']
class StrictBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
class Preferences(StrictBody):
    mode: Literal['simple','expert']
    usage_opt_in: StrictBool
class Assignment(StrictBody):
    stage: Stage
    assignee: StrictStr = Field(min_length=1,max_length=100)
    due_date: StrictStr = Field(pattern=r'^\d{4}-\d{2}-\d{2}$')
    revision: StrictInt | None = Field(default=None,ge=1)
class Status(StrictBody):
    status: Literal['pending','in_progress','done']
    revision: StrictInt = Field(ge=1)
class Visit(StrictBody):
    module: Literal['productivity','companies','documents','reconciliation','review','exports','closing','chart']


def build_router(runtime):
    router=APIRouter(prefix='/api/productivity')
    @router.get('/preferences')
    def prefs(u=Depends(runtime.auth)):
        with runtime.db() as c: return p.preferences(c,u)
    @router.put('/preferences')
    def save_prefs(body:Preferences,u=Depends(runtime.auth)):
        with runtime.db() as c: return p.set_preferences(c,u,body.mode,body.usage_opt_in)
    @router.get('/companies/{company}/months/{month}')
    def panel(company:str,month:str,u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN'); return p.dashboard(c,u,company,month)
    @router.put('/companies/{company}/months/{month}/tasks')
    def assign(company:str,month:str,body:Assignment,u=Depends(runtime.auth)):
        with runtime.db() as c: return p.save_task(c,u,company,month,body,runtime.audit)
    @router.patch('/companies/{company}/tasks/{task_id}')
    def status(company:str,task_id:str,body:Status,u=Depends(runtime.auth)):
        with runtime.db() as c: return p.change_status(c,u,company,task_id,body,runtime.audit)
    @router.post('/companies/{company}/usage')
    def usage(company:str,body:Visit,u=Depends(runtime.auth)):
        with runtime.db() as c: return p.track(c,u,company,body.module)
    @router.get('/companies/{company}/months/{month}/metrics')
    def metrics(company:str,month:str,u=Depends(runtime.auth)):
        with runtime.db() as c:
            c.execute('BEGIN'); return p.metrics(c,u,company,month)
    return router,{}
