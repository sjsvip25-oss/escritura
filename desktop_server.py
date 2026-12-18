"""Windows desktop controller for the existing local Escritura web server.

The web application remains unchanged. This process only supervises the
official run_phase2 launcher and opens the existing browser UI.
"""
from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import traceback
import urllib.request
import sys
import time
import tkinter as tk
from tkinter import messagebox, filedialog
import webbrowser

APP_TITLE = "Escritura Inteligente Server"
HOST = "127.0.0.1"
PORT = 8765
URL = f"http://{HOST}:{PORT}/"


def user_root() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "SONE" / "EscrituraInteligente" if base else Path.home() / ".local" / "share" / "SONE" / "EscrituraInteligente"


def settings_path() -> Path:
    return user_root() / "server-settings.json"


def load_settings() -> dict:
    try:
        value = json.loads(settings_path().read_text(encoding="utf-8"))
        if isinstance(value, dict) and isinstance(value.get("data_dir"), str):
            return value
    except (OSError, ValueError):
        pass
    return {}


def data_directory() -> Path:
    configured = load_settings().get("data_dir")
    if configured:
        return Path(configured).expanduser().resolve()
    # Keep data outside the install directory. Existing legacy data is not
    # silently moved; if present, continue using it to avoid creating an
    # apparently empty second database during an upgrade.
    executable_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    legacy = executable_dir / "dados"
    if (legacy / "base.sqlite3").is_file():
        return legacy
    return user_root() / "dados"


