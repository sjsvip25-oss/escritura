# PyInstaller onedir build. The Inno Setup installer wraps this directory.
from pathlib import Path
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path.cwd().resolve()  # Build is invoked from the repository root
datas = [(str(ROOT / "Escritura_Inteligente" / "static"), "Escritura_Inteligente/static")]
tesseract_runtime = ROOT / "packaging" / "tesseract"
if not (tesseract_runtime / "tesseract.exe").is_file():
    raise RuntimeError("Tesseract runtime must be prepared before the PyInstaller build.")
datas.append((str(tesseract_runtime), "tesseract"))
binaries = []
hiddenimports = collect_submodules("escritura_api")

# These packages include native extensions or runtime-loaded resources.
for package in ("fitz", "rapidfuzz", "lxml", "cryptography", "pytesseract", "PIL"):
    package_datas, package_binaries, package_hidden = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hidden

a = Analysis(
    [str(ROOT / "desktop_server.py")],
    pathex=[str(ROOT), str(ROOT / "Escritura_Inteligente")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "IPython", "notebook"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="EscrituraServer",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="EscrituraServer",
)
