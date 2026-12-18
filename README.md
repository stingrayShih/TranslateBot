# Telegram 群組翻譯機器人

把機器人拉進群組後，群組裡每則訊息都會被翻成另一個語言並發回群組：

```
小明: 今天晚上要一起吃飯嗎？
翻譯機器人: 小明: Do you want to have dinner together tonight?
John: Sure, where?
翻譯機器人: John: 好啊，去哪裡？
```

- 兩個目標語言可調（預設 繁體中文 ⇄ English），每個群組可各自設定
- 依訊息抵達順序翻譯、依序發出（每個群組一條佇列）
- 圖片／檔案的說明文字（caption）也會翻
- 純表情、連結、「哈哈」這類不需要翻譯的訊息會略過
- 翻譯模型：Google Gemini 免費額度

## 設定步驟

### 1. 建立 Telegram 機器人帳號
1. 在 Telegram 搜尋 **@BotFather**，傳送 `/newbot`，依指示取名，拿到 **token**
2. **一定要關閉隱私模式**，否則機器人在群組裡只看得到指令、看不到一般訊息：
   對 @BotFather 傳 `/setprivacy` → 選你的機器人 → **Disable**
3. 如果在關閉隱私模式之前就把機器人加進群組了，要**把它移出群組再重新加入**，設定才會生效

### 2. 取得 Gemini API key
到 https://aistudio.google.com/apikey 用 Google 帳號建立 API key（免費）。

### 3. 安裝與啟動：用控制台視窗（推薦）
需要先裝好 Python 3.10 以上（安裝時勾選 tcl/tk，預設就有）。

雙擊 **`開啟翻譯機器人.bat`**（或直接雙擊 `gui.pyw`），會打開控制台視窗：

1. 按 **安裝／更新套件**：第一次使用時會建立 `.venv` 並安裝需要的套件，執行紀錄會顯示進度
2. 填入 **Telegram Bot Token** 和 **Gemini API Key**，各按一次 **測試** 確認正確
   （旁邊的按鈕可以直接開啟 BotFather 和 AI Studio）
3. 視需要調整語言 A／B、模型、上下文訊息數、回覆原訊息、防睡眠，按 **儲存設定**
4. 按 **▶ 啟動**，狀態變成綠色「執行中」就上線了；按 **■ 停止** 關閉
5. 把機器人加進群組即可開始翻譯

說明：
- 設定存在 `.env`，在機器人執行中修改設定，要停止再啟動才會套用
- 機器人的執行紀錄（翻譯錯誤、額度用完等）會顯示在下方「執行紀錄」
- 關閉控制台視窗會一起停止機器人

### 3'. 安裝與啟動：用命令列
```powershell
cd D:\project\translator-bot
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env      # 然後編輯 .env 填入 token 和 API key
.venv\Scripts\python bot.py
```
看到 `logged in as @你的機器人` 就表示上線了。把機器人加進群組即可開始翻譯。

### 3''. 在 Android 手機上執行
手機上沒有控制台視窗，改用 Termux 加上桌面按鈕操作。安裝時只需要貼一行指令，之後都用按鈕。

**同一個機器人 token 同時只能在一個地方執行。** 換到手機之前，先把電腦上的機器人停掉，否則兩邊都會收不到訊息。

