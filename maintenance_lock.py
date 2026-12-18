"""Cooperative exclusive lock for official startup and offline maintenance."""
from contextlib import contextmanager
from pathlib import Path
import os

@contextmanager
def exclusive_data_lock(data):
    data = Path(data).resolve(); data.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (data / '.escritura.lock').open('a+b') as handle:
        handle.seek(0, 2)
        if handle.tell() == 0: handle.write(b'0'); handle.flush()
        handle.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('Base em uso. Encerre o servidor ou a manutenção anterior.') from exc
        try: yield
        finally:
            handle.seek(0)
            if os.name == 'nt': msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