def save_settings(data_dir: Path) -> None:
    target = settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps({"data_dir": str(data_dir.resolve())}, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(target)


def bundled_tesseract() -> Path | None:
    """Locate the private OCR runtime shipped beside the frozen application."""
    if getattr(sys, "frozen", False):
        runtime_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = runtime_root / "tesseract" / "tesseract.exe"
    else:
        candidate = Path(__file__).resolve().parent / "packaging" / "tesseract" / "tesseract.exe"
    if candidate.is_file():
        return candidate
    discovered = shutil.which("tesseract")
    return Path(discovered).resolve() if discovered else None


def _server_process(stop_event, ready_event, data_dir: str, log_path: str) -> None:
    # All runtime data is redirected to the user's data directory, never the
    # PyInstaller bundle or Program Files installation directory.
    os.environ["ESCRITURA_DATA"] = data_dir
    # Preserve an explicitly configured legacy document store; otherwise colocate it with the database.\n    os.environ.setdefault("ESCRITURA_DOCUMENTS", str(Path(data_dir) / "documentos_originais"))
    # The desktop manager is intentionally local-only; ignore inherited LAN overrides.
    os.environ["ESCRITURA_HOST"] = HOST
    os.environ["ESCRITURA_PORT"] = str(PORT)
    ocr_binary = bundled_tesseract()
    if ocr_binary:
        os.environ["TESSERACT_CMD"] = str(ocr_binary)
        os.environ["TESSDATA_PREFIX"] = str(ocr_binary.parent / "tessdata")
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8", errors="replace", buffering=1) as log:
        sys.stdout = log
        sys.stderr = log
        try:
            from run_phase2 import main
            main(stop_event=stop_event, ready_event=ready_event)
        except BaseException:
            import traceback
            traceback.print_exc()
            raise


class ServerManager:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("560x390")
        self.root.minsize(500, 340)
        self.data_dir = data_directory()
        self.log_path = self.data_dir / "server.log"
        self.process = None
        self.stop_event = None
        self.ready_event = None
        self.opened_browser = False

        tk.Label(root, text="Escritura Inteligente", font=("Segoe UI", 18, "bold")).pack(pady=(18, 2))
        tk.Label(root, text="Gerenciador do servidor local", font=("Segoe UI", 10)).pack(pady=(0, 12))

        self.status = tk.StringVar(value="Servidor parado")
        tk.Label(root, textvariable=self.status, font=("Segoe UI", 11, "bold")).pack(pady=5)

        buttons = tk.Frame(root)
        buttons.pack(pady=10)
        self.start_button = tk.Button(buttons, text="Iniciar servidor", width=18, command=self.start)
        self.start_button.grid(row=0, column=0, padx=5, pady=4)
        self.stop_button = tk.Button(buttons, text="Parar servidor", width=18, command=self.stop, state=tk.DISABLED)
        self.stop_button.grid(row=0, column=1, padx=5, pady=4)
        tk.Button(buttons, text="Abrir sistema", width=18, command=self.open_system).grid(row=1, column=0, padx=5, pady=4)
        tk.Button(buttons, text="Abrir pasta de dados", width=18, command=self.open_data).grid(row=1, column=1, padx=5, pady=4)
        tk.Button(buttons, text="Selecionar pasta de dados", width=38, command=self.choose_data).grid(row=2, column=0, columnspan=2, padx=5, pady=4)

        self.data_label = tk.StringVar(value=f"Dados: {self.data_dir}")
        tk.Label(root, textvariable=self.data_label, wraplength=520, justify="left", anchor="w").pack(fill="x", padx=18, pady=(0, 5))
        self.address = tk.StringVar(value=URL)
        tk.Label(root, textvariable=self.address, fg="#2457a7").pack(pady=(2, 8))
        tk.Label(root, text="Registro de inicialização", anchor="w").pack(fill="x", padx=18)
        self.log_view = tk.Text(root, height=8, state=tk.DISABLED, wrap=tk.WORD, font=("Consolas", 8))
        self.log_view.pack(fill="both", expand=True, padx=18, pady=(3, 12))

        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(300, self.refresh)

    def start(self):
        if self.process and self.process.is_alive():
            return
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            save_settings(self.data_dir)
            ctx = multiprocessing.get_context("spawn")
            self.stop_event = ctx.Event()
            self.ready_event = ctx.Event()
            self.process = ctx.Process(
                target=_server_process,
                args=(self.stop_event, self.ready_event, str(self.data_dir), str(self.log_path)),
                name="EscrituraServerBackend",
            )
            self.process.start()
            self.status.set("Iniciando servidor...")
            self.start_button.configure(state=tk.DISABLED)
            self.stop_button.configure(state=tk.NORMAL)
            self.opened_browser = False
        except Exception as exc:
            self.status.set("Falha ao iniciar")
            messagebox.showerror(APP_TITLE, f"Não foi possível iniciar o servidor:\n{exc}")

    def stop(self, quiet: bool = False) -> bool:
        if not self.process:
            return True
        if self.process.is_alive() and self.stop_event:
            self.status.set("Encerrando servidor com segurança...")
            self.stop_event.set()
            self.process.join(timeout=25)
        if self.process.is_alive():
            self.status.set("O servidor ainda está encerrando. Os dados foram preservados.")
            if not quiet:
                messagebox.showwarning(APP_TITLE, "O servidor não confirmou o encerramento. Aguarde e tente novamente. O processo não será encerrado à força.")
            return False
        self.process.join(timeout=0)
        self.process = None
        self.stop_event = None
        self.ready_event = None
        self.status.set("Servidor parado")
        self.start_button.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)
        return True

    def open_system(self):
        if self.is_ready():
            webbrowser.open(URL)
        else:
            messagebox.showinfo(APP_TITLE, "Inicie o servidor antes de abrir o sistema.")

    def choose_data(self):
        selected = filedialog.askdirectory(title="Selecione a pasta que contém base.sqlite3", initialdir=str(self.data_dir))
        if not selected:
            return
        candidate = Path(selected).expanduser().resolve()
        if not (candidate / "base.sqlite3").is_file():
            if not messagebox.askyesno(APP_TITLE, "Esta pasta não contém base.sqlite3. Deseja utilizá-la para uma instalação nova?"):
                return
        if self.process and self.process.is_alive():
            messagebox.showwarning(APP_TITLE, "Pare o servidor antes de alterar a pasta de dados.")
            return
        self.data_dir = candidate
        self.log_path = self.data_dir / "server.log"
        save_settings(self.data_dir)
        self.data_label.set(f"Dados: {self.data_dir}")
        self.refresh_log()

    def open_data(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(self.data_dir))
        else:
            webbrowser.open(self.data_dir.as_uri())

    def is_ready(self) -> bool:
        try:
            with urllib.request.urlopen(URL + "static/product.json", timeout=0.5) as response:
                product = json.loads(response.read().decode("utf-8"))
                return response.status == 200 and product.get("name") == "Escritura Inteligente"
        except (OSError, ValueError, KeyError):
            return False

    def refresh(self):
        if self.process and self.process.is_alive():
            if self.ready_event and self.ready_event.is_set():
                self.status.set(f"Servidor ativo — {URL}")
                self.start_button.configure(state=tk.DISABLED)
                self.stop_button.configure(state=tk.NORMAL)
                if not self.opened_browser:
                    webbrowser.open(URL)
                    self.opened_browser = True
            else:
                self.status.set("Iniciando servidor...")
        elif self.process:
            code = self.process.exitcode
            self.process.join(timeout=0)
            self.process = None
            self.stop_event = None
            self.ready_event = None
            self.status.set(f"Servidor encerrado (código {code})")
            self.start_button.configure(state=tk.NORMAL)
            self.stop_button.configure(state=tk.DISABLED)
        else:
            self.status.set("Servidor parado")
        self.refresh_log()
        self.root.after(700, self.refresh)

    def refresh_log(self):
        try:
            lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-14:]
            text = "\n".join(lines)
        except OSError:
            text = "O log será criado quando o servidor for iniciado."
        self.log_view.configure(state=tk.NORMAL)
        self.log_view.delete("1.0", tk.END)
        self.log_view.insert(tk.END, text)
        self.log_view.configure(state=tk.DISABLED)

    def close(self):
        if self.process and self.process.is_alive():
            if not messagebox.askyesno(APP_TITLE, "Deseja parar o servidor e fechar o gerenciador?"):
                return
            if not self.stop():
                return
        self.root.destroy()


