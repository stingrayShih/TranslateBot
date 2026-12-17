import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
port = os.environ["FAKE_PORT"]

import translator  # noqa: E402

translator.GEMINI_URL = f"http://127.0.0.1:{port}/gemini/{{model}}"

import bot  # noqa: E402

real_builder = bot.Application.builder
bot.Application.builder = staticmethod(lambda: real_builder().base_url(f"http://127.0.0.1:{port}/bot"))
bot.main()
