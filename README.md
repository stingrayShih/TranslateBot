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

### 3. 安裝與啟動
```powershell
cd D:\project\translator-bot
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env      # 然後編輯 .env 填入 token 和 API key
.venv\Scripts\python bot.py
```
看到 `logged in as @你的機器人` 就表示上線了。把機器人加進群組即可開始翻譯。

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

## 注意事項
- **免費額度有每分鐘請求數上限**。群組訊息很密集時，遇到 429 會自動等待重試，翻譯會延遲但不會亂序；重試 5 次仍失敗的那則會略過並記錄在 log。
- 訊息內容會送到 Google Gemini 翻譯。免費方案下 Google 可能會用這些資料改進產品，**不要用在含機密資訊的公司群組**。
- 程式要一直開著才會翻譯。要 24 小時運作可以放在一台常開的電腦或雲端主機上。
- 每個群組的語言設定存在 `chat_settings.json`。
