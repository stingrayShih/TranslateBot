"""Telegram 群組翻譯機器人。

群組裡每則訊息依抵達順序排隊，翻成另一個目標語言後以「名字: 譯文」發回群組。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from telegram import Message, Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from translator import GeminiTranslator, TranslationError

load_dotenv()
logging.basicConfig(format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("translator-bot")

TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
DEFAULT_LANG_A = os.getenv("DEFAULT_LANG_A", "繁體中文")
DEFAULT_LANG_B = os.getenv("DEFAULT_LANG_B", "English")
CONTEXT_MESSAGES = int(os.getenv("CONTEXT_MESSAGES", "5"))
REPLY_TO_ORIGINAL = os.getenv("REPLY_TO_ORIGINAL", "false").lower() == "true"
SETTINGS_FILE = Path(os.getenv("SETTINGS_FILE", Path(__file__).with_name("chat_settings.json")))

TELEGRAM_MAX_LEN = 4096


# ---------- 每個聊天室的設定（語言、開關），存成 JSON ----------

class Settings:
    def __init__(self, path: Path):
        self._path = path
        self._data: dict[str, dict] = json.loads(path.read_text("utf-8")) if path.exists() else {}

    def get(self, chat_id: int) -> dict:
        s = self._data.get(str(chat_id), {})
        return {
            "lang_a": s.get("lang_a", DEFAULT_LANG_A),
            "lang_b": s.get("lang_b", DEFAULT_LANG_B),
            "enabled": s.get("enabled", True),
        }

    def update(self, chat_id: int, **changes) -> None:
        self._data.setdefault(str(chat_id), {}).update(changes)
        self._path.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8")


# ---------- 每個聊天室一條佇列 + 一個 worker，保證依序翻譯、依序發出 ----------

@dataclass
class Job:
    sender: str
    text: str
    message: Message


@dataclass
class ChatQueue:
    queue: asyncio.Queue[Job] = field(default_factory=asyncio.Queue)
    history: deque[str] = field(default_factory=lambda: deque(maxlen=CONTEXT_MESSAGES))
    worker: asyncio.Task | None = None


chat_queues: dict[int, ChatQueue] = {}


async def chat_worker(chat_id: int, cq: ChatQueue, app: Application) -> None:
    translator: GeminiTranslator = app.bot_data["translator"]
    settings: Settings = app.bot_data["settings"]
    while True:
        job = await cq.queue.get()
        try:
            s = settings.get(chat_id)
            result = await translator.translate(job.text, s["lang_a"], s["lang_b"], list(cq.history))
            if not result.skip and result.text:
                out = f"{job.sender}: {result.text}"[:TELEGRAM_MAX_LEN]
                if REPLY_TO_ORIGINAL:
                    await job.message.reply_text(out, do_quote=True)
                else:
                    await app.bot.send_message(chat_id, out)
        except TranslationError as e:
            log.error("translate failed in chat %s: %s", chat_id, e)
        except Exception:
            log.exception("worker error in chat %s", chat_id)
        finally:
            cq.history.append(f"{job.sender}: {job.text}")
            cq.queue.task_done()


async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if msg is None:
        return
    text = msg.text or msg.caption
    if not text:
        return
    chat_id = msg.chat_id
    if not context.application.bot_data["settings"].get(chat_id)["enabled"]:
        return

    if msg.from_user:
        sender = msg.from_user.full_name
    elif msg.sender_chat:  # 匿名管理員或頻道身分發言
        sender = msg.sender_chat.title or "?"
    else:
        sender = "?"

    cq = chat_queues.get(chat_id)
    if cq is None:
        cq = chat_queues[chat_id] = ChatQueue()
    if cq.worker is None or cq.worker.done():
        cq.worker = asyncio.create_task(chat_worker(chat_id, cq, context.application))
    # PTB 預設逐一處理 update，所以 put 的順序 = 訊息抵達順序
    await cq.queue.put(Job(sender, text, msg))


# ---------- 指令 ----------

HELP = (
    "我是翻譯機器人，會把群組裡的訊息在兩種語言之間互譯。\n\n"
    "/setlang <語言A> <語言B> — 設定兩個目標語言，例如 /setlang 繁體中文 English\n"
    "   語言名稱有空格時用 | 分隔：/setlang 繁體中文 | Brazilian Portuguese\n"
    "/status — 查看目前設定\n"
    "/pause — 暫停翻譯\n"
    "/resume — 恢復翻譯"
)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP)


async def cmd_setlang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = " ".join(context.args)
    langs = [p.strip() for p in raw.split("|")] if "|" in raw else context.args
    langs = [l for l in langs if l]
    if len(langs) != 2:
        await update.message.reply_text("用法：/setlang 繁體中文 English")
        return
    context.application.bot_data["settings"].update(update.effective_chat.id, lang_a=langs[0], lang_b=langs[1])
    await update.message.reply_text(f"已設定：{langs[0]} ⇄ {langs[1]}")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    s = context.application.bot_data["settings"].get(update.effective_chat.id)
    state = "翻譯中" if s["enabled"] else "已暫停"
    await update.message.reply_text(f"{s['lang_a']} ⇄ {s['lang_b']}（{state}，模型 {GEMINI_MODEL}）")


async def cmd_pause(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.application.bot_data["settings"].update(update.effective_chat.id, enabled=False)
    await update.message.reply_text("已暫停翻譯，用 /resume 恢復")


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.application.bot_data["settings"].update(update.effective_chat.id, enabled=True)
    await update.message.reply_text("已恢復翻譯")


# ---------- 啟動 ----------

async def post_init(app: Application) -> None:
    app.bot_data["translator"] = GeminiTranslator(GEMINI_API_KEY, GEMINI_MODEL)
    app.bot_data["settings"] = Settings(SETTINGS_FILE)
    me = await app.bot.get_me()
    log.info("logged in as @%s, model=%s, default %s ⇄ %s",
             me.username, GEMINI_MODEL, DEFAULT_LANG_A, DEFAULT_LANG_B)


async def post_shutdown(app: Application) -> None:
    for cq in chat_queues.values():
        if cq.worker:
            cq.worker.cancel()
    await app.bot_data["translator"].close()


def main() -> None:
    app = (Application.builder().token(TELEGRAM_TOKEN)
           .post_init(post_init).post_shutdown(post_shutdown).build())
    app.add_handler(CommandHandler(["start", "help"], cmd_help))
    app.add_handler(CommandHandler("setlang", cmd_setlang))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("pause", cmd_pause))
    app.add_handler(CommandHandler("resume", cmd_resume))
    app.add_handler(MessageHandler((filters.TEXT | filters.CAPTION) & ~filters.COMMAND, on_message))
    app.run_polling(allowed_updates=["message"])


if __name__ == "__main__":
    main()
