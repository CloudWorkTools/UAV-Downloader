# 需求交付狀態

每項已確認需求分別記錄原型、正式實作、CI 與部署證據。原型通過只代表視覺或互動方向獲確認；有正式介面的需求須核對實際頁面，才能標示已部署。需求與規格仍以 GitHub Issues 為主，本頁保存交付證據。

## 使用方式

開始或恢復一項需求時新增或更新一列。交付時逐列對照使用者要求、正式頁面的操作與提交，附上 CI 執行連結及生產驗證範圍。未執行、阻塞及不適用必須明寫；不能以其他列已完成推定整組需求完成。

狀態使用「待處理」、「進行中」、「已驗證」或「不適用」，並附證據。部署工具改善若尚未在下一次正式部署使用，須與唯讀生產檢查分開記錄。

## 山谷與海浪的介面切換

| 需求 | 正式實作 | 候選驗證 | CI 與部署 |
| --- | --- | --- | --- |
| 新版還原山谷，3D 接手海浪 | 新版顯示山谷溪流，3D 顯示風雨海景。兩種介面共用書冊、星印與送達回饋 | 桌面 1440 × 900、手機 390 × 844 驗證切換、勾選保留、重新整理、動態控制及靜態備用圖 | 見交付 PR 的 CI 與部署回執 |

[桌面新版](assets/web-appearance-valley-desktop.webp) · [手機新版](assets/web-appearance-valley-mobile.webp) · [桌面 3D](assets/web-appearance-storm-desktop.webp) · [手機 3D](assets/web-appearance-storm-mobile.webp)

## 海浪背景與介面切換

| 需求 | 原型與正式實作 | 候選驗證 | CI 與部署 |
| --- | --- | --- | --- |
| 新版重繪風雨海景 | 本機原型確認構圖。候選版用 Clarity 繪製翻浪、雨絲、船隻浮動與船尾水波，支援暫停、減少動態及靜態海景 | 桌面與手機截圖、暫停及 WebGL 中斷驗證，GPU 讀回確認船尾水波擴散和消散 | 見本版合併 PR 的 CI 與部署紀錄 |
| 三種介面水平排列 | 經典、新版及 3D 選項在同一列，保留原生鍵盤操作及瀏覽器偏好 | 320 至 1440 像素檢查同列、文字、觸控高度和鍵盤焦點 | 見本版合併 PR 的 CI 與部署紀錄 |
| 3D 場景與送達回饋 | 3D 介面提供粒子暫停和光球。新版佇列在下載完成時保留文字印章與包裹動畫 | 桌面與手機驗證光球、暫停及退回靜態背景；送達動畫驗證落地、斷線與暫停 | 見本版合併 PR 的 CI 與部署紀錄 |

[桌面新版](assets/web-clarity-desktop.webp) · [手機新版](assets/web-clarity-mobile.webp) · [手機 3D](assets/web-3d-workbench-mobile.webp)

## NAS 檔案、容量與影片索引

