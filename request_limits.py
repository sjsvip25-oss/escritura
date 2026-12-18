"""Bound upload bodies before multipart parsing, including chunked uploads."""

import re
from anyio import SpooledTemporaryFile


class UploadBodyLimitMiddleware:
    def __init__(self, app, max_bytes, pdc_bytes, excel_bytes, overhead=1024 * 1024):
        self.app = app
        self.pdf = int(max_bytes) + overhead
        self.pdc = int(pdc_bytes) + overhead
        self.excel = int(excel_bytes) + overhead

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") not in (
            "POST",
            "PUT",
            "PATCH",
            "DELETE",
        ):
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if re.fullmatch(r"/api/upload/[^/]+/[^/]+/?", path):
            limit = self.excel
        elif re.fullmatch(
            r"/api/companies/[^/]+/charts/(?:import-preview|activate)/?", path
        ):
            limit = self.pdc
        elif re.fullmatch(
            r"/api/reconciliation/[^/]+/import/(?:preview|confirm)/?", path
        ):
            limit = 6 * 1024 * 1024
        elif re.fullmatch(r"/api/batches/[^/]+/documents/?", path):
            limit = self.pdf
        elif re.fullmatch(r"/api/bank-layouts/[^/]+/\d+/test/?", path):
            limit = min(self.pdf, 11 * 1024 * 1024)
        elif re.fullmatch(r"/api/companies/[^/]+/balances86/?", path):
            limit = 6 * 1024 * 1024
        elif re.fullmatch(
            r"/api/evolution/companies/[^/]+/accumulated/(?:preview|confirm)/?", path
        ):
            limit = 11 * 1024 * 1024
        elif path.startswith("/api/bank-layouts"):
            limit = 256 * 1024
        elif path.startswith("/api/organizations"):
            limit = 32 * 1024
        elif path.startswith("/api/"):
            limit = 8 * 1024 * 1024
        else:
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        try:
            if int(headers.get(b"content-length", b"0")) > limit:
                return await self.reject(send)
        except ValueError:
            pass
        async with SpooledTemporaryFile(max_size=1024 * 1024, mode="w+b") as tmp:
            size = 0
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                size += len(chunk)
                if size > limit:
                    return await self.reject(send)
                await tmp.write(chunk)
                if not message.get("more_body", False):
                    break
            await tmp.seek(0)
            remaining = size
            finished = False

            async def replay():
                nonlocal remaining, finished
                if finished:
                    return await receive()
                chunk = await tmp.read(64 * 1024)
                remaining -= len(chunk)
                finished = remaining == 0
                return {
                    "type": "http.request",
                    "body": chunk,
                    "more_body": not finished,
                }

            return await self.app(scope, replay, send)

    async def reject(self, send):
        body = b'{"detail":{"code":"request_too_large","message":"O envio excede o limite permitido."}}'
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
