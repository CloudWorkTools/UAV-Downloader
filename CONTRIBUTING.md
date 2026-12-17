# 貢獻指南

本專案主要維護繁體中文 Web 介面與 NAS 擴充，並持續追蹤原作者下載核心。使用者文字及新增文件以臺灣慣用的繁體中文撰寫。

## 本機 Qwen4 派工

已安裝 Strata 的 Qwen4 與 OpenCode 2 時，可用專案的 Python 環境派工。每個可修改的既有檔案各列一次 `--file`，每個驗收檔案各列一次 `--test`。

```bash
.venv/bin/python scripts/run_qwen.py --file scripts/check_chrome_runtime.sh \
  --test tests/test_web_checks.py --timeout-seconds 600 '檢查 Chrome 結束後的清理流程，這次只讀取檔案'
```

工具先確認本機 8080 埠提供指定的 Strata 模型，服務未啟動時會用暫存設定啟動，結束後只關閉自己啟動的服務。派工逾時以秒計。工具設好匯入路徑與暫存設定目錄，派工成功後檢查變更範圍、執行 `git diff --check` 和指定的 pytest。

範圍檢查會比對 Git 追蹤檔和未忽略的新檔內容。它在派工後才檢查，無法限制程序存取，也不會自動還原異動。請在獨立工作樹執行，交付前檢閱差異。

## 模組邊界

- 網站解析與下載行為留在 `src/uav_downloader/sites/`，不匯入 Web 或 NAS 模組。
- `daemon/server.py` 負責 HTTP 資料轉接與驗證結果，不實作 SMB 協定。
- `daemon/task_manager.py` 負責任務狀態與下載生命週期，在下載前驗證 NAS 路徑，或在完成點呼叫 NAS 傳送介面。
- `daemon/nas.py` 管理 SMB 設定、帳密保存及檔案傳送，不依賴 HTTP handler 或前端欄位。
- `uav-web/frontend/video-selection.js` 管理選取狀態，透過傳入的下載方法送出任務，不直接依賴網站解析。
- `uav-web/frontend/nas-settings.js` 管理 NAS 表單；下載器不依賴這個檔案。
- 新增擴充先使用獨立模組，再透過明確的方法接入既有流程。避免在爬蟲內加入 UI 狀態、表單欄位或 NAS 帳密。

## 交付核對

接受多項需求或將原型轉為正式功能時，更新[需求交付狀態](docs/delivery-status.md)。逐項記錄原型、正式實作、CI 與部署證據；交付 UI 時核對正式頁面及指定的手機／桌面範圍。未驗證的項目保持待處理，原型獲確認不代表已部署。

## 開發檢查

