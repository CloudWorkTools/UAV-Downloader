# 影匣終端佇列

需要 Node.js 22 或更新版本，以及可連線的影匣 Web 服務。

```sh
cd tools/uav-tui
npm ci
npm start
```

預設連線 `http://127.0.0.1:8080`。指定其他 Web 位址時使用：

```sh
node index.js --url https://example.org
```

遠端位址使用 HTTPS。若影匣前方的服務需要 Bearer token，可設定 `UAV_TUI_TOKEN` 環境變數。請求只讀取 `/api/download/tasks`。

按 `1` 至 `5` 切換全部、進行中、等待或暫停、完成、失敗。按 `n` 和 `p` 換頁，按 `q` 或 `Ctrl+C` 離開。終端寬度改變時畫面會重排。連線中斷時保留上一次讀到的任務並提示資料可能過時，恢復後自動更新。

輸入或輸出不是終端時，程式讀取一次並輸出純文字。連線或回應格式錯誤時返回非零狀態。
