"""Official local launcher. Preflight and backup precede application import."""
import asyncio
import os
import ipaddress
from pathlib import Path
import uvicorn
from maintenance import paths, preflight
from maintenance_lock import exclusive_data_lock


def server_options():
    host = os.environ.get('ESCRITURA_HOST', '127.0.0.1')
    port = int(os.environ.get('ESCRITURA_PORT', '8765'))
    try: local = ipaddress.ip_address(host).is_loopback
    except ValueError: local = host.lower() == 'localhost'
    cert = os.environ.get('ESCRITURA_TLS_CERT'); key = os.environ.get('ESCRITURA_TLS_KEY')
    if bool(cert) != bool(key): raise RuntimeError('Informe certificado e chave TLS juntos.')
    if cert and (not Path(cert).is_file() or not Path(key).is_file()): raise RuntimeError('Certificado ou chave TLS ausente.')
    if not local:
        if os.environ.get('ESCRITURA_ALLOW_NETWORK') != '1': raise RuntimeError('Autorize explicitamente o acesso em rede.')
        try: address=ipaddress.IPv4Address(host)
        except ValueError: raise RuntimeError('Informe um IPv4 privado específico do servidor.') from None
        if not any(address in ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')): raise RuntimeError('Use um IPv4 privado RFC1918, nunca 0.0.0.0 ou IP público.')
        if cert and os.environ.get('ESCRITURA_SECURE_COOKIE') != '1': raise RuntimeError('TLS requer cookie seguro.')
        if not cert and (os.environ.get('ESCRITURA_ALLOW_INSECURE_LAN') != '1' or os.environ.get('ESCRITURA_SECURE_COOKIE') == '1'): raise RuntimeError('HTTP de rede sem criptografia bloqueado por padrão. Use HTTPS ou confirme o risco no inicializador de rede.')
    return dict(host=host, port=port, ssl_certfile=cert, ssl_keyfile=key, reload=False, proxy_headers=False, access_log=False)


def main(stop_event=None, ready_event=None):
    """Run the normal preflight/backup path and optionally accept a supervisor stop signal."""
    options = server_options()
    data, database, storage, root = paths()
    with exclusive_data_lock(data):
        result = preflight(database, storage, root)
        if result: print('Backup de segurança verificado:',result,flush=True)
        if (data/'senha-local.txt').is_file(): print('ATENÇÃO: altere a senha antiga do administrador no painel.',flush=True)
        # Import before the server starts so migrations and setup complete under the data lock.
        from app import app, DB, PDF_STORAGE
        from performance_engine import start_scheduler, stop_scheduler
        start_scheduler(DB, PDF_STORAGE.root)
        try:
            if stop_event is None and ready_event is None:
                # Preserve the existing CLI behavior for batch files and operators.
                uvicorn.run(app, **options)
            else:
                server = uvicorn.Server(uvicorn.Config(app, **options))

                async def supervised_serve():
                    task = asyncio.create_task(server.serve())
                    while not task.done():
                        if stop_event is not None and stop_event.is_set():
                            server.should_exit = True
                        if server.started and ready_event is not None and not ready_event.is_set():
                            ready_event.set()
                        await asyncio.sleep(0.1)
                    await task

                asyncio.run(supervised_serve())
        finally:
            stop_scheduler()


if __name__ == '__main__': main()
