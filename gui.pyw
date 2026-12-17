"""翻譯機器人控制台：安裝、設定、啟動、停止都在這個視窗裡操作。

只用 Python 內建模組（tkinter / urllib），所以還沒安裝套件時也能開啟。
雙擊 gui.pyw 或「開啟翻譯機器人.bat」執行。
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
VENV_PY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW：子程式不要跳出黑色視窗
STOP_TIMEOUT_MS = 30000  # bot.py 關閉時最多花 20 秒翻完排隊中的訊息

FONT = ("Microsoft JhengHei UI", 10)
MONO = ("Consolas", 9)

# (key, 標籤, 預設值)
FIELDS = [
    ("TELEGRAM_BOT_TOKEN", "Telegram Bot Token", ""),
    ("GEMINI_API_KEY", "Gemini API Key", ""),
    ("GEMINI_MODEL", "Gemini 模型", "gemini-2.5-flash"),
    ("DEFAULT_LANG_A", "語言 A", "繁體中文"),
    ("DEFAULT_LANG_B", "語言 B", "English"),
    ("CONTEXT_MESSAGES", "上下文訊息數", "5"),
    ("REPLY_TO_ORIGINAL", "", "false"),
    ("KEEP_AWAKE", "", "true"),
]
SECRET_KEYS = {"TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY"}


# ---------- .env 讀寫 ----------

_DOUBLE_QUOTE_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v"}


def _parse_env_value(raw: str) -> str:
    """與 python-dotenv（bot.py 讀 .env 用的套件）的解析方式一致。"""
    raw = raw.strip()
    quote = raw[:1]
    if quote in ("'", '"'):
        m = re.match(quote + r"((?:\\.|[^" + quote + r"\\])*)" + quote, raw)
        if m:
            if quote == "'":
                return re.sub(r"\\([\\'])", r"\1", m[1])
            return re.sub(r"\\([\\'\"abfnrtv])", lambda e: _DOUBLE_QUOTE_ESCAPES.get(e[1], e[1]), m[1])
    return re.sub(r"\s+#.*", "", raw).rstrip()


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if not ENV_FILE.exists():
        return values
    for line in ENV_FILE.read_text("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        values[key] = _parse_env_value(val)
    return values


def write_env(values: dict[str, str]) -> None:
    known = {k for k, _, _ in FIELDS}
    extra = {k: v for k, v in read_env().items() if k not in known}  # 保留使用者手動加的設定
    lines = ["# 由 gui.pyw 產生，也可以直接編輯"]
    for k, v in {**{k: values[k] for k, _, _ in FIELDS}, **extra}.items():
        v = v.replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{k}="{v}"')
    ENV_FILE.write_text("\n".join(lines) + "\n", "utf-8")


def base_python() -> str:
    """用來建立 venv 的 Python（pythonw.exe 換成 python.exe）。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return str(exe)


# ---------- 主視窗 ----------

