"""Windows bootstrap using only the standard library until dependencies are ready."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

BASE = Path(__file__).resolve().parent

def probe(command):
    try:
        return subprocess.run([*command, '-c', 'import sys; assert (3,11) <= sys.version_info[:2] <= (3,13)'], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False

def choose_python():
    known = Path(os.environ.get('LOCALAPPDATA', '')) / 'Python/pythoncore-3.12-64/python.exe'
    candidates = [[str(known)], ['py','-3.12'], ['py','-3.11'], ['py','-3.13'], ['python']]
    for candidate in candidates:
        if probe(candidate):
            return candidate
    raise RuntimeError('Python 3.11 a 3.13 nao localizado. Caminho preferencial: ' + str(known))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--ia', action='store_true')
    parser.add_argument('--rede', action='store_true')
    parser.add_argument('--backup', action='store_true')
    parser.add_argument('--diagnostico', action='store_true')
    args = parser.parse_args()
    os.chdir(BASE)
    # Bootstrap interpreter is selected by the batch file, not by PATH alone.
    command = choose_python()
    version = subprocess.check_output([*command,'-c','import sys; print(str(sys.version_info.major)+str(sys.version_info.minor))'], text=True).strip()
    env = BASE / ('.venv' + version)
    exe = env / 'Scripts/python.exe'
    print('Python:', command, '| Ambiente:', env, flush=True)
    if args.diagnostico:
        print('Ambiente existente e executavel:', probe([str(exe)]), flush=True)
        return
    if not probe([str(exe)]):
        if env.exists():
            # Never delete an existing environment automatically.
            import uuid
            old = env.with_name(env.name + '.invalido-' + uuid.uuid4().hex[:8])
            env.rename(old)
            print('Ambiente anterior preservado em:', old, flush=True)
        subprocess.run([*command,'-m','venv',str(env)], check=True)
    subprocess.run([str(exe), 'prepare_windows.py', *(['--force'] if args.force else [])], check=True)
    if args.force: return
    if args.backup:
        subprocess.run([str(exe),'maintenance.py','backup'],check=True)
    else:
        if not args.rede and not args.ia:
            choice=input('1 - Individual (padrao) | 2 - Rede escritura.local: ').strip()
            if choice not in ('','1','2'): raise RuntimeError('Opcao invalida.')
            args.rede=choice=='2'
        if args.rede:
            try:
                subprocess.run([str(exe),'-c','import zeroconf'],check=True,capture_output=True)
            except subprocess.CalledProcessError:
                result=subprocess.run([str(exe),'-m','pip','install','-r','requirements-mdns.txt'])
                if result.returncode: print('mDNS nao instalado; acesso por IP continua disponivel.',flush=True)
        subprocess.run([str(exe),'network_launcher.py' if args.rede else 'iniciar_com_ia.py' if args.ia else 'run_phase2.py'],check=True)

if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print('ERRO:', exc, file=sys.stderr, flush=True)
        raise SystemExit(1)
