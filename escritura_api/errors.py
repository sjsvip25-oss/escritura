"""Central HTTP error serialization; existing wire contracts are retained."""
from fastapi.responses import JSONResponse


def detail_error(exc, status):
    return JSONResponse({'detail': str(exc)}, status_code=status)


def validation_error(fields):
    return JSONResponse({'detail': 'Dados inválidos. Confira os campos informados.', 'fields': fields}, status_code=422)


def install_error_handlers(app, runtime):
    RequestValidationError = runtime.RequestValidationError
    Invalid = runtime.Invalid
    exports = runtime.exports
    bank_layouts = runtime.bank_layouts
    reconciliation = runtime.reconciliation
    structured_import = runtime.structured_import
    AccountingError = runtime.AccountingError

    @app.exception_handler(RequestValidationError)
    async def validation_handler(req, exc):
        fields = [{'loc': list(e['loc']), 'msg': e['msg'], 'type': e['type']} for e in exc.errors()]
        return validation_error(fields)

    @app.exception_handler(Invalid)
    async def invalid_handler(req,e):return detail_error(e, 400)

    @app.exception_handler(exports.ExportError)
    async def export_error_handler(req,exc):
        return detail_error(exc, 409)

    @app.exception_handler(bank_layouts.LayoutError)
    async def layout_error(req,e):return detail_error(e, 400)

    @app.exception_handler(reconciliation.ReconciliationError)
    @app.exception_handler(structured_import.ImportError)
    async def reconciliation_error(req,exc): return detail_error(exc, 400)

    @app.exception_handler(AccountingError)
    async def accounting_error_handler(req, exc):
        return detail_error(exc, 400)

    return {name: handler for name, handler in locals().items() if name.endswith("_handler")}
