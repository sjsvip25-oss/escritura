"""Compatibility launcher for the unified application."""
import runpy
import os
import sys
from pathlib import Path
if __name__ == '__main__':
    base = Path(__file__).resolve().parent.parent
    sys.path.insert(0,str(base))
    os.chdir(base)
    runpy.run_path(str(base/'run_phase2.py'),run_name='__main__')