Web 回歸測試與 CI 使用同一入口：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-docker.txt pytest PySocks customtkinter Pillow
PYTHON=.venv/bin/python bash scripts/check_web.sh
```

另需 Node.js 與 Chrome／Chromium。測試預設執行 `google-chrome`；其他位置可用 `CHROME_BIN` 指定。
修改核心時，另執行受影響的原有測試；修改 UI 時，檢查窄畫面、按鈕高度、空資料、重複送出與失敗後重試。

依修改功能選擇既有測試介面：

| 功能 | 測試責任與導航 |
| --- | --- |
| 任務操作與服務重啟 | `tests/test_daemon_downloads.py` 驗證任務狀態、持久化與取消清理；`tests/test_web_download_settings.py` 驗證批次設定與 HTTP 行為。 |
| 搜尋與來源擷取 | `tests/test_search_intersection.py` 驗證交集與增量分頁。`tests/test_firecrawl.py`、`tests/test_supjav_chrome.py`、`tests/test_supjav.py`、`tests/test_missav_parsing.py` 涵蓋擷取切換與站台解析。 |
| 字幕 API 與重試 | `tests/test_asr_api.py` 驗證辨識回應；`tests/test_subtitle_engine.py` 與 `tests/test_subtitle_provenance.py` 驗證生成流程與已產生字幕的重用。 |
| 背景更新與前端設定 | `tests/task_menu.cjs` 使用真實 DOM 驗證選單、焦點與表單；其他 `.cjs` 測試驗證選取與設定。 |
| 儲存與部署 | `tests/test_nas.py`、`tests/test_smb_storage.py` 驗證隔離儲存；`tests/test_deploy_remote.py` 驗證假的 SSH／Docker 呼叫與部署失敗處理。 |

新增 Web Python 回歸測試時，將模組接入 `scripts/check_web.sh` 的集中清單；新增前端 `.cjs` 測試會由入口自動納入。CI 直接使用此入口，文件只保留功能導航。

Web 檢查預設用固定資料執行搜尋基準，不連外。要量測站台速度，在已設定 Firecrawl 與 Chrome 的環境執行 `PYTHONPATH=src python3 scripts/benchmark_search.py --live`。兩輪 SupJav「絲襪」搜尋各自清除搜尋工作與標籤快取，第一輪立即翻頁，第二輪停留 15 秒再翻頁。停留時間不計入查詢時間。比較兩輪的筆數、順序與快取命中後，再量測 MissAV「人妻 熟女」取得完整第一頁的時間。外站更新可能改變排序，兩輪不一致時須檢查結果再重測。

佇列 API 或畫面有改動時，送 CI 前先用候選映像執行 `check_web_container.sh`。它會檢查實際頁面能否操作，以及預覽和容量查詢會送出哪些請求。

本機預覽與容器檢查沿用部署的 `--init` 和 `scripts/chrome-seccomp.json`。容器檢查會以一般使用者啟動 Xvfb 與 Chrome，開啟本機測試頁並核對複製的文字。可用 `bash scripts/check_chrome_runtime.sh 容器名稱` 單獨重測。

```bash
docker build -f Dockerfile.web -t uav-downloader:local .
docker build -f Dockerfile.web-tests --build-arg APP_IMAGE=uav-downloader:local -t uav-downloader:local-tests .
bash scripts/check_web_container.sh uav-downloader:local uav-downloader:local-tests
docker run --rm --user 1000:1000 --mount "type=bind,source=$PWD,target=/workspace,readonly" --workdir /workspace uav-downloader:local-tests
bash scripts/check_smb_batch_container.sh uav-downloader:local
```

正式 Web 容器檢查也使用測試映像中的瀏覽器載入完整頁面，驗證手機人像選單、影片選取、下載預覽、新增網址視窗與桌面控制；不提交下載或修改任務。快速 fixture 測試仍由共用回歸入口執行。

SMB 檢查另以隔離 Samba 驗證同批多任務的並行儲存。實際 NAS、ASR、模型品質與遠端容器掛載的驗證需要專用環境，離線回歸測試無法代替這些檢查。

`Dockerfile.web-tests` 沿用 `scripts/check_web.sh`，供本機與 CI 使用；它會設定子程序的 `PYTHONPATH`，任一 Python 或前端測試失敗即停止。可部署的 exact-head CI 完成正式映像、Web 與 SMB 檢查後，將同一份映像及識別資料保存為 GitHub Actions artifact。遠端部署工具核對產物後直接傳送該映像，不在本機重建或重跑整套映像測試；遠端的版本、映像、前端與 NAS 驗證仍必須通過。產物與操作規則見[部署版本保護](docs/agents/deployment-safety.md)。

SMB 測試使用獨立的測試帳號與共享目錄，勿使用正式影片目錄作為測試資料。保留本機檔案、未經使用者明確選擇不覆寫遠端既有檔案、錯誤不包含密碼，均為 NAS 擴充的必要行為。

部署與回滾前，依[部署版本保護](docs/agents/deployment-safety.md)核對線上版本、Git 歷史與部署鎖內狀態。

流程檢查另由 `Flow docs consistency` 執行；先依 `docs/agents/review-efficiency.md` 計算 AST 影響，再安排必要審查。格式或一般註解變更的 AST 相同時重用證據。執行前在測試環境安裝 `tools/flow-docs/requirements-ast.txt`。

## CI 與生產環境驗證

Linux 工作指定 `shared-runners` 群組及 `self-hosted`、`Linux`、`X64`、`shared` 標籤。Web 回歸測試由 `Dockerfile.web-tests` 在正式映像上加入測試依賴，使用獨立容器與唯讀原始碼；共用主機須提供 Docker。公開 fork 的 PR 不自動執行此自架工作，維護者審查後可手動派送。Windows 建置保留 Windows runner。

新增或修改 CI 時，必須針對當次變更目的加入可失敗的驗證，重現該變更要解決的實際操作。完成條件包含離線回歸、正式 Docker 映像的整合測試，以及部署後實際生產環境的驗證；三者分別記錄版本、執行命令、結果及未驗證範圍。未執行的生產驗證須標示未完成，不能以單元測試或模擬服務結果代替。

PR CI 使用隔離服務、測試帳密與獨立資料，生產檢查由部署程序沿用遠端既有設定。測試只在專屬暫存資料夾讀寫，完成或失敗後清理；保留原有影片、設定與下載紀錄。主服務切換後的生產檢查失敗時，部署程序回復舊版主服務；明確更新的附屬服務不隨主服務回滾。真實位址、帳密與資料內容留在環境內，不寫入倉庫或測試輸出。

SMB 批次下載的正式映像測試入口為 `bash scripts/check_smb_batch_container.sh IMAGE`，使用真實 Samba 驗證同批兩個任務的獨立連線、並行寫入、跨連線讀回與清理。 同一 CI 入口必跑 `tools/smb-ci/check_batch_append.py`，驗證兩批追加、重複影片略過、並行發布、取消、覆寫衝突阻擋，以及紀錄重載後的檔案內容保留；任一斷言失敗即阻擋檢查。部署程序在實際 NAS 執行相同的 `daemon.storage_smoke.check_batch_smb` 檢查。這個測試不擷取外站影片，不代表整部影片下載或播放器相容性已驗證。

同一入口及部署程序也執行 `daemon.storage_smoke.check_mp4_smb`，以自產 TS／fMP4 及實際中文、表情符號路徑驗證一般 MP4、faststart、片長、影音與跳轉解碼；成功或失敗都清理專屬暫存目錄。新增封裝檢查時延伸此共用函式，不另建臨時驗證腳本。

## UI 視覺驗收門檻

任何可見的 UI 變更都必須通過視覺驗收。這包含由後端變更造成的畫面差異，例如新欄位、進度、錯誤、播放結果或重新整理後的狀態。驗收通過前，PR 保持草稿，禁止合併或部署到正式環境。驗收所需的本機展示可先啟動。

1. 啟動本次候選版本，用測試資料操作實際介面。擷取受影響的畫面與狀態，包含變更涉及的成功、失敗或等待流程。若版面受視窗寬度影響，驗證相關的桌面與手機寬度。調整流水的波形、透明度或位置時，另以桌面與手機原尺寸分別錄製候選版與前版的連續短片，涵蓋波紋起點、流向及消散。涉及倒影時也涵蓋倒影變化。
2. 派一位未參與實作、可檢視圖片的 AI 子代理開啟截圖，核對使用者操作、關鍵資訊是否看得見，以及有無裁切或遮擋。流水動畫變更時，審查者也要觀看短片，對照前版確認波紋起點、流向及消散，並核對涉及的倒影變化。可請 Claude Code 審查。只提供候選版本、驗收條件及可分享的影像。不得傳送正式影片畫面、帳密、私人位址或其他私人資料。
3. 在 PR 或交付紀錄保存候選提交、操作步驟、畫面尺寸、截圖及適用的短片連結、審查者及具體結論。審查使用 `PASS`、`FAIL` 或 `BLOCKED`。缺截圖、未實際開圖、流水動畫缺短片或未觀看、無法派到獨立審查者、有阻擋問題或證據與候選版本不符時，維持交付封鎖。修正後重擷取受影響的狀態並複查。

CI 和 DOM 斷言仍須通過。視覺審查以實際畫面為證據，截圖存在或檢查通過本身不等於有人看過畫面。

Web CI 在 `web-visual-*` 產物保存隔離環境的手機批次預覽、桌面選取畫面與三種寬度的暫存清除確認視窗，連同實際候選提交和檔案雜湊。擷取前會確認頁面樣式已套用。本機暫存畫面沿用同一個瀏覽器入口，見[暫存清理驗證技能](.agents/skills/staging-cleanup-verification/SKILL.md)。交付紀錄須連結所用的 CI 執行或接手者可開啟的本機證據。

## 合併前的本機展示門檻

每個 PR 合併前，必須先在本機部署本次候選版本，使用隔離設定和測試資料，確認版本、服務健康及受影響的操作可用。向使用者交付可直接開啟的本機網址、候選提交、操作步驟及預期結果，並在 PR 或交付紀錄保存這些證據。完成展示前保持待驗證，不得合併。CI、截圖及正式站都不能代替本機展示。

建立預覽前，先提交要展示的變更。用 `python3 scripts/preview_web.py` 核對線上版本並從目前的 `HEAD` 建置隔離的本機容器。只核對版本可加 `--check-only`。詳見[部署版本保護](docs/agents/deployment-safety.md#部署前預檢)。

佇列 API 或畫面有改動時，先跑容器檢查，再擷取畫面供審查。下列指令使用新或空的證據目錄。容器檢查通過後，程式才會交付含暫停任務和暫存容量的本機預覽網址。

```bash
python3 scripts/preview_web.py --verify --demo --evidence-dir /tmp/uav-preview-evidence
```

需要使用者親自驗證時，維持本機展示可用，讓使用者完成操作。仍需通過適用的 CI 與獨立視覺驗收。合併後若要部署正式環境，依[部署版本保護](docs/agents/deployment-safety.md)執行。

## Qwen 單一階段交接

使用 Qwen 模型進行開發時，遵循單一階段交接流程：每次只跑一位 worker，交接內容僅包含分支名稱、提交 SHA、執行命令與關鍵輸出。

1. 依[流程文件審查指引](docs/agents/review-efficiency.md)執行 `flow_checker.py impact`，用輸出決定交給審查者的範圍。
2. 在派工環境用 `gh auth status` 唯讀確認 GitHub 登入。如果 OpenCode 使用隔離的 `XDG_CONFIG_HOME`，將 `GH_CONFIG_DIR` 指向原有的 GitHub CLI 設定目錄。
3. 推送後由主控執行 `python3 scripts/watch_web_ci.py <run-id> --head <candidate-sha>` 追蹤 `CloudWorkTools/UAV-Downloader` 的 Web CI。腳本核對完整候選提交，讀取暫時失敗時重查同一執行，取得最終結果後只在 CI 成功時回傳 `0`。保存執行 ID、候選提交、驗證命令與結果。

## 推送前的說明與截圖

推送可見功能變更前，同步更新 README 與對應使用說明。介面或操作流程有變更時，從實際執行的版本重新擷取相關畫面，存入 `docs/assets/` 並更新文件引用；截圖須隱去影片內容、私人位址、帳號、路徑與任務細節。確認圖片可開啟、相對連結正確，且說明符合目前行為後再提交推送。

## 上游相容性

請將爬蟲修正、Web 操作與 NAS 功能分別放在各自模組，讓上游更新容易比較。公開 CLI、既有設定遷移及下載器方法須保持相容；確實需要修改時，連同呼叫端與回歸測試一起調整。

上游同步規則見[上游更新維護](docs/upstream-sync.md)。不提交帳密、Cookies、下載影片、模型或個人日誌。原作者與第三方授權聲明須保留。
