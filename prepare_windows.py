"""Install pinned dependencies on setup/update; retain installation diagnostics."""
import hashlib
from pathlib import Path
import subprocess
import sys

base = Path(__file__).resolve().parent
marker = Path(sys.prefix)/'.escritura-dependencies'
files = ['requirements-lock.txt','requirements.txt','requirements-ocr.txt']
fingerprint = hashlib.sha256(b'\0'.join((base/n).read_bytes() for n in files)).hexdigest()

def logged(args):
    with (base/'diagnostico-instalacao.log').open('a', encoding='utf-8') as log:
        log.write('\nEtapa: '+ ' '.join(args[1:])+'\n'); log.flush()
        with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace') as proc:
            for line in proc.stdout:
                print(line, end='', flush=True); log.write(line); log.flush()
            if proc.wait(): raise subprocess.CalledProcessError(proc.returncode,args)

if '--force' in sys.argv or not marker.exists() or marker.read_text().strip() != fingerprint or subprocess.run([sys.executable,'-m','pip','check'],capture_output=True).returncode:
    marker.unlink(missing_ok=True)
    logged([sys.executable,'-m','pip','install','-r',str(base/'requirements-ocr.txt')])
    logged([sys.executable,'-m','pip','check'])
    marker.write_text(fingerprint)
