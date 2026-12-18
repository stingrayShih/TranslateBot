#!/usr/bin/env bash
# 翻譯機器人的 Android（Termux）管理腳本。
#   install  第一次安裝：裝 Python、下載程式、裝套件、建立桌面按鈕、問答設定
#   start / stop / status / update / config
#   boot     給 Termux:Boot 開機時用：上次是「啟動」狀態才會啟動
set -u

REPO="stingrayShih/TranslateBot"
ARCHIVE_URL="${TBOT_ARCHIVE_URL:-https://github.com/$REPO/archive/refs/heads/main.tar.gz}"
DIR="${TBOT_DIR:-$HOME/TranslateBot}"
ENV_FILE="$DIR/.env"
PIDFILE="$DIR/bot.pid"
LOG="$DIR/bot.log"
AUTOSTART="$DIR/.autostart"
START_TIMEOUT=90
STOP_TIMEOUT=40
DEFAULT_MODEL="gemini-2.5-flash"

say() { printf '%s\n' "$*"; }
die() { say "錯誤：$*" >&2; exit 1; }

venv_python() {
  if [ -x "$DIR/.venv/bin/python" ]; then echo "$DIR/.venv/bin/python"
  else echo "$DIR/.venv/Scripts/python.exe"; fi
}

# 讀 .env 用 dotenv 本身來解析，跟 bot.py 讀到的值一定相同
env_get() {
  [ -f "$ENV_FILE" ] || return 0
  "$(venv_python)" - "$ENV_FILE" "$1" <<'EOF'
import sys
from dotenv import dotenv_values
sys.stdout.buffer.write((dotenv_values(sys.argv[1], interpolate=False).get(sys.argv[2]) or "").encode())
EOF
}

# env_set KEY VALUE [KEY VALUE ...]：保留其他設定，寫入暫存檔再取代
env_set() {
  "$(venv_python)" - "$ENV_FILE" "$@" <<'EOF'
import os, sys
from dotenv import dotenv_values
path, pairs = sys.argv[1], sys.argv[2:]
vals = dotenv_values(path, interpolate=False) if os.path.exists(path) else {}
vals.update(zip(pairs[::2], pairs[1::2]))
quote = lambda v: '"' + (v or "").replace("\\", "\\\\").replace('"', '\\"') + '"'
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8", newline="\n") as f:
    f.writelines(f"{k}={quote(v)}\n" for k, v in vals.items())
os.chmod(tmp, 0o600)
os.replace(tmp, path)
EOF
}

read_line() {  # 輸入已經結束（例如視窗被關掉）就停下，避免在迴圈裡一直重問
  IFS= read -r REPLY || [ -n "$REPLY" ] || die "沒有讀到輸入"
}

# ask 提示 預設值 → 結果在 REPLY；直接按 Enter 就用預設值
ask() {
  if [ -n "${2-}" ]; then printf '%s [%s]：' "$1" "$2"; else printf '%s：' "$1"; fi
  read_line
  [ -n "$REPLY" ] || REPLY="${2-}"
}

ask_yes() {  # ask_yes 提示 y|n
  local hint="y/N"; [ "$2" = y ] && hint="Y/n"
  printf '%s [%s]：' "$1" "$hint"
  read_line
  case "${REPLY:-$2}" in [yY]*) return 0 ;; *) return 1 ;; esac
}

mask() { [ -n "$1" ] && printf '%s…%s' "${1:0:4}" "${1: -4}"; }

bot_pid() {
  local pid
  pid=$(cat "$PIDFILE" 2>/dev/null) || return 1
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null || return 1
  # PID 可能已被系統分給別的程式
  grep -q "bot.py" "/proc/$pid/cmdline" 2>/dev/null || return 1
  echo "$pid"
}

ARCHIVE="$DIR/.download.tar.gz"

fetch() {
  say "下載最新版程式…"
  mkdir -p "$DIR" || die "無法建立 $DIR"
  curl -fsSL "$ARCHIVE_URL" -o "$ARCHIVE" || { rm -f "$ARCHIVE"; die "下載失敗，請檢查網路"; }
}

extract() {
  # 壓縮檔裡沒有 .env 和 chat_settings.json，所以設定不會被蓋掉
  tar -xzf "$ARCHIVE" --strip-components=1 -C "$DIR" || { rm -f "$ARCHIVE"; die "解壓縮失敗"; }
  rm -f "$ARCHIVE"
}