class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("翻譯機器人控制台")
        self.geometry("760x720")
        self.minsize(640, 560)
        self.option_add("*Font", FONT)
        style = ttk.Style(self)
        style.configure(".", font=FONT)

        self.ui_queue: queue.Queue = queue.Queue()  # 背景執行緒 → 主執行緒
        self.proc: subprocess.Popen | None = None   # 機器人程式
        self.busy = False                           # 安裝中
        self.installed = False
        self.stopping = False
        self.close_after_stop = False
        self.vars: dict[str, tk.Variable] = {}

        self._build()
        self._load_settings()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._drain_queue)
        self._check_installed()

    # ----- 版面 -----
    def _build(self) -> None:
        pad = {"padx": 10, "pady": 6}

        # 狀態列 + 主要按鈕
        top = ttk.Frame(self)
        top.pack(fill="x", **pad)
        self.status_dot = tk.Label(top, text="●", font=("Segoe UI", 16), fg="gray")
        self.status_dot.pack(side="left")
        self.status_text = ttk.Label(top, text="檢查中…", font=(FONT[0], 12, "bold"))
        self.status_text.pack(side="left", padx=(4, 0))
        self.btn_stop = ttk.Button(top, text="■ 停止", command=self.stop_bot)
        self.btn_stop.pack(side="right")
        self.btn_start = ttk.Button(top, text="▶ 啟動", command=self.start_bot)
        self.btn_start.pack(side="right", padx=6)
        self.btn_install = ttk.Button(top, text="安裝／更新套件", command=self.install)
        self.btn_install.pack(side="right")

        # 設定
        box = ttk.LabelFrame(self, text=" 設定 ")
        box.pack(fill="x", **pad)
        box.columnconfigure(1, weight=1)
        row = 0
        for key, label, default in FIELDS:
            if not label:
                continue
            ttk.Label(box, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=4)
            var = tk.StringVar(value=default)
            self.vars[key] = var
            if key == "CONTEXT_MESSAGES":
                w = ttk.Spinbox(box, from_=0, to=20, textvariable=var, width=6)
                w.grid(row=row, column=1, sticky="w", padx=4)
            else:
                w = ttk.Entry(box, textvariable=var, show="•" if key in SECRET_KEYS else "")
                w.grid(row=row, column=1, sticky="ew", padx=4)
            if key == "TELEGRAM_BOT_TOKEN":
                self.token_entry = w
                self._side_buttons(box, row, [("測試", self.test_telegram),
                                              ("開啟 BotFather", lambda: webbrowser.open("https://t.me/BotFather"))])
            elif key == "GEMINI_API_KEY":
                self.key_entry = w
                self._side_buttons(box, row, [("測試", self.test_gemini),
                                              ("取得 Key", lambda: webbrowser.open("https://aistudio.google.com/apikey"))])
            row += 1

        self.show_secret = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="顯示 Token / Key", variable=self.show_secret,
                        command=self._toggle_secret).grid(row=row, column=1, sticky="w", padx=4)
        row += 1
        self.vars["REPLY_TO_ORIGINAL"] = tk.BooleanVar(value=False)
        ttk.Checkbutton(box, text="譯文以「回覆原訊息」方式發出",
                        variable=self.vars["REPLY_TO_ORIGINAL"]).grid(row=row, column=1, sticky="w", padx=4)
        row += 1
        self.vars["KEEP_AWAKE"] = tk.BooleanVar(value=True)
        ttk.Checkbutton(box, text="機器人執行期間不讓電腦自動睡眠",
                        variable=self.vars["KEEP_AWAKE"]).grid(row=row, column=1, sticky="w", padx=4)
        row += 1

        bottom = ttk.Frame(box)
        bottom.grid(row=row, column=0, columnspan=3, sticky="ew", padx=8, pady=(6, 8))
        ttk.Button(bottom, text="儲存設定", command=self.save_settings).pack(side="left")
        self.save_hint = ttk.Label(bottom, text="", foreground="#666")
        self.save_hint.pack(side="left", padx=10)

        tip = ("第一次使用：① 按「安裝／更新套件」 ② 填入 Token 與 Key 並按「測試」"
               "③ 在 BotFather 用 /setprivacy 把機器人設成 Disable ④ 按「啟動」，再把機器人加進群組。\n"
               "群組內可用 /setlang 繁體中文 English 個別設定語言，/pause、/resume 暫停或恢復。")
        ttk.Label(self, text=tip, wraplength=720, foreground="#444", justify="left").pack(fill="x", **pad)

        # 紀錄
        logbox = ttk.LabelFrame(self, text=" 執行紀錄 ")
        logbox.pack(fill="both", expand=True, **pad)
        self.log = ScrolledText(logbox, font=MONO, height=12, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, padx=6, pady=6)
        self.log.tag_config("err", foreground="#c0392b")
        self.log.tag_config("ok", foreground="#1e8449")
        self.log.tag_config("info", foreground="#555")

    def _side_buttons(self, parent, row, buttons) -> None:
        f = ttk.Frame(parent)
        f.grid(row=row, column=2, sticky="e", padx=8)
        for text, cmd in buttons:
            ttk.Button(f, text=text, command=cmd).pack(side="left", padx=2)

    def _toggle_secret(self) -> None:
        ch = "" if self.show_secret.get() else "•"
        self.token_entry.configure(show=ch)
        self.key_entry.configure(show=ch)

    # ----- 小工具 -----
    def append_log(self, text: str, tag: str | None = None) -> None:
        if tag is None:
            low = text.lower()
            tag = "err" if (" error " in low or "traceback" in low or "exception" in low) else None
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip("\n") + "\n", tag or ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def run_in_thread(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def call_ui(self, fn, *args) -> None:
        self.ui_queue.put((fn, args))

    def _drain_queue(self) -> None:
        try:
            while True:
                fn, args = self.ui_queue.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        self.after(100, self._drain_queue)

    def refresh_state(self) -> None:
        running = self.proc is not None and self.proc.poll() is None
        if self.busy:
            dot, text = "#e67e22", "安裝中…"
        elif self.stopping:
            dot, text = "#e67e22", "正在停止…"
        elif running:
            dot, text = "#27ae60", "執行中"
        elif not self.installed:
            dot, text = "#c0392b", "尚未安裝套件"
        else:
            dot, text = "gray", "已停止"
        self.status_dot.configure(fg=dot)
        self.status_text.configure(text=text)
        self.btn_install.state(["disabled"] if (self.busy or running) else ["!disabled"])
        self.btn_start.state(["!disabled"] if (self.installed and not running and not self.busy) else ["disabled"])
        self.btn_stop.state(["!disabled"] if (running and not self.stopping) else ["disabled"])

    # ----- 設定 -----
    def _load_settings(self) -> None:
        env = read_env()
        for key, _, default in FIELDS:
            val = env.get(key, default)
            var = self.vars[key]
            if isinstance(var, tk.BooleanVar):
                var.set(val.lower() == "true")
            else:
                var.set(val)

    def _collect(self) -> dict[str, str]:
        out = {}
        for key, _, _ in FIELDS:
            var = self.vars[key]
            out[key] = ("true" if var.get() else "false") if isinstance(var, tk.BooleanVar) else str(var.get()).strip()
        return out

    def save_settings(self, quiet: bool = False) -> bool:
        values = self._collect()
        if not values["CONTEXT_MESSAGES"].isdigit():
            messagebox.showerror("設定錯誤", "上下文訊息數請填 0～20 的數字")
            return False
        if not values["DEFAULT_LANG_A"] or not values["DEFAULT_LANG_B"]:
            messagebox.showerror("設定錯誤", "語言 A、語言 B 都要填")
            return False
        write_env(values)
        running = self.proc is not None and self.proc.poll() is None
        self.save_hint.configure(text="已儲存" + ("（機器人重新啟動後才會套用）" if running else ""))
        if not quiet:
            self.append_log("設定已儲存到 .env", "ok")
        return True

    # ----- 測試 Token / Key -----
    def test_telegram(self) -> None:
        token = self.vars["TELEGRAM_BOT_TOKEN"].get().strip()
        if not token:
            messagebox.showwarning("測試", "請先填入 Telegram Bot Token")
            return
        self.append_log("測試 Telegram Token…", "info")

        def work():
            try:
                with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=15) as r:
                    data = json.load(r)
                name = data["result"]["username"]
                self.call_ui(self.append_log, f"Telegram Token 正確：機器人是 @{name}", "ok")
                self.call_ui(messagebox.showinfo, "測試成功", f"Token 正確，機器人帳號是 @{name}")
            except urllib.error.HTTPError as e:
                msg = "Token 錯誤（Telegram 不認得這個 Token）" if e.code in (401, 404) else f"HTTP {e.code}"
                self.call_ui(self.append_log, f"Telegram 測試失敗：{msg}", "err")
                self.call_ui(messagebox.showerror, "測試失敗", msg)
            except Exception as e:
                self.call_ui(self.append_log, f"Telegram 測試失敗：{e}", "err")
                self.call_ui(messagebox.showerror, "測試失敗", f"連不上 Telegram：{e}")
        self.run_in_thread(work)

    def test_gemini(self) -> None:
        key = self.vars["GEMINI_API_KEY"].get().strip()
        model = self.vars["GEMINI_MODEL"].get().strip()
        if not key:
            messagebox.showwarning("測試", "請先填入 Gemini API Key")
            return
        self.append_log(f"測試 Gemini Key 與模型 {model}…", "info")

        def work():
            req = urllib.request.Request(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
                headers={"x-goog-api-key": key})
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    json.load(r)
                self.call_ui(self.append_log, f"Gemini Key 正確，模型 {model} 可用", "ok")
                self.call_ui(messagebox.showinfo, "測試成功", f"API Key 正確，模型 {model} 可用")
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                if e.code == 404:
                    msg = f"Key 正確，但找不到模型「{model}」，請到 AI Studio 確認模型名稱"
                elif "API_KEY_INVALID" in body or e.code in (400, 401, 403):
                    msg = "API Key 錯誤或沒有權限"
                else:
                    msg = f"HTTP {e.code}"
                self.call_ui(self.append_log, f"Gemini 測試失敗：{msg}", "err")
                self.call_ui(messagebox.showerror, "測試失敗", msg)
            except Exception as e:
                self.call_ui(self.append_log, f"Gemini 測試失敗：{e}", "err")
                self.call_ui(messagebox.showerror, "測試失敗", f"連不上 Gemini：{e}")
        self.run_in_thread(work)

    # ----- 安裝 -----
    def _check_installed(self) -> None:
        def work():
            ok = False
            if VENV_PY.exists():
                r = subprocess.run([str(VENV_PY), "-c", "import telegram, httpx, dotenv"],
                                   capture_output=True, creationflags=NO_WINDOW)
                ok = r.returncode == 0
            self.call_ui(self._set_installed, ok)
        self.run_in_thread(work)

    def _set_installed(self, ok: bool) -> None:
        self.installed = ok
        if not ok:
            self.append_log("尚未安裝套件，請先按「安裝／更新套件」", "info")
        self.refresh_state()

    def install(self) -> None:
        self.busy = True
        self.refresh_state()
        self.append_log("開始安裝…", "info")

        def run(cmd) -> int:
            self.call_ui(self.append_log, "> " + " ".join(cmd), "info")
            p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 creationflags=NO_WINDOW,
                                 env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            for raw in iter(p.stdout.readline, b""):
                self.call_ui(self.append_log, raw.decode("utf-8", "replace"))
            return p.wait()

        def work():
            ok = True
            try:
                if not VENV_PY.exists():
                    ok = run([base_python(), "-m", "venv", str(ROOT / ".venv")]) == 0
                if ok:
                    ok = run([str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check",
                              "-r", str(ROOT / "requirements.txt")]) == 0
            except Exception as e:
                self.call_ui(self.append_log, f"安裝失敗：{e}", "err")
                ok = False
            self.call_ui(self._install_done, ok)
        self.run_in_thread(work)

    def _install_done(self, ok: bool) -> None:
        self.busy = False
        self.append_log("安裝完成" if ok else "安裝失敗，請看上面的訊息", "ok" if ok else "err")
        if ok:
            self._check_installed()
        else:
            self.refresh_state()

    # ----- 啟動 / 停止 -----
    def start_bot(self) -> None:
        v = self._collect()
        if not v["TELEGRAM_BOT_TOKEN"] or not v["GEMINI_API_KEY"]:
            messagebox.showwarning("無法啟動", "請先填入 Telegram Bot Token 和 Gemini API Key")
            return
        if not self.save_settings(quiet=True):
            return
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "BOT_STOP_ON_STDIN": "1"}
        for key, _, _ in FIELDS:  # 以 .env 為準，不讓系統環境變數蓋過 UI 的設定
            env.pop(key, None)
        self.proc = subprocess.Popen([str(VENV_PY), str(ROOT / "bot.py")], cwd=ROOT, env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.append_log("── 機器人啟動 ──", "ok")
        proc = self.proc

        def reader():
            for raw in iter(proc.stdout.readline, b""):
                self.call_ui(self.append_log, raw.decode("utf-8", "replace"))
            code = proc.wait()
            self.call_ui(self._bot_exited, code)
        self.run_in_thread(reader)
        self.refresh_state()

    def stop_bot(self) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.stopping = True
        self.refresh_state()
        try:
            self.proc.stdin.close()  # bot.py 讀到 EOF 就正常關機
        except OSError:
            pass
        proc = self.proc
        self.after(STOP_TIMEOUT_MS, lambda: self._force_kill(proc))

    def _force_kill(self, proc: subprocess.Popen) -> None:
        if proc.poll() is None:
            self.append_log("機器人沒有在時間內結束，強制關閉", "err")
            proc.kill()

    def _bot_exited(self, code: int) -> None:
        was_stopping = self.stopping
        self.stopping = False
        self.proc = None
        if was_stopping or code == 0:
            self.append_log("── 機器人已停止 ──", "ok")
        else:
            self.append_log(f"── 機器人意外結束（代碼 {code}），請看上面的錯誤訊息 ──", "err")
        self.refresh_state()
        if self.close_after_stop:
            self.destroy()

    def _on_close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            if not messagebox.askyesno("關閉", "機器人正在執行，關閉視窗會一起停止機器人。確定要關閉嗎？"):
                return
            self.close_after_stop = True
            self.stop_bot()
            return
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
