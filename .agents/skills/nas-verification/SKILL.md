---
name: nas-verification
description: 驗證影匣的 NAS 設定、容量、影片索引同步和唯讀檔案瀏覽。改動這些功能或交付本機預覽時使用。
---

# NAS 驗證

## 實作前

在修改前的快照跑受影響的既有檢查。保存快照識別、命令、退出碼及錯誤。整合後用相同命令重跑。若比較對象包含既有的未提交改動，先在隔離工作樹保留該快照。

```bash
PYTHONPATH=src .venv/bin/python -m pytest -q tests/test_web_download_settings.py tests/test_nas.py
node tests/web_ui.cjs
node tests/web_nas_space.cjs
node tests/download_batch.cjs
.venv/bin/python tools/flow-docs/flow_checker.py impact --root . --base "$base"
```

`base` 用實際的比較提交。按[流程同步政策](../../../docs/agents/flow-docs-sync.md)核對影響範圍。回報檢查失敗時，附能判別基線或候選版本的錯誤輸出。

## Samba 路徑驗證

在開啟瀏覽器前，將已建置的正式 Web 候選映像傳給既有 Samba 檢查。

```bash
bash scripts/check_smb_batch_container.sh "$app_image"
```

確認輸出有 `NAS browsing against Samba: PASS`。測試先證明同一共享的下載目錄外確實有檔案，再透過應用程式核對根目錄、空資料夾、上層路徑及符號連結。隔離共享設定了 `follow symlinks = no`。實際 NAS 若會跟隨連結並回報成普通資料夾，正式驗證須用目標共享和實際帳號確認限制。參照 [Web NAS 使用說明](../../../docs/web-ui.md#nas-影片索引與檔案瀏覽)。

## 啟動與操作

使用同一份候選原始碼，依[容器建置步驟](../../../CONTRIBUTING.md)準備正式 Web 映像和 Web 測試映像。

```bash
parent=$(mktemp -d)
evidence="$parent/evidence"
bash scripts/check_nas_preview.sh "$app_image" "$test_image" "$evidence" --keep
```

腳本建立隔離的 Samba 與 Web 容器，核對健康狀態及執行中的前端檔案，再用真實瀏覽器操作。省略 `--keep` 時，驗證完會清理容器。保留預覽時，用 `url.txt` 裡的網址再次查健康狀態。

```bash
curl -fsS "$(cat "$evidence/url.txt")/api/status"
```

| 驗收功能 | 使用者操作與結果 |
| --- | --- |
| NAS 檔案 | 點主導覽的「NAS 檔案」，進入「一月收藏」或「空資料夾」。根目錄可翻頁。手機能開啟長檔名的詳細資訊。 |
| 影片索引 | 點「設定 → NAS / SMB 連線 → 立即同步」，確認上次成功時間更新。 |
| NAS 容量 | 在「下載佇列」確認容量與回報時間。腳本會斷開並恢復隔離 Samba，核對斷線時仍顯示上次成功的容量及同步時間。 |

## 證據與清理

以 `candidate.txt` 的映像 ID、`health.json`、瀏覽器紀錄及 `screenshots.sha256` 核對證據。按 [UI 視覺驗收門檻](../../../CONTRIBUTING.md#ui-視覺驗收門檻)，請獨立審查者打開同一候選版的桌面及手機截圖，核對成功、等待、空資料夾和斷線。回報正式 NAS、掛載與 Tailscale 的驗證狀態。

結束保留的預覽時，執行 `bash "$evidence/cleanup.sh"`，再核對截圖和紀錄仍在。要交給使用者操作，保留預覽並交付網址、操作入口與證據位置。