install_deps() {
  say "安裝套件（第一次會比較久）…"
  if [ ! -x "$(venv_python)" ] || ! "$(venv_python)" -m pip --version >/dev/null 2>&1; then
    rm -rf "$DIR/.venv"
    # Android 上的 Python 可能沒有 ensurepip，建不出自帶 pip 的虛擬環境；
    # 那就改用系統的 pip（Termux 的 python-pip 套件），套件仍裝進虛擬環境
    python -m venv "$DIR/.venv" </dev/null >/dev/null 2>&1 \
      || python -m venv --without-pip --system-site-packages "$DIR/.venv" </dev/null \
      || die "建立 Python 虛擬環境失敗"
  fi
  "$(venv_python)" -m pip install -q --disable-pip-version-check -r "$DIR/requirements.txt" </dev/null \
    || die "安裝套件失敗，請檢查網路後按「更新翻譯機器人」重試"
}

install_shortcuts() {
  local sc="$HOME/.shortcuts" boot="$HOME/.termux/boot" bash_bin name cmd
  bash_bin="${PREFIX:-/data/data/com.termux/files/usr}/bin/bash"
  mkdir -p "$sc" "$boot"
  for pair in "啟動翻譯機器人:start" "停止翻譯機器人:stop" "翻譯機器人狀態:status" \
              "更新翻譯機器人:update" "翻譯機器人設定:config"; do
    name=${pair%%:*}; cmd=${pair##*:}
    printf '#!%s\nbash "%s/android/tbot.sh" %s\n' "$bash_bin" "$DIR" "$cmd" >"$sc/$name"
    chmod 700 "$sc/$name"
  done
  printf '#!%s\nbash "%s/android/tbot.sh" boot\n' "$bash_bin" "$DIR" >"$boot/translate-bot"
  chmod 700 "$boot/translate-bot"
}

wake_lock()   { command -v termux-wake-lock   >/dev/null 2>&1 && termux-wake-lock; }
wake_unlock() { command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock; }

cmd_start() {
  local pid offset
  if pid=$(bot_pid); then say "翻譯機器人已經在執行中"; return 0; fi
  [ -x "$(venv_python)" ] || die "還沒安裝完成，請重新執行安裝指令"
  if [ -z "$(env_get TELEGRAM_BOT_TOKEN)" ] || [ -z "$(env_get GEMINI_API_KEY)" ]; then
    die "還沒設定 Telegram token 或 Gemini key，請先按「翻譯機器人設定」"
  fi
  wake_lock
  if [ -f "$LOG" ] && [ "$(wc -c <"$LOG")" -gt 1000000 ]; then mv -f "$LOG" "$LOG.1"; fi
  offset=$(( $( [ -f "$LOG" ] && wc -c <"$LOG" || echo 0 ) + 1 ))
  say "啟動中…"
  ( cd "$DIR" && export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 &&
      exec nohup "$(venv_python)" bot.py >>"$LOG" 2>&1 </dev/null ) &
  echo $! >"$PIDFILE"
  touch "$AUTOSTART"
  for _ in $(seq "$START_TIMEOUT"); do
    if tail -c +"$offset" "$LOG" 2>/dev/null | grep -q "logged in as"; then
      say "已啟動，機器人上線了"; return 0
    fi
    bot_pid >/dev/null || break
    sleep 1
  done
  if bot_pid >/dev/null; then
    say "程式在執行，但還沒連上 Telegram，可能是網路比較慢。稍後按「翻譯機器人狀態」確認"
    return 0
  fi
  rm -f "$PIDFILE" "$AUTOSTART"; wake_unlock
  say "啟動失敗，最後的紀錄："
  tail -c +"$offset" "$LOG" | tail -n 15
  return 1
}

cmd_stop() {
  local pid
  rm -f "$AUTOSTART"
  if ! pid=$(bot_pid); then
    rm -f "$PIDFILE"; wake_unlock; say "翻譯機器人沒有在執行"; return 0
  fi
  say "停止中（排隊中的翻譯會先送完，最多約 $STOP_TIMEOUT 秒）…"
  kill -TERM "$pid" 2>/dev/null
  for _ in $(seq "$STOP_TIMEOUT"); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  if kill -0 "$pid" 2>/dev/null; then
    say "沒有在時間內停下，強制結束"; kill -KILL "$pid" 2>/dev/null
  fi
  rm -f "$PIDFILE"; wake_unlock
  say "已停止"
}

cmd_status() {
  if bot_pid >/dev/null; then say "狀態：執行中"; else say "狀態：已停止"; fi
  if [ -f "$LOG" ]; then say ""; say "最近的紀錄："; tail -n 20 "$LOG"; fi
}

cmd_update() {
  local was_running="" ok=1
  fetch  # 先下載：沒網路時直接結束，機器人照常執行
  bot_pid >/dev/null && { was_running=1; cmd_stop; }
  ( extract && install_deps ) || ok=""
  install_shortcuts
  # 更新失敗也要把原本在跑的機器人開回來
  if [ -n "$was_running" ]; then cmd_start; fi
  [ -n "$ok" ] || die "更新沒有完成，請檢查網路後再按一次「更新翻譯機器人」"
  say "更新完成"
}

cmd_config() {
  local token key model lang_a lang_b reply cur
  [ -x "$(venv_python)" ] || die "還沒安裝完成，請重新執行安裝指令"
  say "直接按 Enter 會保留括號裡目前的值。"
  say ""

  cur=$(env_get TELEGRAM_BOT_TOKEN)
  while :; do
    if [ -n "$cur" ]; then ask "Telegram 機器人 token（目前 $(mask "$cur")）" ""; else ask "Telegram 機器人 token（向 @BotFather 取得）" ""; fi
    token=${REPLY:-$cur}
    [ -n "$token" ] || { say "token 不能空白"; continue; }
    if curl -fsS -m 20 "https://api.telegram.org/bot$token/getMe" >/dev/null 2>&1; then
      say "  ✓ token 可以用"; break
    fi
    ask_yes "  ✗ 驗證失敗（token 錯誤或沒有網路）。要重新輸入嗎？" y || break
    cur=$token
  done

  model=$(env_get GEMINI_MODEL); model=${model:-$DEFAULT_MODEL}
  cur=$(env_get GEMINI_API_KEY)
  while :; do
    if [ -n "$cur" ]; then ask "Gemini API key（目前 $(mask "$cur")）" ""; else ask "Gemini API key（到 aistudio.google.com/apikey 建立）" ""; fi
    key=${REPLY:-$cur}
    [ -n "$key" ] || { say "key 不能空白"; continue; }
    if curl -fsS -m 20 -H "x-goog-api-key: $key" \
         "https://generativelanguage.googleapis.com/v1beta/models/$model" >/dev/null 2>&1; then
      say "  ✓ key 可以用"; break
    fi
    ask_yes "  ✗ 驗證失敗（key 錯誤、模型 $model 不存在，或沒有網路）。要重新輸入嗎？" y || break
    cur=$key
  done

  cur=$(env_get DEFAULT_LANG_A); ask "語言 A" "${cur:-繁體中文}"; lang_a=$REPLY
  cur=$(env_get DEFAULT_LANG_B); ask "語言 B" "${cur:-English}"; lang_b=$REPLY

  cur=$(env_get REPLY_TO_ORIGINAL)
  if ask_yes "譯文要用「回覆原訊息」的方式發出嗎？" "$( [ "$cur" = true ] && echo y || echo n )"; then
    reply=true; else reply=false; fi

  env_set TELEGRAM_BOT_TOKEN "$token" GEMINI_API_KEY "$key" \
          DEFAULT_LANG_A "$lang_a" DEFAULT_LANG_B "$lang_b" REPLY_TO_ORIGINAL "$reply" \
    || die "寫入設定失敗"
  say ""
  say "設定已儲存。語言 A／B 只套用到還沒用 /setlang 設定過的群組。"

  if bot_pid >/dev/null; then
    say "重新啟動機器人，讓新設定生效…"
    cmd_stop && cmd_start
  fi
}

cmd_install() {
  if command -v pkg >/dev/null 2>&1; then
    say "安裝 Python…"
    pkg install -y python || die "安裝 Python 失敗，請先執行 pkg update 再重試"
    pkg install -y python-pip >/dev/null 2>&1 || true
  fi
  command -v python >/dev/null 2>&1 || die "找不到 python"
  fetch
  extract
  install_deps
  install_shortcuts
  say ""
  say "=== 設定 ==="
  cmd_config
  say ""
  if ask_yes "現在就啟動翻譯機器人嗎？" y; then cmd_start; fi
  say ""
  say "安裝完成。之後在手機桌面加入「Termux:Widget」小工具，就能用按鈕啟動、停止、更新和設定。"
}

cmd_boot() {
  [ -f "$AUTOSTART" ] || exit 0
  wake_lock
  cmd_start
}

main() {
  case "${1-}" in
    install) cmd_install ;;
    start)   cmd_start ;;
    stop)    cmd_stop ;;
    status)  cmd_status ;;
    update)  cmd_update ;;
    config)  cmd_config ;;
    boot)    cmd_boot ;;
    *) say "用法：bash tbot.sh {install|start|stop|status|update|config}"; exit 2 ;;
  esac
}

# 放在同一行：更新會覆寫這個檔案，bash 不能在 main 結束後再往下讀
main "$@"; exit $?
