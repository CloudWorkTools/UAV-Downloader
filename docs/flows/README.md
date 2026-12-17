# 系統流程與程式導航

本索引涵蓋已運行服務上的 Web 批次下載提交：從勾選影片、預覽目的地，到查重、搬移已確認副本、任務加入佇列及啟動派送。本範圍包含提交時的選用字幕設定快照；下載執行的任務重試與發布邊界另見 `download.execute`；網站擷取細節、下載任務的字幕翻譯細節及服務啟停尚未建立流程基線；影片庫的試翻、整片翻譯及字幕發布見 `subtitle.library`，影片副本掃描、NAS 登入、回收、還原、保留及永久刪除見 `video.duplicates`。

閱讀程式前，依[同步政策](../agents/flow-docs-sync.md)讀取本索引、[manifest](../flow-manifest.json)、受影響流程與[共用契約](contracts.md)。流程圖描述現行實作；預期責任仍由既有規格及貢獻規範定義。早期基線的歷史驗證見[導入證據](../flow-evidence/adoption.md)；目前候選版本以 manifest 中的指紋與審查紀錄為準。

## 流程索引

| Feature ID | 已採用範圍與流程圖 | 入口與主要符號 | 相依功能 |
| --- | --- | --- | --- |
| `download.batch` | [勾選、預覽、查重、搬移、提交、重試與取消](download.batch.mmd) | [mobile-actions.js](../../uav-web/frontend/mobile-actions.js) 與 [mobile-actions.css](../../uav-web/frontend/mobile-actions.css) 管理手機選單；[video-selection.js](../../uav-web/frontend/video-selection.js) `createVideoSelection` 管理勾選、星印收牌及批次送出；[download-batch.js](../../uav-web/frontend/download-batch.js) `createDownloadBatch`；[index.html](../../uav-web/frontend/index.html) `downloadBatch.open`；[routes.rs](../../uav-web/src/routes.rs) `create_router`、`download_batch_handler`；[client.rs](../../uav-web/src/client.rs) `DaemonClient::download_batch`；[server.py](../../src/uav_downloader/daemon/server.py) `DaemonRequestHandler.do_POST`；[download_batch.py](../../src/uav_downloader/daemon/download_batch.py) `submit`、`move_duplicates` | `storage.destination`、`queue.enqueue`、`video.duplicates` |
| `storage.destination` | [儲存位置解析、衝突檢查、暫存容量與手動清理](storage.destination.mmd) | [download_batch.py](../../src/uav_downloader/daemon/download_batch.py) `folder_name`、`destination`；[nas.py](../../src/uav_downloader/daemon/nas.py) `load_settings`、`direct_destination`、`smb_destination`、`public_destination`；[storage.py](../../src/uav_downloader/core/storage.py) `storage_fs`、`registered_storage`；[task_manager.py](../../src/uav_downloader/daemon/task_manager.py) `staging_status`、`clear_staging`；[smb_storage.py](../../src/uav_downloader/core/smb_storage.py) `SmbStorage` | 無 |
| `queue.enqueue` | [批次任務建立、去重與持久化](queue.enqueue.mmd) | [task_manager.py](../../src/uav_downloader/daemon/task_manager.py) `TaskManager.add_task`、`_duplicate_reason`、`_save_tasks`、`start_dispatcher`、`DownloadTask.to_dict`；[download_files.py](../../src/uav_downloader/daemon/download_files.py) `video_key`、`DownloadFiles.snapshot`；[video_identity.py](../../src/uav_downloader/core/video_identity.py) `video_code` | `storage.destination` |
| `download.execute` | [暫存等候、下載、重試、發布、暫停與強制合併](download.execute.mmd) | [task_manager.py](../../src/uav_downloader/daemon/task_manager.py) `TaskManager._dispatch_loop`、`_staging_admit`、`_run_task_with_retries`、`_run_task`、`_retry_publication`、`force_merge_tasks`；[download_files.py](../../src/uav_downloader/daemon/download_files.py) `DownloadFiles.publish`、`export_partial`；[nas.py](../../src/uav_downloader/daemon/nas.py) `upload_video` | `queue.enqueue`、`storage.destination` |
| `subtitle.library` | [影片庫辨識、翻譯、發布及儲存重試](subtitle.library.mmd) | [影片庫任務 API](../../src/uav_downloader/daemon/subtitle_http.py) 接收字幕來源選項；[字幕任務](../../src/uav_downloader/daemon/subtitle_tasks.py) 檢查發布版本；[受管 Speaches](../../src/uav_downloader/subtitles/asr_library.py) 驗證辨識結果 | 無 |
| `video.duplicates` | [影片副本掃描、NAS 登入、回收、還原、保留及永久刪除](video.duplicates.mmd) | [duplicate_http.py](../../src/uav_downloader/daemon/duplicate_http.py)、[duplicate_index.py](../../src/uav_downloader/daemon/duplicate_index.py)、[duplicate_recycle.py](../../src/uav_downloader/daemon/duplicate_recycle.py) | `storage.destination`、`subtitle.library` |
| `queue.presentation` | [佇列摘要、送達回饋、容量與唯讀終端](queue.presentation.mmd) | [index.html](../../uav-web/frontend/index.html) `syncDelivered`、`renderTasks`；[外觀切換](../../uav-web/frontend/appearance-motion.mjs)、[山谷溪流](../../uav-web/frontend/appearance-landscape.mjs)、[Clarity 海浪](../../uav-web/frontend/appearance-scene.mjs)、[3D-2 海面](../../uav-web/frontend/appearance-wave.mjs)及[繪製器](../../uav-web/frontend/wave-parallax.mjs)；[queue-summary.js](../../uav-web/frontend/queue-summary.js)、[nas-settings.js](../../uav-web/frontend/nas-settings.js)、[Ink](../../tools/uav-tui/index.js) | `download.execute` |
| `nas.files` | [NAS 檔案的唯讀目錄瀏覽](nas.files.mmd) | [nas-browser.js](../../uav-web/frontend/nas-browser.js)、[nas_browser.py](../../src/uav_downloader/daemon/nas_browser.py) | `storage.destination` |
| `browse.missav` | [MissAV 清單判斷與 SupJav 搜尋](browse.missav.mmd) | [missav.py](../../src/uav_downloader/sites/missav.py) 驗證影片卡、靜態零筆及動態頁；[browse_service.py](../../src/uav_downloader/daemon/browse_service.py) 處理 MissAV 多詞交集、SupJav 繁簡查詢、背景預載與翻頁，並將錯誤轉到 Web | 無 |

