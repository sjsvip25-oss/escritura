"""Reject ambiguous static paths before filesystem resolution (including Windows)."""
from starlette.staticfiles import StaticFiles
from starlette.responses import Response


class LocalStaticFiles(StaticFiles):
    async def __call__(self, scope, receive, send):
        # ASGI path is already decoded. All shipped assets use ordinary relative names.
        path=scope.get('path','')
        if ('\\' in path or ':' in path or '\x00' in path or '//' in path
                or any(part in ('.','..') for part in path.split('/'))
                or any(ord(ch)<32 for ch in path)):
            return await Response(status_code=404)(scope,receive,send)
        return await super().__call__(scope,receive,send)
