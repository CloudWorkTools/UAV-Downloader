---
name: staging-cleanup-verification
description: 驗證下載佇列的本機暫存清除、等待任務復原與確認視窗。修改暫存刪除、任務保存或清除說明時使用。
---

# 暫存清除驗證

## 後端

在專案根目錄執行現有 HTTP 回歸測試。

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_web_download_settings.py -k force_clear_staging
```

清除工作目錄前先保存等待任務的暫停狀態。用測試目錄驗證同一筆任務部分刪除後仍保留歸屬，重啟後也維持暫停。核對刪除前後寫入狀態檔失敗時的檔案與實際回傳筆數。完成任務的紀錄移除後，核對留在另一筆暫存內的同名完整影片仍存在。

## 瀏覽器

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

證據包含 `staging-confirm-desktop.png`、`staging-confirm-mobile.png`、`staging-confirm-narrow.png`。依 [UI 視覺驗收門檻](../../../CONTRIBUTING.md#ui-視覺驗收門檻) 請獨立審查者開圖，核對不可復原的警示、等待任務與保留資訊、按鈕可見性及手機折行。驗證結束後只停止本次啟動的容器，保留證據目錄。
