"""Explicit LAN launch with optional mDNS; never binds all interfaces."""
import os, ipaddress, socket, subprocess
from pathlib import Path
from contextlib import contextmanager
from run_phase2 import main as serve

NAME='escritura.local.'

def private(ip):
    try: a=ipaddress.IPv4Address(ip)
    except ValueError: return False
    return any(a in ipaddress.IPv4Network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16'))

def addresses():
    found=set()
    try: found.update(x[4][0] for x in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET))
    except OSError: pass
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',9)); found.add(s.getsockname()[0])
    except OSError: pass
    return sorted(x for x in found if private(x))

def choose_address(ips):
    if len(ips)==1: return ips[0]
    if not ips: raise RuntimeError('Nenhum IPv4 privado encontrado. Confira a conexao LAN.')
    for i,ip in enumerate(ips,1): print(f'{i} - {ip}')
    choice=input('Selecione a interface LAN: ').strip()
    if not choice.isdigit() or not 1<=int(choice)<=len(ips): raise RuntimeError('Interface invalida.')
    return ips[int(choice)-1]

@contextmanager
def announce(host,scheme):
    z=None; info=None; registered=False
    try:
        from zeroconf import Zeroconf, ServiceInfo, IPVersion
        z=Zeroconf(interfaces=[host],ip_version=IPVersion.V4Only)
        kind='_https._tcp.local.' if scheme=='https' else '_http._tcp.local.'
        info=ServiceInfo(kind,'Escritura Inteligente.'+kind,addresses=[socket.inet_aton(host)],port=8765,server=NAME,properties={'path':'/'})
        z.register_service(info,allow_name_change=False); registered=True
        print(f'mDNS anunciado: {scheme}://{NAME.rstrip(".")}:8765/',flush=True)
    except Exception as exc:
        print(f'mDNS indisponivel: {exc}. Use o IPv4 ou DNS interno.',flush=True)
    try: yield
    finally:
        if z is not None:
            try:
                if registered: z.unregister_service(info)
            finally: z.close()

def firewall(host):
    if os.name!='nt': return
    if input('Solicitar autorizacao administrativa para firewall privado? [s/N]: ').strip().lower()!='s': return
    script=Path(__file__).with_name('CONFIGURAR_FIREWALL_MDNS.ps1')
    # PowerShell receives script path via environment, not interpolated user input.
    env=dict(os.environ,ESCRITURA_FW_SCRIPT=str(script),ESCRITURA_FW_IP=host)
    cmd="Start-Process powershell.exe -Verb RunAs -Wait -ArgumentList @('-NoProfile','-File', ('\"'+$env:ESCRITURA_FW_SCRIPT+'\"'), '-IP', $env:ESCRITURA_FW_IP)"
    result=subprocess.run(['powershell.exe','-NoProfile','-Command',cmd],env=env)
    if result.returncode: print('Firewall nao configurado; consulte o administrador.')

def main():
    host=choose_address(addresses()); print('IPv4 selecionado:',host)
    mode=input('1 - HTTPS (recomendado) | 2 - HTTP (somente testes): ').strip()
    os.environ.update(ESCRITURA_HOST=host,ESCRITURA_PORT='8765',ESCRITURA_ALLOW_NETWORK='1')
    for k in ('ESCRITURA_TLS_CERT','ESCRITURA_TLS_KEY','ESCRITURA_ALLOW_INSECURE_LAN','ESCRITURA_SECURE_COOKIE'): os.environ.pop(k,None)
    if mode=='1':
        cert=Path(input('Certificado PEM: ').strip().strip('"')).expanduser().resolve(); key=Path(input('Chave PEM: ').strip().strip('"')).expanduser().resolve()
        if not cert.is_file() or not key.is_file(): raise SystemExit('Certificado/chave ausente.')
        os.environ.update(ESCRITURA_TLS_CERT=str(cert),ESCRITURA_TLS_KEY=str(key),ESCRITURA_SECURE_COOKIE='1'); scheme='https'
    elif mode=='2':
        print('HTTP sem criptografia: nao use senhas ou dados reais. Nao publique na internet.')
        if input('Digite ACEITO HTTP: ').strip()!='ACEITO HTTP': raise SystemExit('Cancelado.')
        os.environ['ESCRITURA_ALLOW_INSECURE_LAN']='1'; scheme='http'
    else: raise SystemExit('Opcao invalida.')
    firewall(host)
    print(f'Alternativa por IP: {scheme}://{host}:8765/ (HTTPS exige certificado compativel)',flush=True)
    with announce(host,scheme): serve()

if __name__=='__main__': main()