| 需求 | 正式實作 | 候選驗證 | CI 與部署 |
| --- | --- | --- | --- |
| 依設定目錄定期同步影片索引，下載前複核候選副本 | 預設每 6 小時同步，可調整、停用或立即同步 | 隔離 Samba 驗證外部新增、搬移與斷線保留成功紀錄 | 見 [PR #83 的檢查與部署紀錄](https://github.com/CloudWorkTools/UAV-Downloader/pull/83) |
| NAS 容量定期更新 | 預設 60 秒，最短 15 秒。同一連線設定共用查詢 | 隔離 Samba 驗證斷線保留上次成功值 | 見 [PR #83 的檢查與部署紀錄](https://github.com/CloudWorkTools/UAV-Downloader/pull/83) |
| 手機及桌面操作的唯讀 NAS 檔案頁 | 單層瀏覽與分頁。區網外沿用經授權的 Tailscale 入口 | 隔離 Samba 與桌面／手機瀏覽器驗證 320、390、1440 px，以及空目錄、讀取中、離線重試與容量舊值 | [PR #83](https://github.com/CloudWorkTools/UAV-Downloader/pull/83)記錄正式驗證範圍 |

候選畫面使用示範資料。 [桌面檔案清單](assets/web-nas-files-desktop.png) · [手機檔案資訊](assets/web-nas-files-mobile.png) · [桌面 NAS 設定](assets/web-nas-index-settings.png)

重現方式見 [NAS 功能規格](superpowers/specs/2026-12-08-nas-sync-capacity-browser.md)及 [NAS 驗證技能](../.agents/skills/nas-verification/SKILL.md)。

## 瀏覽工作台與暫存動態

| 需求 | 正式實作 | 候選驗證 | 部署 |
| --- | --- | --- | --- |
| 桌面與手機工作台、來源與分類、跨頁選片及下載確認 | `126f302` | Chrome 於 1440、390、320 px 驗證。獨立視覺審查 PASS | 2026-12-01 隨 [PR #53](https://github.com/CloudWorkTools/UAV-Downloader/pull/53) 部署 `8b87793`。正式站健康、版本及前端資產核對通過。[正式映像 CI](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/46654330653) |
| 暫存容量增減、等待、自動開始，以及 NAS 儲存容量 | `126f302` | 隔離 Docker 映像以合成 HLS 驗證等待、清理及自動開始。獨立視覺審查 PASS | 同版部署。正式佇列三次容量回報約每 5 秒更新時間，可用容量均為 2.33 GB，畫面與 API 相符。本次未觀察到正式磁碟容量增減。部署時的暫存讀寫、NAS、批次與 MP4 檢查均通過。 |

獨立審查者為 `Codex /root/workbench_gate`。候選畫面採用示範影片及隔離容量數值。

- 在瀏覽頁選取兩部影片，切換來源、分類或搜尋後核對選取保留。開啟底部下載確認，在手機確認兩個操作按鈕均可見。取消後核對選取沒有清空。 [桌面 1440 px](assets/web-workbench-browse-desktop.png) · [手機 390 px](assets/web-workbench-browse-mobile.png) · [手機 320 px](assets/web-workbench-browse-320.png)
- 在佇列核對等候與失敗暫存。取消清理時檔案保留。確認清理後，示範容量回升至 5.00 GB，等候任務自動完成；ffprobe 讀到 100 幀，既有輸出檔保留。 [手機等候](assets/web-workbench-staging-mobile.png) · [手機清理確認](assets/web-workbench-staging-confirm.png) · [桌面容量回升](assets/web-workbench-queue-desktop.png)
- 重跑暫存回歸時，從專案根目錄執行 `node tests/web_staging_space.cjs`，再執行 `PYTHONPATH=src python3 -m pytest -q tests/test_daemon_downloads.py -k staging`，核對容量讀取、等待及恢復派送。
- 在正式站重查容量更新時，先開啟瀏覽器開發者工具的「網路」，再切到下載佇列並讓分頁保持可見。等連續三次 `POST /api/download/action` 的請求含 `action: "staging_status"` 與 `capacity_only: true`。核對間隔約 5 秒、畫面「回報時間」更新，以及可用容量與回應的 `available_bytes` 相符。

## 日夜場景、四季與搜尋書冊

| 需求 | 原型與正式實作 | 候選驗證 | CI 與部署 |
| --- | --- | --- | --- |
| 依本機時間呈現日月升落與光影 | 以正式山水場景試作並整合至 `abcf963` | 台北與紐約時區測試。Chrome 擷取六個時段，另比較前後版溪流 | 以此變更的 PR 檢查及部署紀錄為準 |
| 首頁手動選四季或跟隨日期 | `abcf963`。本機月份與手動偏好共用四季色盤 | 四季各拍日夜畫面。核對 320 px 下拉、重新載入、月份交界及減少動態時手動換季 | 以此變更的 PR 檢查及部署紀錄為準 |
| 搜尋結果以牌卡呈現在書冊並翻頁 | `abcf963`。桌面雙頁，手機單頁 | 核對開冊、前後翻頁、舊回應、跨頁勾選、鍵盤焦點與下載預覽取消 | 以此變更的 PR 檢查及部署紀錄為準 |

實際畫面、操作及影像審查見[日夜與搜尋書冊驗收](flow-evidence/runtime/daylight-search/validation.md)。

## 已交付功能

| 需求與驗收範圍 | 原型 | 正式實作 | CI | 部署與限制 |
| --- | --- | --- | --- | --- |
| 相同目的地可追加不同影片，略過重複影片；保留覆寫衝突保護 | 不適用 | 已驗證：`e56d850`；SMB 專項 `29e5a38` | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39727113568) | 已驗證：實際 NAS 追加、內容及清理檢查；不代表外站影片整段下載與播放器相容性 |
| 單筆「立即下載」超過一般同時下載數，避免重複啟動 | 不適用 | 已驗證：`fae6946` | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39728054816) | 已驗證：正式環境獨立 TaskManager 驗證限制與去重；未強制啟動使用者的真實任務作測試 |
| 頁首與分頁的「女孩電影盒」品牌圖示，包含 README 預覽 | 已驗證：使用者確認圖稿 | 已驗證：`1207900` | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39733050204) | 已驗證：線上資產 SHA-256 與頁首／分頁引用；16px 細節較少 |
| 僅手機版使用右下角原本人像，瀏覽選取與下載佇列分層操作；桌面保持原介面 | 已驗證：使用者確認混合 SVG 人像及選單方向 | 已驗證：`87f4a89` | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39734966157) | 已驗證：正式頁面人像載入、手機固定位置、選取入口、新增網址視窗及桌面控制；89 個任務保留並恢復，未測實體手機 |

