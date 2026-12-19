# 決策紀錄

重要決定寫在這裡，最新的放最上面。讓之後的人或 AI 知道「為什麼這樣做」。

## 2026-12-19：補上 project-template 的結構
- 背景：這個 repo 是 fork 上游 oh-my-wrist 建立的，沒有從 `project-template` 複製，缺少 `AGENTS.md`、`handoff/` 等。
- 決定：補上 `AGENTS.md`、`CLAUDE.md`、`handoff/`、本檔，`.gitignore` 加機密檔規則。`README.md` 保留上游內容。
- 補充：Sky 決定雲端開的 PR 開好後直接自動合併。
- 沒選的方案：範本的 `.gitignore` 會忽略 `.vscode/`，但本 repo 有追蹤 `garmin/.vscode/launch.json`，所以不加這條。

## 2026-12-19：手錶核准與拒絕的設計（PR #1）
- 背景：要從手錶按鈕回覆 Claude Code 的權限請求。
- 決定：
  - 用 Claude Code 的 `PermissionRequest` hook 呼叫 `oh-my-wrist approve`，回傳允許或拒絕。
  - 手錶上 START 鍵是核准、BACK 鍵是拒絕；觸控和滑動不算，避免誤觸。
  - 手錶沒回應或逾時（預設 60 秒）時，hook 不輸出任何結果，交回終端機詢問，絕不自動拒絕或允許。
  - 藍牙只新增一個特徵值（characteristic）處理請求與回覆。
- 沒選的方案：逾時自動拒絕（會讓沒看手錶時工作卡住或被擋），以及多個藍牙特徵值（增加連線複雜度）。
- 尚未驗證：手錶程式還沒用 Connect IQ SDK 編譯，也還沒在 Descent G2 和 Windows 上實測。
