import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VENV_DIR = os.path.join(BASE_DIR, "venv")
VENV_PYTHON = (
    os.path.join(VENV_DIR, "Scripts", "python.exe")
    if os.name == "nt"
    else os.path.join(VENV_DIR, "bin", "python")
)
VENV_PYTHONW = (
    os.path.join(VENV_DIR, "Scripts", "pythonw.exe")
    if os.name == "nt"
    else VENV_PYTHON
)
REQ_FILE = os.path.join(BASE_DIR, "requirements.txt")
BOT_SCRIPT = os.path.join(BASE_DIR, "bot.py")
TEACH_SCRIPT = os.path.join(BASE_DIR, "teach_agent.py")
IK_LOG = os.path.join(BASE_DIR, "ik_agent.log")


def ensure_environment_ready(status_callback=None) -> str:
    """Ensures venv and dependencies exist so a new user can just click Run."""
    if not os.path.exists(VENV_PYTHON):
        if status_callback:
            status_callback("First-time setup: Creating virtual environment...")
        subprocess.run([sys.executable, "-m", "venv", VENV_DIR], check=True)

    check = subprocess.run(
        [VENV_PYTHON, "-c", "import cv2, numpy, ppadb, rapidocr_onnxruntime, psutil"],
        capture_output=True,
    )
    if check.returncode != 0 and os.path.exists(REQ_FILE):
        if status_callback:
            status_callback("First-time setup: Installing required packages (1-2 mins)...")
        subprocess.run([VENV_PYTHON, "-m", "pip", "install", "-r", REQ_FILE], check=True)

    return VENV_PYTHON


def find_bluestacks_adb() -> str | None:
    """Finds HD-Adb.exe via Windows Registry or common drive letters."""
    if os.name == "nt":
        try:
            import winreg
            for key_path in [
                r"SOFTWARE\BlueStacks_nxt",
                r"SOFTWARE\WOW6432Node\BlueStacks_nxt",
            ]:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                    install_dir, _ = winreg.QueryValueEx(key, "InstallDir")
                    candidate = os.path.join(install_dir, "HD-Adb.exe")
                    if os.path.exists(candidate):
                        return candidate
        except Exception:
            pass

        for drive in ["C:", "D:", "E:", "F:"]:
            for sub in [
                r"\Program Files\BlueStacks_nxt\HD-Adb.exe",
                r"\Program Files (x86)\BlueStacks_nxt\HD-Adb.exe",
            ]:
                candidate = drive + sub
                if os.path.exists(candidate):
                    return candidate
    return "adb"