每個圖節點的檔案與符號映射以 manifest 為準。`download_batch.py` 使用原生 Python AST 模式，所有頂層函式均有映射，內部 `same_destination` 屬於 `destination`。混合職責 Python 模組採 `python-module`，Rust 與 JavaScript 採 `tree-sitter-module`，以整模組 AST 排除格式與一般註解差異。符號模式保留函式層級影響判定。HTML、CSS 及未支援的行為設定仍採明示 `file` 模式，保守按位元組比較；任何模式都不表示該檔案所有功能已納入流程。

## 來源與文件責任

| 權威文件或輸入 | 維護責任與用途 | 與本流程的關係 |
| --- | --- | --- |
| [CONTRIBUTING.md](../../CONTRIBUTING.md) | 專案維護者；模組、安全及驗證要求 | 保留 NAS、HTTP、任務管理器的責任邊界 |
| [architecture.md](../architecture.md) | 模組維護者；既有架構 | 服務及儲存模組導航 |
| [web-ui.md](../web-ui.md) | Web 維護者；使用者操作 | 操作說明的既有位置，流程文件不取代它 |
| [issue-tracker.md](../agents/issue-tracker.md) | 需求提出者與維護者；GitHub Issues | 新需求與任務的正式位置 |
| [domain.md](../agents/domain.md) | 領域維護者；術語與 ADR 讀取規則 | 根目錄術語表與字幕 ADR 不屬於現行批次實作證據 |
| [同步政策](../agents/flow-docs-sync.md) | 交付準備代理與維護者 | 共用規則的唯一可追蹤位置；本機 `AGENTS.md` 載入它 |
| [contracts.md](contracts.md) | daemon、Web 與儲存維護者 | 批次邊界、錯誤、副作用及設定輸入；目前沒有其他批次 wire schema |
| [flow-manifest.json](../flow-manifest.json) | 修改受影響功能的代理與審查者 | 明示來源清單、MD5、AST 指紋、節點映射、相依與審查證據 |
| `docs/flow-documentation-research.md` | 研究文件作者 | 現有未追蹤研究稿，保留使用者內容，不作基線依賴或執行規則 |

