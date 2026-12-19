# oh-my-wrist-approve

這是給 AI 助手（Claude、Codex、Gemini 等）和人看的專案說明。任何 AI 接手前都先讀這份檔案和 `handoff/`。

## 專案目的
Fork 自 [yazon/oh-my-wrist](https://github.com/yazon/oh-my-wrist)（在 Garmin 手錶上顯示 Claude Code 狀態），加上從 Descent G2 手錶按鈕核准或拒絕 Claude Code 權限請求的功能。手錶透過藍牙把按鍵結果送回電腦上的常駐程式，再由 Claude Code hook 回傳允許或拒絕。給 Sky 自己用。

## 結構
- `garmin/`：手錶端 Connect IQ 程式（Monkey C），`source/` 是程式碼，`resources/` 是圖示與字串
- `src/ohm/`：電腦端 Python 程式
  - `ble_daemon.py`：藍牙常駐程式，負責和手錶連線
  - `hook_relay.py`、`statusline_relay.py`：Claude Code hook 和狀態列轉送
  - `protocol.py`：手錶與電腦之間的藍牙資料格式
  - `install.py`：安裝 hook 到 Claude Code 設定
  - `platform/`：Linux、macOS、Windows 各自的藍牙實作
- `opencode/`：OpenCode 外掛（上游功能）
- `tests/`：pytest 測試
- `tools/`：建置手錶程式、檢查連線的工具
- `docs/`：安裝說明（上游，英文）與 `decisions.md`
- `.github/workflows/`：`ci.yml` 跑測試，`release-garmin.yml` 建置並發佈手錶程式
- `AGENTS.md`：本檔，專案規則的正本
- `CLAUDE.md`：只指向本檔，給 Claude 用
- `handoff/`：雲端與 VM 之間的交接文件
- `docs/decisions.md`：重要決策紀錄

## 原則
- **知識放在 repo，AI 只是執行者。** 重要的規則、決策、部署方式都寫進 repo，不要只留在某個 AI 的對話或記憶裡，換 AI 也能直接接手。
- 介面與文件用繁體中文；程式碼、資料夾名稱用英文小寫加連字號。上游原有的英文文件和程式命名維持原樣，方便之後合併上游更新。
- 不要把密碼、token、API key、個人帳號資料 commit 進 repo。機密放環境變數或執行環境的設定檔，並寫進 `.gitignore`。Garmin 開發者金鑰（`developer_key`）只放本機或 GitHub Secrets（`GARMIN_DEV_KEY_B64`）。
- 盡量不改上游檔案的既有行為；新功能放新檔案，必要時才改共用檔案，降低和上游衝突的機會。

## 誰可以改什麼
| 範圍 | 負責 | 方式 |
|---|---|---|
| 手錶程式、電腦端程式、文件 | 雲端為主，VM 也可以改 | 雲端：開分支 → PR → 合併；VM：直接 push 到 `main` |
| 部署、排程、NAS / Docker 設定 | claude-vm | 本專案沒有這類設定 |
| 跨邊需求 | 交接 | 見下方「交接流程」 |

- 開始修改前先 `git pull`，確定是在最新的 `main` 上。
- 同一個功能不要兩邊同時改。
- 雲端在分支上開 PR 時：Sky 同意 PR 開好後直接自動合併。
- commit 訊息簡短說明改了什麼；有分資料夾時，開頭標上資料夾名稱。

## 交接流程
雲端和 VM 不能直接對話，靠 `handoff/` 裡的檔案交接（VM 沒有 GitHub token，讀不到 issue，但能用 git 讀寫檔案）。

1. 提出需求的一方在 `handoff/` 新增一個檔案，照 `handoff/_template.md` 的格式寫，合併或 push 到 `main`。
2. 請 Sky 轉告另一邊：「看 `oh-my-wrist-approve` 的 `handoff/<檔名>`」。AI 不會自己去看。
3. 處理的一方 `git pull`，完成後在同一個檔案的「回覆」寫明做了什麼、是否已部署、對方要配合什麼，再 push。
4. 結案後把檔案移到 `handoff/done/`。

詳細格式見 `handoff/README.md`。

## 部署
無伺服器部署。
- 電腦端：在 Sky 的電腦本機安裝 Python 套件，執行 `oh-my-wrist install` 把 hook 加進 Claude Code 設定，再啟動藍牙常駐程式。
- 手錶端：用 Connect IQ SDK 建置後 sideload 到 Descent G2，或用 `release-garmin.yml` 產生的檔案安裝。