def self_test() -> int:
    """Smoke-test the frozen resources, supervised web server, and Portuguese OCR runtime."""
    report = Path(tempfile.gettempdir()) / "EscrituraServer-selftest.log"
    server_thread = None
    stop_event = None
    try:
        with tempfile.TemporaryDirectory(prefix="escritura-selftest-") as temporary:
            data = Path(temporary) / "dados"
            os.environ["ESCRITURA_DATA"] = str(data)
            os.environ["ESCRITURA_DOCUMENTS"] = str(data / "documentos_originais")
            os.environ["ESCRITURA_PORT"] = "18765"
            binary = bundled_tesseract()
            if not binary:
                raise RuntimeError("Executável Tesseract não foi empacotado.")
            os.environ["TESSERACT_CMD"] = str(binary)
            os.environ["TESSDATA_PREFIX"] = str(binary.parent / "tessdata")
            result = subprocess.run(
                [str(binary), "--list-langs"],
                cwd=str(binary.parent),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode != 0 or "por" not in (result.stdout or ""):
                raise RuntimeError(f"Modelo OCR português indisponível. stdout={result.stdout!r}; stderr={result.stderr!r}")

            from run_phase2 import main as run_server
            stop_event = threading.Event()
            ready_event = threading.Event()
            server_thread = threading.Thread(
                target=run_server,
                kwargs={"stop_event": stop_event, "ready_event": ready_event},
                name="EscrituraServerSmokeTest",
                daemon=True,
            )
            server_thread.start()
            if not ready_event.wait(timeout=60):
                raise RuntimeError("O backend não ficou pronto em 60 segundos.")
            with urllib.request.urlopen("http://127.0.0.1:18765/static/index.html", timeout=10) as response:
                if response.status != 200 or "html" not in response.headers.get("Content-Type", "").lower():
                    raise RuntimeError(f"Interface web respondeu inesperadamente: HTTP {response.status}.")
            stop_event.set()
            server_thread.join(timeout=30)
            if server_thread.is_alive():
                raise RuntimeError("O backend não encerrou após o sinal gracioso de parada.")
        report.write_text("OK: servidor FastAPI, interface web, encerramento gracioso e OCR português disponíveis.", encoding="utf-8")
        return 0
    except BaseException:
        if stop_event is not None:
            stop_event.set()
        if server_thread is not None:
            server_thread.join(timeout=10)
        report.write_text(traceback.format_exc(), encoding="utf-8")
        return 1

def main() -> None:
    multiprocessing.freeze_support()
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    root = tk.Tk()
    ServerManager(root)
    root.mainloop()


if __name__ == "__main__":
    main()