`ui_prefs.json`、`nas.json`、`nas.key`、環境變數與遠端 NAS 是執行環境輸入，實際內容不加入 Git。其讀取邏輯與依賴宣告登記於 manifest；遠端內容或浮動套件的變化仍需獨立執行證據。

## 覆蓋邊界與缺口

manifest 的 include 清單界定本次盤點。它涵蓋現有批次前端、HTTP 轉送、目的地、佇列建立與持久化依賴；`download_batch*.py` 與 `download-batch*.js` 的新檔會被檢查器要求明示登記。其他新檔或新增跨模組依賴仍需來源審查，檢查器不會自動推導呼叫圖。

未覆蓋的第一方邏輯包括 MissAV 清單判斷以外的網站擷取、搜尋與瀏覽、下載任務的字幕翻譯細節、其他服務重啟後恢復行為、各網站擷取與片段下載實作、服務啟停與監督、佇列呈現以外的 WebSocket 與 CLI 功能、桌面程式、Watcher、建置與部署。`download.execute` 描述執行中的取消及重試邊界，不涵蓋全部網站擷取細節。批次新增任務成功回應也不代表影片已下載完成。

這是部分導入，不能宣稱全專案覆蓋。共用檔案雖以整檔摘要納入變更警示，其非批次功能仍為缺口；新增功能須連同依賴擴充流程及映射，不能只重算摘要。

## 交付與驗證入口

預設邊界為 PR 交付審查前，實際設定及完整操作依[同步政策](../agents/flow-docs-sync.md)。政策預設位置 `AGENTS.md` 因明示的本機專用規則覆寫為 `docs/agents/flow-docs-sync.md`；其餘採技能預設路徑。CI 由 `.github/workflows/web-check.yml` 驗證，文件維護與獨立審查由準備端代理依 [審查效率規則](../agents/review-efficiency.md)執行；未安裝 strict pre-commit hook。遠端是否將此檢查列為必要合併條件須另行核對。

交付時依[貢獻指南](../../CONTRIBUTING.md#qwen-單一階段交接)使用 [CI 監看指令](../../scripts/watch_web_ci.py)，把同一次執行與完整候選 SHA 綁定。讀取暫時失敗時重查同一次執行。合併仍需確認 GitHub 上該候選版本的必要檢查。

佇列派送與重啟恢復的測試入口見[暫存清除與等待任務驗證](../../.agents/skills/staging-cleanup-verification/SKILL.md)。同一筆等待任務以 ID 追蹤，核對容量升降、修改設定和重新載入狀態檔之後的排隊結果。

專案檢查器為 `tools/flow-docs/flow_checker.py`，獨立隔離回歸入口為：

```bash
python3 -m pip install -r tools/flow-docs/requirements-ast.txt
python3 -m unittest discover -s tests -p test_flow_docs.py
python3 tools/flow-docs/flow_checker.py impact --root . --base <BASE>
python3 tools/flow-docs/flow_checker.py check --root . --base <BASE>
```

`<BASE>` 使用此次交付真正的比較 commit。檢查結果只證明該候選內容的結構、摘要及審查紀錄一致；語意審查、執行結果、圖形視覺檢查、人類核准與遠端合併設定分別記錄於導入證據。圖上限為 25 個節點、分支深度 12；目的地圖保留驗證與各種 I/O 失敗分支，採較高深度以免為通過限制而刪減錯誤路徑。`.mmd` 尚無專案渲染入口，visual verification: pending。
