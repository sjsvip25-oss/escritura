"""HTTP routes: balances. Business behavior retained from M.11."""
from fastapi import APIRouter


def build_router(runtime):
    router = APIRouter()
    Depends = runtime.Depends
    File = runtime.File
    UploadFile = runtime.UploadFile
    auth = runtime.auth
    balance86 = runtime.balance86
    balance861 = runtime.balance861
    balance862 = runtime.balance862
    balance863 = runtime.balance863
    db = runtime.db

    @router.get('/api/companies/{company}/balances86')
    def balance86_list(company:str,chart:str,u=Depends(auth)):
        with db() as c:return balance86.get_versions(c,u,company,chart)

    @router.post('/api/companies/{company}/balances86')
    def balance86_import(company:str,chart:str,month:str,file:UploadFile=File(...),u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            return balance86.save(c,u,company,chart,month,file.file.read(balance86.MAX_BYTES+1))

    @router.get('/api/companies/{company}/balances86/{ident}/simulate')
    def balance86_simulate(company:str,ident:str,mode:str='whole',threshold:float=.80,baseline:str='unknown',fallback:str|None=None,customer:str|None=None,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN')
            return balance86.simulate(c,u,company,ident,mode,threshold,baseline,fallback,customer)

    @router.get('/api/companies/{company}/balances861/policy')
    def balance861_policy(company:str,u=Depends(auth)):
        with db() as c:return balance861.list_policy(c,u,company)

    @router.post('/api/companies/{company}/balances861/policy')
    def balance861_set_policy(company:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return balance861.set_policy(c,u,company,body)

    @router.get('/api/companies/{company}/balances861/{ident}/reconcile')
    def balance861_reconcile_preview(company:str,ident:str,u=Depends(auth)):
        with db() as c:return balance861.reconciliation(c,u,company,ident)

    @router.post('/api/companies/{company}/balances861/{ident}/reconcile')
    def balance861_reconcile(company:str,ident:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return balance861.reconcile(c,u,company,ident,body)

    @router.get('/api/companies/{company}/balances861/{ident}/coverage')
    def balance861_coverage(company:str,ident:str,review:bool=False,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN');return balance861.coverage_report(c,u,company,ident,review=review)

    @router.get('/api/companies/{company}/balances861/{ident}/compare')
    def balance861_compare(company:str,ident:str,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN');return balance861.compare_previous(c,u,company,ident)

    # Fase 8.6.2: identidade de contrapartes, sem alterar aprovações.
    @router.get('/api/companies/{company}/balances862/aliases')
    def balance862_list(company:str,chart:str,u=Depends(auth)):
        with db() as c:return balance862.list_aliases(c,u,company,chart)

    @router.get('/api/companies/{company}/balances862/history')
    def balance862_history(company:str,chart:str,u=Depends(auth)):
        with db() as c:return balance862.history(c,u,company,chart)

    @router.post('/api/companies/{company}/balances862/aliases')
    def balance862_change(company:str,chart:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return balance862.change(c,u,company,chart,body)

    # Fase 8.6.3: reservas e aplicação de lançamentos inteiros.
    @router.get('/api/companies/{company}/balances863/{ident}/reservations')
    def balance863_list(company:str,ident:str,u=Depends(auth)):
        with db() as c:return balance863.list_batches(c,u,company,ident)

    @router.post('/api/companies/{company}/balances863/{ident}/reservations')
    def balance863_reserve(company:str,ident:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return balance863.reserve(c,u,company,ident,body)

    @router.post('/api/companies/{company}/balances863/reservations/{batch}/decisions')
    def balance863_transition(company:str,batch:str,body:dict,u=Depends(auth)):
        with db() as c:
            c.execute('BEGIN IMMEDIATE');return balance863.transition(c,u,company,batch,body)

    return router, {'balance861_compare': balance861_compare, 'balance861_coverage': balance861_coverage, 'balance861_policy': balance861_policy, 'balance861_reconcile': balance861_reconcile, 'balance861_reconcile_preview': balance861_reconcile_preview, 'balance861_set_policy': balance861_set_policy, 'balance862_change': balance862_change, 'balance862_history': balance862_history, 'balance862_list': balance862_list, 'balance863_list': balance863_list, 'balance863_reserve': balance863_reserve, 'balance863_transition': balance863_transition, 'balance86_import': balance86_import, 'balance86_list': balance86_list, 'balance86_simulate': balance86_simulate}
