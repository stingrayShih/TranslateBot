"""End-to-end checks: the real bot.py against a local fake Telegram Bot API and fake Gemini.

Run: .venv\\Scripts\\python tests\\run_e2e.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable
CONFIG_KEYS = ["TELEGRAM_BOT_TOKEN", "GEMINI_API_KEY", "GEMINI_MODEL", "DEFAULT_LANG_A", "DEFAULT_LANG_B",
               "CONTEXT_MESSAGES", "REPLY_TO_ORIGINAL", "KEEP_AWAKE", "SETTINGS_FILE"]


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def user_msg(mid, text, chat=-100, name="小明", **extra):
    m = {"message_id": mid, "date": 0, "chat": {"id": chat, "type": "supergroup", "title": "g"},
         "from": {"id": 7, "is_bot": False, "first_name": name}, "text": text}
    if text.startswith("/"):
        m["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    m.update(extra)
    return m


class FakeServer:
    """Fake Telegram + Gemini. Records successful sendMessage payloads and Gemini prompts."""

    def __init__(self, updates, gemini=None, send=None, get_me_ok=True):
        self.updates = updates
        self.gemini = gemini or (lambda text: {"skip": False, "translation": f"T({text})"})
        self.send = send or (lambda payload, n: None)
        self.get_me_ok = get_me_ok
        self.sent: list[dict] = []
        self.prompts: list[str] = []
        self.send_attempts = 0
        self.delivered = threading.Event()
        self.lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                status, res = server.route(self.path, self.headers.get("Content-Type", ""), body)
                out = json.dumps(res).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        class Srv(ThreadingHTTPServer):
            def handle_error(self, *a):
                pass

        self.httpd = Srv(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def route(self, path, ctype, body):
        if path.startswith("/gemini/"):
            req = json.loads(body)
            system = req["systemInstruction"]["parts"][0]["text"]
            text = req["contents"][0]["parts"][0]["text"].split("Message to translate:\n", 1)[1]
            with self.lock:
                self.prompts.append(system)
            obj = self.gemini(text)
            return 200, {"candidates": [{"content": {"parts": [{"text": json.dumps(obj, ensure_ascii=False)}]}}]}
        method = path.rsplit("/", 1)[1]
        payload = json.loads(body) if "json" in ctype else {k: v[0] for k, v in parse_qs(body.decode()).items()}
        if method == "getMe":
            if not self.get_me_ok:
                return 401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
            return 200, {"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "T", "username": "fakebot"}}
        if method == "getUpdates":
            if self.updates and not self.delivered.is_set():
                ups = [{"update_id": i + 1, "message": m} for i, m in enumerate(self.updates)]
                self.delivered.set()
                return 200, {"ok": True, "result": ups}
            time.sleep(0.2)
            return 200, {"ok": True, "result": []}
        if method == "sendMessage":
            with self.lock:
                self.send_attempts += 1
                n = self.send_attempts
            override = self.send(payload, n)
            if override:
                return override
            if utf16_len(payload["text"]) > 4096:
                return 400, {"ok": False, "error_code": 400, "description": "Bad Request: message is too long"}
            with self.lock:
                self.sent.append(payload)
            return 200, {"ok": True, "result": {"message_id": 1000 + n, "date": 0,
                                                "chat": {"id": int(payload["chat_id"]), "type": "supergroup"},
                                                "text": payload["text"]}}
        return 200, {"ok": True, "result": True}

    def texts(self, prefix="小明: "):
        return [p["text"] for p in self.sent if p["text"].startswith(prefix)]


def run_bot(server: FakeServer, settings_file: Path, env_over=None, until=lambda s: False,
            stop_after_delivery: float | None = None, timeout=40):
    env = {k: v for k, v in os.environ.items() if k not in CONFIG_KEYS}
    env.update(TELEGRAM_BOT_TOKEN="1:FAKE", GEMINI_API_KEY="k", GEMINI_MODEL="m", DEFAULT_LANG_A="繁體中文",
               DEFAULT_LANG_B="English", CONTEXT_MESSAGES="5", REPLY_TO_ORIGINAL="false", KEEP_AWAKE="false",
               SETTINGS_FILE=str(settings_file), FAKE_PORT=str(server.port), BOT_STOP_ON_STDIN="1",
               PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    env.update(env_over or {})
    p = subprocess.Popen([PY, str(REPO / "tests" / "fake_runner.py")], env=env, stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out: list[str] = []
    threading.Thread(target=lambda: out.extend(l.decode("utf-8", "replace") for l in p.stdout), daemon=True).start()
    end = time.time() + timeout
    if stop_after_delivery is not None:
        server.delivered.wait(timeout)
        time.sleep(stop_after_delivery)
    else:
        while time.time() < end and p.poll() is None and not until(server):
            time.sleep(0.1)
    if p.poll() is None:
        p.stdin.close()
    try:
        code = p.wait(timeout=30)  # gui.pyw 停止後等 30 秒才強制關閉
    except subprocess.TimeoutExpired:
        p.kill()
        code = "killed"
    time.sleep(0.2)
    server.httpd.shutdown()
    return code, "".join(out)


# ---------- scenarios: each returns (ok, detail) ----------

def s_retry_after(tmp):
    def send(payload, n):
        if n == 1:
            return 429, {"ok": False, "error_code": 429, "description": "Too Many Requests: retry after 1",
                         "parameters": {"retry_after": 1}}
    srv = FakeServer([user_msg(1, "m1"), user_msg(2, "m2"), user_msg(3, "m3")], send=send)
    code, out = run_bot(srv, tmp / "s.json", until=lambda s: len(s.texts()) >= 3)
    want = ["小明: T(m1)", "小明: T(m2)", "小明: T(m3)"]
    return srv.texts() == want, f"sent={srv.texts()}"


def s_order_random_delay(tmp):
    import random
    rng = random.Random(7)

    def gemini(text):
        time.sleep(rng.random() * 0.4)
        return {"skip": False, "translation": f"T({text})"}
    msgs = [f"m{i}" for i in range(1, 9)]
    srv = FakeServer([user_msg(i, t) for i, t in enumerate(msgs, 1)], gemini=gemini)
    run_bot(srv, tmp / "s.json", until=lambda s: len(s.texts()) >= len(msgs))
    return srv.texts() == [f"小明: T({t})" for t in msgs], f"sent={srv.texts()}"


def s_drain_on_stop(tmp):
    def gemini(text):
        time.sleep(1.5)
        return {"skip": False, "translation": f"T({text})"}
    srv = FakeServer([user_msg(i, f"m{i}") for i in range(1, 5)], gemini=gemini)
    code, out = run_bot(srv, tmp / "s.json", stop_after_delivery=0.5)
    want = [f"小明: T(m{i})" for i in range(1, 5)]
    return srv.texts() == want and code == 0, f"exit={code} sent={srv.texts()}"


def s_forum_topic(tmp):
    srv = FakeServer([user_msg(1, "m1", is_topic_message=True, message_thread_id=42)])
    run_bot(srv, tmp / "s.json", until=lambda s: s.sent)
    tid = srv.sent[0].get("message_thread_id") if srv.sent else None
    return str(tid) == "42", f"message_thread_id={tid!r}"


def s_anonymous_admin(tmp):
    m = user_msg(1, "m1")
    m["from"] = {"id": 1087968824, "is_bot": True, "first_name": "Group", "username": "GroupAnonymousBot"}
    m["sender_chat"] = {"id": -100, "type": "supergroup", "title": "Admins Group"}
    srv = FakeServer([m])
    run_bot(srv, tmp / "s.json", until=lambda s: s.sent)
    got = [p["text"] for p in srv.sent]
    return got == ["Admins Group: T(m1)"], f"sent={got}"


def s_reply_to_deleted(tmp):
    def send(payload, n):
        rp = json.loads(payload.get("reply_parameters") or "{}")
        if rp and not rp.get("allow_sending_without_reply"):
            return 400, {"ok": False, "error_code": 400, "description": "Bad Request: message to be replied not found"}
    srv = FakeServer([user_msg(1, "m1")], send=send)
    run_bot(srv, tmp / "s.json", env_over={"REPLY_TO_ORIGINAL": "true"}, until=lambda s: s.sent, timeout=45)
    return srv.texts() == ["小明: T(m1)"], f"sent={srv.texts()} attempts={srv.send_attempts}"


def s_null_translation(tmp):
    srv = FakeServer([user_msg(1, "m1")], gemini=lambda t: {"skip": False, "translation": None})
    run_bot(srv, tmp / "s.json", stop_after_delivery=3)
    return srv.texts() == [], f"sent={srv.texts()}"


def s_pause_queued(tmp):
    def gemini(text):
        time.sleep(2)
        return {"skip": False, "translation": f"T({text})"}
    srv = FakeServer([user_msg(1, "m1"), user_msg(2, "/pause")], gemini=gemini)
    run_bot(srv, tmp / "s.json", stop_after_delivery=4)
    return srv.texts() == [], f"sent after /pause={srv.texts()}"


def s_bad_token(tmp):
    srv = FakeServer([], get_me_ok=False)
    code, out = run_bot(srv, tmp / "s.json", timeout=45)
    return code not in (0, "killed") and "KeyError" not in out, f"exit={code} KeyError_in_output={'KeyError' in out}"


def s_negative_context(tmp):
    srv = FakeServer([user_msg(1, "m1")])
    run_bot(srv, tmp / "s.json", env_over={"CONTEXT_MESSAGES": "-1"}, until=lambda s: s.sent, timeout=45)
    return srv.texts() == ["小明: T(m1)"], f"sent={srv.texts()}"


def s_long_translation(tmp):
    long = "😀" * 3000
    srv = FakeServer([user_msg(1, "m1")], gemini=lambda t: {"skip": False, "translation": long})
    run_bot(srv, tmp / "s.json", until=lambda s: "".join(p["text"] for p in s.sent).count("😀") >= 3000,
            timeout=45)
    joined = "".join(p["text"] for p in srv.sent)
    ok = joined == "小明: " + long and all(utf16_len(p["text"]) <= 4096 for p in srv.sent)
    return ok, f"messages={len(srv.sent)} emoji_delivered={joined.count('😀')}/3000"


def s_group_migration(tmp):
    srv = FakeServer([
        user_msg(1, "/setlang 日本語 Español", chat=-100),
        {"message_id": 2, "date": 0, "chat": {"id": -100, "type": "group", "title": "g"},
         "from": {"id": 7, "is_bot": False, "first_name": "小明"}, "migrate_to_chat_id": -200},
        user_msg(3, "m1", chat=-200),
    ])
    run_bot(srv, tmp / "s.json", until=lambda s: s.prompts, timeout=45)
    ok = bool(srv.prompts) and "日本語" in srv.prompts[0]
    return ok, "languages carried to new chat id" if ok else "settings reset after migration"


def load_gui():
    spec = importlib.util.spec_from_file_location("gui", REPO / "gui.pyw")
    gui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gui)
    return gui


def bot_config_from(env_dir: Path) -> dict:
    """Import a copy of bot.py placed next to env_dir/.env and report what it loaded."""
    for f in ("bot.py", "translator.py"):
        shutil.copy(REPO / f, env_dir / f)
    env = {k: v for k, v in os.environ.items() if k not in CONFIG_KEYS}
    env["PYTHONIOENCODING"] = "utf-8"
    code = ("import json, bot; print(json.dumps({k: getattr(bot, k) for k in "
            "['TELEGRAM_TOKEN','GEMINI_API_KEY','GEMINI_MODEL','DEFAULT_LANG_A','DEFAULT_LANG_B']}))")
    r = subprocess.run([PY, "-c", code], cwd=env_dir, env=env, capture_output=True)
    return json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])


def s_env_roundtrip(tmp):
    gui = load_gui()
    gui.ENV_FILE = tmp / ".env"
    values = {"TELEGRAM_BOT_TOKEN": "tok${HOME}en", "GEMINI_API_KEY": 'a"b\\c\'d', "GEMINI_MODEL": "gemini-x",
              "DEFAULT_LANG_A": "繁體中文", "DEFAULT_LANG_B": "Brazilian Portuguese", "CONTEXT_MESSAGES": "5",
              "REPLY_TO_ORIGINAL": "false", "KEEP_AWAKE": "true"}
    gui.write_env(values)
    got = bot_config_from(tmp)
    want = {"TELEGRAM_TOKEN": values["TELEGRAM_BOT_TOKEN"], "GEMINI_API_KEY": values["GEMINI_API_KEY"],
            "GEMINI_MODEL": "gemini-x", "DEFAULT_LANG_A": "繁體中文", "DEFAULT_LANG_B": "Brazilian Portuguese"}
    return got == want, f"bot loaded {got}" if got != want else "GUI-written values load unchanged"


def s_env_hand_edited(tmp):
    gui = load_gui()
    gui.ENV_FILE = tmp / ".env"
    gui.ENV_FILE.write_text("export TELEGRAM_BOT_TOKEN=old\nGEMINI_MODEL=gemini-x  # fast one\n", "utf-8")
    shown = gui.read_env()
    values = {k: d for k, _, d in gui.FIELDS}
    values.update(shown)
    values["TELEGRAM_BOT_TOKEN"] = "new"
    gui.write_env(values)
    got = bot_config_from(tmp)
    ok = shown.get("GEMINI_MODEL") == "gemini-x" and got["TELEGRAM_TOKEN"] == "new" and got["GEMINI_MODEL"] == "gemini-x"
    return ok, f"GUI showed model={shown.get('GEMINI_MODEL')!r}; bot loaded token={got['TELEGRAM_TOKEN']!r} model={got['GEMINI_MODEL']!r}"


SCENARIOS = [s_order_random_delay, s_retry_after, s_drain_on_stop, s_forum_topic, s_anonymous_admin, s_reply_to_deleted,
             s_null_translation, s_pause_queued, s_bad_token, s_negative_context, s_long_translation,
             s_group_migration, s_env_roundtrip, s_env_hand_edited]


def run(scenario):
    tmp = Path(tempfile.mkdtemp(prefix="tbe2e_"))
    try:
        ok, detail = scenario(tmp)
    except Exception as e:
        ok, detail = False, f"harness error: {e!r}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return scenario.__name__[2:], ok, detail


if __name__ == "__main__":
    only = sys.argv[1:]
    chosen = [s for s in SCENARIOS if not only or s.__name__[2:] in only]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, chosen))
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name:18} {detail}")
    print(f"{sum(ok for _, ok, _ in results)}/{len(results)} passed")
    sys.exit(0 if all(ok for _, ok, _ in results) else 1)