def try_auto_connect_adb(adb_port: str = "5555") -> str:
    """Connects BlueStacks ADB automatically via Registry/drive lookup or existing daemon."""
    adb_bin = find_bluestacks_adb()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    if adb_bin:
        try:
            res = subprocess.run(
                [adb_bin, "connect", f"127.0.0.1:{adb_port}"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=flags,
            )
            out = (res.stdout + res.stderr).strip()
            if out:
                return out
        except Exception:
            pass

    # Verify if existing ADB daemon on port 5037 already sees the BlueStacks device
    try:
        from ppadb.client import Client as AdbClient
        devs = AdbClient(host="127.0.0.1", port=5037).devices()
        if devs:
            return f"Connected to {devs[0].serial} via active ADB daemon (port 5037)."
    except Exception:
        pass

    return "No active ADB device detected yet — make sure BlueStacks is open with ADB enabled."


class IKAgentDashboard:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("IK-Agent Control Panel — Infinity Kingdom")
        self.root.geometry("820x580")
        self.root.configure(bg="#12141a")
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.bot_proc: subprocess.Popen | None = None
        self.teach_proc: subprocess.Popen | None = None
        self.log_pos = 0

        self._build_ui()
        self._bootstrap_async()
        self._poll_status_and_logs()

    def _build_ui(self) -> None:
        header = tk.Frame(self.root, bg="#1a1d26", pady=12, padx=16)
        header.pack(fill=tk.X)

        tk.Label(
            header,
            text="IK-Agent • Autonomous Infinity Kingdom Farmer",
            font=("Segoe UI", 14, "bold"),
            fg="#ffffff",
            bg="#1a1d26",
        ).pack(side=tk.LEFT)

        self.status_badge = tk.Label(
            header,
            text="CHECKING ENV...",
            font=("Segoe UI", 9, "bold"),
            fg="#f59e0b",
            bg="#2b261a",
            padx=10,
            pady=4,
        )
        self.status_badge.pack(side=tk.RIGHT)

        settings = tk.Frame(self.root, bg="#12141a", pady=10, padx=16)
        settings.pack(fill=tk.X)

        tk.Label(settings, text="ADB Port:", fg="#cbd5e1", bg="#12141a", font=("Segoe UI", 10)).pack(side=tk.LEFT)
        self.adb_port_var = tk.StringVar(value="5555")
        tk.Entry(
            settings,
            textvariable=self.adb_port_var,
            width=7,
            bg="#1e222d",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(6, 16))

        self.use_vision_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            settings,
            text="Ollama Vision Eyes",
            variable=self.use_vision_var,
            fg="#cbd5e1",
            bg="#12141a",
            selectcolor="#1e222d",
            activebackground="#12141a",
            activeforeground="#ffffff",
            font=("Segoe UI", 10),
        ).pack(side=tk.LEFT)

        self.vision_model_var = tk.StringVar(value="moondream")
        tk.Entry(
            settings,
            textvariable=self.vision_model_var,
            width=15,
            bg="#1e222d",
            fg="#ffffff",
            insertbackground="#ffffff",
            relief=tk.FLAT,
        ).pack(side=tk.LEFT, padx=(6, 16))

        tk.Button(
            settings,
            text="Connect BlueStacks ADB",
            command=self.connect_adb_clicked,
            bg="#2563eb",
            fg="#ffffff",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        controls = tk.Frame(self.root, bg="#12141a", pady=6, padx=16)
        controls.pack(fill=tk.X)

        self.btn_start_bot = tk.Button(
            controls,
            text="▶  Start Auto-Farming Bot",
            command=self.start_bot,
            bg="#16a34a",
            fg="#ffffff",
            font=("Segoe UI", 10, "bold"),
            relief=tk.FLAT,
            padx=14,
            pady=8,
            cursor="hand2",
        )
        self.btn_start_bot.pack(side=tk.LEFT, padx=(0, 8))

        self.btn_stop_bot = tk.Button(
            controls,
            text="■  Stop Bot",
            command=self.stop_bot,
            bg="#dc2626",
            fg="#ffffff",
            font=("Segoe UI", 10, "bold"),
            relief=tk.FLAT,
            padx=14,
            pady=8,
            state=tk.DISABLED,
            cursor="hand2",
        )
        self.btn_stop_bot.pack(side=tk.LEFT, padx=(0, 16))

        self.btn_learner = tk.Button(
            controls,
            text="👁  Start Gameplay Learner",
            command=self.toggle_learner,
            bg="#0284c7",
            fg="#ffffff",
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            padx=12,
            pady=8,
            cursor="hand2",
        )
        self.btn_learner.pack(side=tk.LEFT, padx=(0, 8))

        tk.Button(
            controls,
            text="↺ Reset Brain",
            command=self.reset_brain_clicked,
            bg="#334155",
            fg="#e2e8f0",
            font=("Segoe UI", 10),
            relief=tk.FLAT,
            padx=10,
            pady=8,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        self.stats_var = tk.StringVar(value="Stats: Waiting for first cycle...")
        tk.Label(
            self.root,
            textvariable=self.stats_var,
            font=("Consolas", 9),
            fg="#94a3b8",
            bg="#181b23",
            anchor="w",
            padx=16,
            pady=6,
        ).pack(fill=tk.X, padx=16, pady=(6, 0))

        self.log_box = scrolledtext.ScrolledText(
            self.root,
            bg="#0d0f14",
            fg="#e2e8f0",
            font=("Consolas", 9),
            relief=tk.FLAT,
            padx=10,
            pady=10,
            state=tk.DISABLED,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)

    def append_log(self, msg: str) -> None:
        self.log_box.configure(state=tk.NORMAL)
        self.log_box.insert(tk.END, msg.rstrip() + "\n")
        self.log_box.see(tk.END)
        self.log_box.configure(state=tk.DISABLED)

    def _bootstrap_async(self) -> None:
        def worker():
            try:
                ensure_environment_ready(
                    status_callback=lambda s: self.root.after(0, lambda: self.append_log(f"[SETUP] {s}"))
                )
                adb_msg = try_auto_connect_adb(self.adb_port_var.get().strip())
                self.root.after(0, lambda: self.append_log(f"[ADB] {adb_msg}"))
                self.root.after(0, lambda: self._set_badge("READY", "#22c55e", "#14291e"))
            except Exception as e:
                self.root.after(0, lambda: self.append_log(f"[ERROR] Setup failed: {e}"))
                self.root.after(0, lambda: self._set_badge("SETUP ERROR", "#ef4444", "#2d1619"))

        threading.Thread(target=worker, daemon=True).start()

    def _set_badge(self, text: str, fg: str, bg: str) -> None:
        self.status_badge.configure(text=text, fg=fg, bg=bg)

    def connect_adb_clicked(self) -> None:
        msg = try_auto_connect_adb(self.adb_port_var.get().strip())
        self.append_log(f"[ADB] {msg}")

    def start_bot(self, reset_first: bool = False) -> None:
        if self.bot_proc and self.bot_proc.poll() is None:
            return

        try_auto_connect_adb(self.adb_port_var.get().strip())
        py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
        cmd = [py_exe, BOT_SCRIPT]
        if reset_first:
            cmd.append("--reset-brain")
        if self.use_vision_var.get():
            cmd.extend(["--vision-model", self.vision_model_var.get().strip() or "moondream"])
        else:
            cmd.append("--no-vision")

        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.bot_proc = subprocess.Popen(cmd, cwd=BASE_DIR, creationflags=flags)
        self.btn_start_bot.configure(state=tk.DISABLED)
        self.btn_stop_bot.configure(state=tk.NORMAL)
        self._set_badge("FARMING ACTIVE", "#22c55e", "#14291e")
        self.append_log("[UI] Started Autonomous Farming Bot.")

    def stop_bot(self) -> None:
        if self.bot_proc and self.bot_proc.poll() is None:
            self.bot_proc.terminate()
            try:
                self.bot_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.bot_proc.kill()
        self.bot_proc = None
        self.btn_start_bot.configure(state=tk.NORMAL)
        self.btn_stop_bot.configure(state=tk.DISABLED)
        self._set_badge("STOPPED", "#94a3b8", "#1e222d")
        self.append_log("[UI] Stopped Farming Bot.")

    def toggle_learner(self) -> None:
        if self.teach_proc and self.teach_proc.poll() is None:
            self.teach_proc.terminate()
            self.teach_proc = None
            self.btn_learner.configure(text="👁  Start Gameplay Learner", bg="#0284c7")
            self.append_log("[UI] Stopped Background Gameplay Learner.")
        else:
            py_exe = VENV_PYTHONW if os.path.exists(VENV_PYTHONW) else sys.executable
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            self.teach_proc = subprocess.Popen([py_exe, TEACH_SCRIPT], cwd=BASE_DIR, creationflags=flags)
            self.btn_learner.configure(text="👁  Stop Gameplay Learner", bg="#0369a1")
            self.append_log("[UI] Started Background Gameplay Learner (watching manual play).")

    def reset_brain_clicked(self) -> None:
        if messagebox.askyesno("Reset Brain", "Reset agent_brain.json back to default priorities?"):
            was_running = self.bot_proc is not None and self.bot_proc.poll() is None
            if was_running:
                self.stop_bot()
            py_exe = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            subprocess.run(
                [py_exe, "-c", "from brain_lock import reset_brain; reset_brain()"],
                cwd=BASE_DIR,
            )
            self.append_log("[UI] Brain reset to agent_brain.default.json.")
            if was_running:
                self.start_bot()

    def _poll_status_and_logs(self) -> None:
        if os.path.exists(IK_LOG):
            try:
                with open(IK_LOG, "r", encoding="utf-8", errors="ignore") as f:
                    f.seek(self.log_pos)
                    new_text = f.read()
                    self.log_pos = f.tell()
                if new_text:
                    self.append_log(new_text)
            except OSError:
                pass

        brain_path = os.path.join(BASE_DIR, "agent_brain.json")
        if os.path.exists(brain_path):
            try:
                with open(brain_path, "r", encoding="utf-8") as f:
                    st = json.load(f).get("stats", {})
                self.stats_var.set(
                    f"Cycles: {st.get('cycles', 0)} | Upgrades: {st.get('upgrades_started', 0)} | "
                    f"Troops: {st.get('troops_trained', 0)} | Research: {st.get('research_started', 0)} | "
                    f"Farmed: {st.get('resources_farmed', 0)} | Gnomes: {st.get('gnomes_hunted', 0)}"
                )
            except Exception:
                pass

        if self.bot_proc and self.bot_proc.poll() is not None:
            self.bot_proc = None
            self.btn_start_bot.configure(state=tk.NORMAL)
            self.btn_stop_bot.configure(state=tk.DISABLED)
            self._set_badge("EXITED", "#f59e0b", "#2b261a")

        self.root.after(1500, self._poll_status_and_logs)

    def on_close(self) -> None:
        self.stop_bot()
        if self.teach_proc and self.teach_proc.poll() is None:
            self.teach_proc.terminate()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = IKAgentDashboard(root)
    root.mainloop()