#### 安裝 App
從 [F-Droid](https://f-droid.org/) 安裝這三個 App：

| App | 用途 |
|---|---|
| **Termux** | 執行機器人的環境 |
| **Termux:Widget** | 把啟動、停止等操作變成桌面按鈕 |
| **Termux:Boot** | 手機開機後自動啟動機器人 |

三個都要從 F-Droid 裝。Google Play 上的 Termux 版本太舊，而且不同來源的 App 彼此連不上。

#### 安裝機器人
打開 Termux，貼上這一行後按 Enter：
```
curl -fsSL https://raw.githubusercontent.com/stingrayShih/TranslateBot/main/android/tbot.sh -o tbot.sh && bash tbot.sh install
```
它會自動安裝 Python 和套件、下載程式，再用問答的方式請你貼上 Telegram token 和 Gemini API key（會當場驗證能不能用），並問你語言 A／B、要不要用「回覆原訊息」的方式發出譯文。最後問你要不要馬上啟動。

#### 加入桌面按鈕
1. 打開一次 **Termux:Boot** App（打開一次就好，之後開機才會自動啟動）
2. 長按手機桌面 → 小工具 → 找到 **Termux:Widget**，拖到桌面
3. 小工具裡會出現這些按鈕：

| 按鈕 | 作用 |
|---|---|
| 啟動翻譯機器人 | 在背景啟動，看到「已啟動，機器人上線了」就完成 |
| 停止翻譯機器人 | 停止機器人。排隊中的翻譯會先送完 |
| 翻譯機器人狀態 | 顯示是否在執行，以及最近的紀錄 |
| 更新翻譯機器人 | 從 GitHub 下載最新版。設定和群組語言都會保留，原本在執行的話會自動重新啟動 |
| 翻譯機器人設定 | 重新問答，修改 token、key、語言 A／B、是否回覆原訊息。直接按 Enter 會保留目前的值 |

開機自動啟動會照關機前的狀態：關機前在執行，開機後就會自動啟動；你按過「停止」，開機後就不會啟動。

#### 不讓系統把機器人關掉
Android 會關掉在背景跑太久的程式，要做兩件事：
- 到手機的「設定 → 應用程式 → Termux → 電池」，改成「不限制」或「不最佳化」。Termux:Boot 也照做
- 啟動時腳本會自動開啟 Termux 的 wakelock。通知列上 Termux 的通知要一直在，不要滑掉

小米、OPPO、vivo、華為等廠牌的省電機制特別積極，可能還要在「自動啟動」或「背景執行」的設定裡允許 Termux。建議手機插著電使用。

模型、上下文訊息數等其他設定不在問答裡，要改的話在 Termux 執行 `nano ~/TranslateBot/.env` 編輯（提示找不到 nano 的話先執行 `pkg install nano`），再按「停止」和「啟動」讓設定生效。

## 群組內指令

| 指令 | 作用 |
|---|---|
| `/setlang 繁體中文 English` | 設定兩個目標語言（名稱有空格用 `\|` 分隔：`/setlang 日本語 \| Brazilian Portuguese`）|
| `/status` | 查看目前語言與狀態 |
| `/pause` / `/resume` | 暫停／恢復翻譯 |
| `/help` | 說明 |

語言名稱直接寫給模型看，所以寫「繁體中文」「简体中文」「日本語」「Español」都可以。
如果訊息不是兩個語言中的任何一個，會翻成**語言 A**。

## 設定（.env）

| 變數 | 預設 | 說明 |
|---|---|---|
| `GEMINI_MODEL` | `gemini-2.5-flash` | 若 Google 下架此模型，改成 AI Studio 上列出的其他免費 flash 模型 |
| `DEFAULT_LANG_A` / `DEFAULT_LANG_B` | 繁體中文 / English | 新群組的預設語言 |
| `CONTEXT_MESSAGES` | 5 | 翻譯時附上前幾則訊息當上下文，讓代名詞、口語翻得更準（0 = 不附）|
| `REPLY_TO_ORIGINAL` | false | true 時譯文會用「回覆原訊息」的方式發出，看得出對應哪一則 |
| `KEEP_AWAKE` | true | （Windows）機器人執行期間電腦不會因閒置自動睡眠，關掉機器人就恢復原本設定 |

## 注意事項
- **免費額度有每分鐘請求數上限**。群組訊息很密集時，Gemini 回 429 會自動等待重試，翻譯會延遲但不會亂序；同一則最多嘗試 5 次，仍失敗就略過並記錄在 log。
- Telegram 限制機器人在同一個群組每分鐘大約只能發 20 則訊息。超過時會依 Telegram 指定的秒數等待後重送，不會漏掉也不會亂序。
- 譯文超過 Telegram 單則訊息長度上限時，會拆成多則依序發出。
- 訊息內容會送到 Google Gemini 翻譯。免費方案下 Google 可能會用這些資料改進產品，**不要用在含機密資訊的公司群組**。
- 程式要一直開著才會翻譯，執行它的視窗不能關（要停止就在視窗按 `Ctrl+C`）。要 24 小時運作可以放在一台常開的電腦或雲端主機上。
- **電腦睡眠時機器人會停。** 預設開啟的 `KEEP_AWAKE` 會讓電腦在機器人執行期間不因閒置自動睡眠（螢幕照樣可以自動關閉），但手動按睡眠或蓋上筆電仍然會睡。筆電要蓋上也不停，請到「控制台 → 電源選項 → 選擇蓋上螢幕時的行為」把插電時設成「不做任何事」。
- 機器人停掉期間的訊息，Telegram 會保留約 24 小時，下次啟動時會補翻並發出；超過 24 小時的不會補。
- 按停止（或 `Ctrl+C`）時，已經收到、還在排隊的訊息會先翻完再關閉，最多等 20 秒；超過的會放棄並在 log 記下幾則。直接關掉命令列視窗或強制結束則不會等。
- 論壇（主題）群組裡，譯文會發在原訊息所在的主題。
- 群組升級成超級群組時，用 `/setlang`、`/pause` 做的設定會跟著保留。
- 每個群組的語言設定存在 `chat_settings.json`。

## 測試

```powershell
.venv\Scripts\python tests\run_e2e.py
```

用本機的假 Telegram 與假 Gemini 跑真正的 `bot.py`，檢查訊息順序、限流重送、關閉時翻完排隊訊息、論壇主題、`.env` 讀寫等情境，不會連到真的服務。也可以只跑指定情境，例如 `tests\run_e2e.py drain_on_stop`。