## 本次回顧改善

| 已接受項目 | 原型 | 正式實作 | CI | 部署與限制 |
| --- | --- | --- | --- | --- |
| 1. 逐需求區分原型、實作、CI 與部署 | 不適用 | 已驗證：本頁及 CONTRIBUTING 交付規則；既有四項功能逐列核對 | [已驗證：`2e7cec8`](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39737487198) | 不適用：文件；須逐列核對既有交付證據 |
| 2. 將安全暫停／恢復、相同提交 CI 及線上資產驗證納入部署工具 | 不適用 | 已驗證：`2e7cec8`；60 項部署測試及正式映像驗收通過 | [已驗證：`2e7cec8`](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39737487198) | 不適用於網站更新：本次不切換服務；正式部署工具的切換、回復與中斷恢復以隔離測試驗證，尚未在下一次生產部署使用 |
| 3. 完整正式介面手機驗收固定納入 CI | 不適用 | 已驗證：正式容器瀏覽器驗收及生產完整頁面檢查；保留快速 fixture 測試 | [已驗證：`2e7cec8`](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39737487198) | 已驗證：正式頁面選取、下載預覽、佇列新增視窗及桌面控制；僅預覽與讀取容量，未提交下載或重啟服務；未測實體手機 |

## 本次驗證證據（2026-10-22）

程式碼提交 `2e7cec8` 的[正式 CI](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/39737487198) 通過。後續文件提交補記這份證據，不改寫受測程式碼版本。

- 部署及容器閘門 focused 測試：67 項通過，包含提交不符、候選合併測試排除、快照中斷、部分恢復、容器停止／改名失敗及資產不符回復。
- 正式映像共用回歸：996 項通過、3 項略過、6 個 subtests 通過；前端測試、完整手機頁面驗收及 SMB 專項通過。
- 生產完整頁面：以受版本控制的 `tools/web-ci/check_mobile_actions.cjs` 驗證手機選取、下載預覽、佇列新增視窗與桌面控制；檢查僅允許下載預覽及容量讀取，未提交下載或重啟服務。
- 部署閘門：對上述真實 CI 執行 `check_ci`，相同提交、工作流程及實際 checkout 證明核對成功。
- 未驗證：實體手機；新部署保護尚未在生產執行完整切換或刻意中斷，恢復與回復行為目前由隔離測試覆蓋。

## 封裝診斷與回歸入口

| 已接受項目 | 原型 | 正式實作 | CI | 部署與限制 |
| --- | --- | --- | --- | --- |
| 保存可追查的 remux 底層錯誤 | 不適用 | 已驗證：`core/media_errors.py` 以執行緒分開保留最近 8 則 FFmpeg 錯誤，每則最多 512 字元，合併細節最多 2048 字元；URL、路徑及帳密欄位遮蔽後才保存。任務錯誤持久化，容器日誌附任務 ID 與失敗階段 | 已接入 `scripts/check_web.sh`；本機專項與完整 Python 測試通過，GitHub CI 尚未執行 | 尚未部署；只擷取 SMB PyAV 封裝錯誤，原始 libav 日誌不直接向上傳遞，避免輸出敏感資訊 |
| 核對既有失敗測試並接入共同入口 | 不適用 | 已驗證：命名與 Hanime 測試隔離使用者偏好；README 測試分別檢查 Web 首頁、上游桌面文件、相對連結及安全說明；三個模組及診斷、命名模式測試均接入共用入口 | 本機 `PYTHON=.venv/bin/python bash scripts/check_web.sh`、`.venv/bin/python -m pytest -q` 及 Docker 測試映像的共用回歸通過；GitHub CI 尚未執行 | 隔離 Samba 與正式 Web 映像的瀏覽器檢查通過；尚未部署，不操作生產任務 |

