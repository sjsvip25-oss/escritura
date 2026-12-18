"""Official local launcher. Preflight and backup precede application import."""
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


def main():
    options = server_options()
    data, database, storage, root = paths()
    with exclusive_data_lock(data):
        result = preflight(database, storage, root)
        if result: print('Backup de segurança verificado:',result,flush=True)
        if (data/'senha-local.txt').is_file(): print('ATENÇÃO: altere a senha antiga do administrador no painel.',flush=True)
        # Import before uvicorn starts so the interactive setup runs in the terminal.
        from app import app, DB, PDF_STORAGE
        from performance_engine import start_scheduler, stop_scheduler
        start_scheduler(DB, PDF_STORAGE.root)
        try:
            uvicorn.run(app, **options)
        finally:
            stop_scheduler()

if __name__ == '__main__': main()
