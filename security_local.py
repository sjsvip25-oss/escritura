"""Local bootstrap without creating a plaintext password file."""
import getpass, os, sys, warnings
from pathlib import Path

def initial_password(data, validator):
    configured = os.environ.get('ESCRITURA_PASSWORD')
    if configured: return validator(configured)
    old = Path(data) / 'senha-local.txt'
    if old.is_file():
        print('Senha legada encontrada. Entre e altere a senha do administrador.', flush=True)
        return old.read_text(encoding='utf-8').strip()
    if not sys.stdin.isatty():
        raise RuntimeError('Primeiro acesso: execute o inicializador em um terminal ou configure ESCRITURA_PASSWORD de forma segura.')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        try:
            value = getpass.getpass('Crie a senha inicial (12 a 200 caracteres): ')
            confirmation = getpass.getpass('Confirme a senha inicial: ')
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt):
            raise RuntimeError('Configuração de senha cancelada; nenhuma senha gravada.') from None
    if value != confirmation: raise RuntimeError('As senhas não coincidem. Reinicie a configuração.')
    return validator(value)
