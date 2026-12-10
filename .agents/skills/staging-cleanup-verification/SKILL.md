---
name: staging-cleanup-verification
description: 驗證下載佇列的暫存清除、容量與名額等待切換、任務復原及確認視窗。修改暫存清除、等待派送、任務保存或相關畫面時使用。
---

# 暫存清除與等待任務驗證

## 後端

在專案根目錄執行現有 HTTP 回歸測試。

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_web_download_settings.py -k force_clear_staging
```

清除工作目錄前先保存等待任務的暫停狀態。用測試目錄驗證同一筆任務部分刪除後仍保留歸屬，重啟後也維持暫停。核對刪除前後寫入狀態檔失敗時的檔案與實際回傳筆數。完成任務的紀錄移除後，核對留在另一筆暫存內的同名完整影片仍存在。

## 等待任務生命週期

用六筆合成任務、五個下載名額及可調整的模擬磁碟容量驗證。用測試工作持續占用下載名額，由派送器依模擬容量判斷是否派送。沿用 `tests/test_daemon_downloads.py` 的五筆並行與名額滿載回歸測試。

1. 將可用容量降到只容許一筆開始，確認其餘五筆顯示「等待暫存空間」，`waiting_count` 為 `5`。
2. 提高可用容量，等五筆開始執行。比對送出的任務 ID 與執行中的 ID，找出唯一剩下的任務。確認它仍為 `pending`、階段為「等待下載名額」、舊錯誤已清除，`waiting_count` 為 `0`。
3. 保持五筆執行中，再降低可用容量。核對同一 ID 回到「等待暫存空間」，`waiting_count` 為 `1`。恢復容量後，確認同一筆回到「等待下載名額」，計數回到 `0`。
4. 修改並儲存該筆任務的設定，核對它維持 `pending` 與原等待階段。以原狀態檔重新載入測試服務。在派送器再次開始工作前，確認同一 ID 以 `pending` 重新入列，並保留等待階段與已儲存的設定。

涉及畫面時，用同一候選版本的隔離服務與合成資料開啟實際下載佇列。確認等待暫存空間的任務列在「需要處理」，容量恢復後同一筆顯示「等待下載名額」並從「需要處理」移除。核對暫存等待筆數並擷取受影響的桌面與手機畫面。

## 清除確認視窗

使用隔離的 Web 候選版本。若已有本機候選，將 `url` 設為其網址並保留結尾的 `/`，先查服務狀態，再執行下列共用瀏覽器入口。Chrome 以 `CHROME_BIN` 指定，預設使用 `google-chrome`。

```bash
evidence=$(mktemp -d)
curl -fsS "${url}api/status"
node tools/web-ci/check_mobile_actions.cjs "$url" "$evidence" --staging-only
```

沒有候選實例時，從目前工作目錄建置並啟動正式映像。使用隨機本機埠和容器自己的資料區。

```bash
docker build -f Dockerfile.web -t uav-staging-verification .
container=$(docker run --rm -d -p 127.0.0.1::8080 -e UAV_FIRECRAWL_ENABLED=0 uav-staging-verification)
trap 'docker stop "$container" >/dev/null' EXIT
port=$(docker port "$container" 8080/tcp | awk -F: '{print $NF}')
url="http://127.0.0.1:$port/"
curl -fsS --retry 5 --retry-all-errors "${url}api/status"
```

瀏覽器由實際佇列進入確認視窗，只代填記憶體中的容量回應。程式等待實際樣式，核對初始焦點、視窗完整性、取消和 Esc，並檢查未送出清除請求。實際刪除只由隔離 HTTP 測試執行。完整 Web CI 走相同驗收入口。

清除確認視窗的證據包含 `staging-confirm-desktop.png`、`staging-confirm-mobile.png`、`staging-confirm-narrow.png`。核對不可復原的警示、等待任務與保留資訊、按鈕可見性及手機折行。

## 證據與清理

依 [UI 視覺驗收門檻](../../../CONTRIBUTING.md#ui-視覺驗收門檻) 請獨立審查者開圖。選用 Claude Code 時，指定證據檔路徑與查核項目，讓審查者用 `Read` 逐張開圖。環境支援時，將檔案讀取權限限於證據目錄。驗證結束後只停止本次啟動的容器，保留證據目錄。