## 交付管線改善（2026-10-28）

| 已接受項目 | 原型 | 正式實作 | CI | 部署與限制 |
| --- | --- | --- | --- | --- |
| 1. 部署直接使用 CI 已測過的同一映像 | 不適用 | 已驗證：archive 雜湊、提交／run／attempt、映像 ID、拒絕及標籤競爭回歸 | [已驗證：`ded3e7d`](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/40613417649)；匯出、載入與 image ID 核對通過 | 已驗證：同一 CI archive 完成真實部署，未重建或重跑整套映像測試；約 96 秒 |
| 2. 主服務與附屬服務分開更新 | 不適用 | 已驗證：預設 app-only；--update-services 明確更新附屬服務；離線回歸通過 | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/40613417649) | 已驗證：6 個附屬容器的 ID、image ID 與啟動時間均未變；明確附屬更新的生產路徑本輪未執行，失敗不自動回滾附屬容器 |
| 3. 功能測試輸入只使相關審查失效 | 不適用 | 已驗證：27 項 flow checker 測試；含相依傳播、全域失效、格式重用及 staged 內容 | [已驗證：27 項檢查器測試及實際基準一致性](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/40613417649) | 不適用：部署不會執行流程審查工具；以 CI 與離線隔離倉庫驗證 |
| 4. 手機選單動畫中途檢查 | 不適用 | 已驗證：0／50／100% 時間軸、320／390px、1～7 個操作及三層跳返；舊 scale 錯誤會失敗 | [已驗證](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/40613417649) | 已驗證：完整頁面及 320px 動畫 0／50／100% 邊界與縮圖／頭像點擊；未測實機 Safari 或橫向畫面 |

### 已測映像的生產驗證

受測及部署提交為 `ded3e7d794d5f1ce92834fd6b130c2c84ebf63b3`，CI run `40613417649`、attempt `1`；後續文件提交只補記結果，不改變這次受測程式碼。CI 通過 1,178 個 Python 測試（3 個略過、21 個子測試通過）、前端回歸、正式容器與 SMB 檢查，再匯出與載入同一份映像。

- GitHub artifact：`12784322807`，353,164,683 bytes，保留三天。
- Archive SHA-256：`041a644471b0a752b989ef6538de41b6736af4ac1c2c081c988cc099e9d9d563`。
- 部署前驗證及遠端實際容器 image ID：`sha256:3b5d201ec17ac8d0b6c0db1c847c6aecc8c6e415672f421185b17460b75d40ff`。
- 實際命令：`python3 scripts/deploy_remote.py --ci-run 40613417649`，返回 0，總耗時 95.92 秒；此值包含下載與傳送，不是效能基準保證。
- 部署後健康、前端檔案雜湊、NAS 並行寫入／清理與中文 MP4 封裝／跳轉檢查通過。
- 使用既有正式頁面手機驗收入口，並對線上頁面取樣動畫時間軸；只建立瀏覽器記憶體內的影片 fixture，不提交下載。

## 下載佇列卡住後續改善

| 已接受項目 | 原型 | 正式實作 | CI | 部署與限制 |
| --- | --- | --- | --- | --- |
| 顯示片段補抓輪次、剩餘數及失敗原因 | 不適用 | 以 HTTP 403 驗證片段保留、名額釋放、下一筆啟動及手機與桌面畫面 | [主分支 `c903441` 通過](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/46625789181) | 已部署 `c903441`。手機與桌面的 403 情境在隔離候選驗證 |
| 送 CI 前檢查正式 Web 映像 | 不適用 | 既有正式容器檢查已在候選映像通過 | [主分支 `c903441` 通過](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/46625789181) | 不適用 |
| 部署前查詢暫存掛載、容量及佇列 | 不適用 | `deploy_remote.py --preflight` 及部署內建預檢完成，涵蓋父目錄及唯讀掛載 | [主分支 `c903441` 通過](https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/46625789181) | 已部署 `c903441`。正式機暫存與 NAS 寫入、清理通過，原有 28 筆任務均保留 |
| 補上 0 B/s 排查入口 | 不適用 | 已更新本機 `verify` 技能與功能地圖 | 不適用 | 不適用 |
