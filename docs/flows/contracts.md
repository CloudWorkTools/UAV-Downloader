# 批次提交邊界與共用契約

本文件記錄現行 Web 批次提交的可觀察邊界。來源為 [download_batch.py](../../src/uav_downloader/daemon/download_batch.py)、[server.py](../../src/uav_downloader/daemon/server.py)、[task_manager.py](../../src/uav_downloader/daemon/task_manager.py) 與 [download-batch.js](../../uav-web/frontend/download-batch.js)。模組與安全要求以 [CONTRIBUTING.md](../../CONTRIBUTING.md) 為準；本文件不替代它。

## HTTP 邊界

| 方法與路徑 | 輸入與作用 | 成功輸出 | 失敗 |
| --- | --- | --- | --- |
| `POST /api/download/batch` | JSON 物件；依 action 預覽或提交 | 200；預覽資料或帶有 `tasks` 的提交資料 | daemon 授權失敗 401；JSON 讀取／ValueError 400；其他例外 500；Rust 連線或回應解析失敗 502 |

Rust 的 `download_batch_handler` 與 `DaemonClient::download_batch` 原樣轉送 JSON，保留 daemon HTTP 狀態。daemon 可配置 Bearer 或 `X-Auth-Token` 驗證，未設 token 時允許請求。daemon 的 `_read_json_body` 只解析 JSON，未保證結果為物件；非物件輸入可能在使用 `.get` 時造成 500，不能宣稱有完整 schema 驗證。

### 批次請求

| 欄位 | JSON 型別 | 省略時 | 使用與限制 |
| --- | --- | --- | --- |
| `action` | string | 無預設 | `preview` 或 `submit`；其他值拒絕 |
| `storage` | string | `query` | `query` 使用資料夾名稱；`settings` 使用設定的根目錄 |
| `name` | string | 空字串 | query 模式限 1000 字元，清理禁用字元、尾端空白及句點後截至 100 字元；空名稱轉為當日預設名稱；Windows 保留名稱加前綴；settings 模式忽略 |
| `policy` | string | `new` | `new` 建立新目錄；`merge` 合併；`overwrite` 記錄後續允許覆寫同名輸出，不會在提交時刪除舊檔 |
| `naming` | string | `date` | `date`、`number`、`custom`；new 衝突時前兩者找可用名稱，custom 不允許同名提交 |
| `expected_destination` | string | 無預設 | submit 時必須與重新計算的顯示目的地相等 |
| `subtitle_request` | object or null | 無 | 選用字幕階段、設定檔、語言與推理選項；提交前驗證並建立設定快照，null 視為未提供 |
| `urls` | array of string | 無預設 | submit 需要 1..500 個網址，每個以 `http://` 或 `https://` 開頭且不超過 4096 字元；這不是完整網址或支援網站驗證；同字串去重後依原順序建立任務 |
| `force_urls` | string array | `[]` | 只接受本次 `urls` 內的網址；選擇仍要下載時略過已索引完整副本的自動略過規則 |
| `request_id` | string | 無預設 | submit 需要非空且不超過 100 字元；對應程序內有限快取 |

上述有預設值的欄位只在省略時採預設；明示 `null` 不等於省略。`storage`、`policy`、`naming` 的 null 會拒絕；query 的 `name` null 會拒絕；submit 的 `urls`、`request_id`、`expected_destination` null 也不符合驗證。未知欄位通常不參與操作，但相同 request_id 的整個 body 比較會包含它們。

### 預覽與提交回應

| 欄位 | JSON 型別 | 意義 |
| --- | --- | --- |
| `success` | boolean | 成功為 true |
| `name` | string | 解析後的資料夾名稱；settings 模式為空 |
| `destination` | string | 最終顯示目的地；遠端模式為編碼的 SMB URL |
| `base_destination` | string | 設定的顯示根目錄 |
| `exists` | boolean | 改名避開衝突前的目標是否存在 |
| `file_count` | number (integer) | 最終目標中的一般檔案數，不含 `.uav-` 前綴檔案 |
| `busy` | boolean | 同一顯示目的地有未終結任務；paused 也視為忙碌 |
| `overwrite_busy` | boolean | 同一目的地存在未完成的 overwrite 任務 |
| `can_submit` | boolean | 目的地不忙碌，或採 merge 且沒有未完成的 overwrite 任務；並且不存在 custom/new 同名衝突 |
| `tasks` | array of object | 僅 submit 回應包含；每項由 `DownloadTask.to_dict` 序列化，完整欄位以該來源為準；可包含 skipped 任務 |

daemon 錯誤物件為 `{"success": false, "error": "訊息"}`；Rust 自己產生的 502 只有 `error`。預覽失敗只顯示錯誤；提交收到伺服器拒絕會清除待重試內容並重新預覽。未收到可解析回應時，前端保留相同 body、request_id 與勾選，鎖住選項供重試。

## 共用輸入與副作用

| 邊界 | 執行輸入與責任 | 錯誤與限制 |
| --- | --- | --- |
| 一般偏好與路徑 | `config.py` 讀 `ui_prefs.json`；批次根目錄依 download_dir、`DOWNLOAD_DIR`、工作目錄下 download 決定；`paths.py` 與 metadata 定義資料位置 | 讀取一般偏好失敗回空設定；NAS 設定失敗會拋出 `NasError` |
| NAS 與儲存 | `nas.py` 讀 `CONFIG_DIR` 或產品目錄的 nas.json/nas.key；direct 驗證網路掛載；smb/upload 用 `SmbStorage` 獨立 connection cache 存取遠端 | 預覽可連線及讀取目錄，但不建立批次目錄；退出後解除註冊並關閉連線；虛擬 SMB 根目錄沒有連線時失敗，不退回本機 |
| 批次資料夾 | commit 再核對顯示位置、忙碌狀態與衝突，之後建立資料夾 | 任務新增或持久化失敗只回復新增的任務及佇列，已建立資料夾可能保留；目的地建立失敗也不承諾目錄回復 |
| 佇列與快照 | `add_task(..., defer_start=True)` 建立任務並保存目的地快照；每個 SMB 任務取得獨立虛擬根；批次策略只略過相同影片的未完成任務 | skipped 任務仍會出現在回應與快照。批次提交鎖只涵蓋此管理器，並非跨程序交易 |
| 持久化 | `_save_tasks` 排除 NAS password/password_encrypted/password_saved；字幕請求持久化 profile_json、credential_ref 與 snapshot_id，但未保存 reasoning_verification_json；寫入 .tmp 並 fsync 後以 os.replace 取代；相同快照不重寫 | 無 state_path 或持久化已停止時直接返回；不代表已儲存磁碟。寫入成功後的啟動派送或回應序列化失敗不在新增任務回復範圍 |
| 識別碼快取 | 字幕要求會在查詢快取前重新驗證及快照；驗證通過後，相同 request_id 與相同 body 回傳快取結果，不同 body 拒絕；最多保留 100 筆，超過移除最舊一筆 | 僅程序內記憶體，重啟／淘汰後無跨次冪等保證；設定檔變更或移除可能使重試在快取查詢前失敗；快取在啟動派送與序列化之後才寫入 |
| 瀏覽器狀態 | localStorage 的 `uav-download-storage` 記住 query/settings；預覽版本號忽略過時回應；成功才移除本次勾選 | 請求仍在等待期間阻止取消；結果不明的請求結束後仍可取消視窗，此時不再送出請求，但不會撤回伺服器可能已建立的任務。重新開啟會清除 pendingRequest 並產生新 request_id，不能再用舊識別碼確認結果；完成提交後的任務取消屬未採用流程 |

NAS 帳密、真實位址、影片與任務狀態檔不是文件輸出。依賴版本宣告納入 manifest 以捕捉檔案變更；浮動版本實際安裝內容及遠端服務狀態需另行驗證。
## 影片庫辨識與字幕發布

`POST /api/subtitles/tasks` 的影片庫項目以 `library_translation: true` 指定。選用布林欄位 `force_asr` 預設為 false。設為 true 時，任務略過既有日文 SRT，使用受管 Speaches 服務。設定 `trial_seconds: 120` 時只儲存試翻結果供預覽。

受管辨識流程直接使用原片語音區間與逐詞時間，另行驗證字幕時間、切塊接縫及連續重複。品質重試仍不合格時，失敗狀態附帶原片時間，保留目的地已有字幕。此流程獨立於舊辨識快取。

整片完成後，字幕發布在目的地鎖內寫入版本紀錄，再寫字幕檔。儲存重試先核對當時的發布版本。相同字幕目的地已登記較新的發布操作時，舊任務的重試失敗。若寫入結果不明，保留較新操作的版本紀錄，由該操作重試。另有手動選版發布入口。既有人工字幕的覆寫規則沿用，試翻結果不寫入影片旁。


## 強制合併片段

瀏覽器以 `POST /api/download/action` 送出 `action: "force_merge"` 和非空的 `task_ids` 文字清單。單項、所選及全佇列共用此操作。後端去除重複 ID，將可合併的任務列在 `accepted`，不存在或當時不可合併的任務列在 `skipped`。接受表示已排入處理，結果由任務狀態回報。

`GET /api/download/tasks` 每個任務的 `can_force_merge` 由後端當下計算。位元組傳輸的任務會保留其進度單位。沒有保存進度單位的舊紀錄先依進度計數顯示操作，由工作程序執行時核對實際片段。沒有可用片段時暫停並顯示續傳提示，原暫存檔留供續傳。下載中的任務先等待目前寫入結束。工作程序使用單一任務目錄中的完整合併檔。若尚未合併，依編號讀取完整片段，略過仍在寫入的 `.part`。合併分片時，`phase_done` 和 `phase_total` 回報已合併與可合併的分片數，前端據此顯示百分比。等待舊工作收尾、封裝或儲存時，前端顯示階段名稱與不定量進度條。切換期間延遲收到的原下載計數不會顯示為強制合併進度。原指定目錄發布成功後，任務標為 `completed`，保留用於此次封裝的原分片或完整合併檔。清單回傳 `force_merged_file`，其值為實際檔名。檔名以「【強制合併】」開頭，碰到同名輸出會加字尾，不覆寫現有影片。若已成功發布但結束儲存連線時失敗，任務維持完成並顯示錯誤。服務重啟時，保存為合併中的任務會恢復為暫停。合併中斷或失敗時可以再次送出請求，前提是分片或完整合併檔仍在。取消下載仍依既有任務清理規則處理；已成功另存的成品獨立保留。

## 下載片段補抓狀態

`GET /api/download/tasks` 透過既有的 `phase` 顯示補抓輪次、剩餘片段數與最近的失敗類型。等待下一輪補抓時速度歸零。片段補抓耗盡時，整筆任務重試的等待階段保留片段失敗資訊；最終失敗由 `error` 回報。已寫完的片段保留供續傳。

## 清除已完成下載紀錄

前端以 `POST /api/download/action` 送出 `action: "clear_completed"`，並用 `task_ids` 傳送選定類別的非空 ID 清單。後端只移除當下已完成且工作已結束的指定紀錄，回傳 `removed` 筆數。省略 `task_ids` 時沿用批次清除所有已完成紀錄。影片及下載歷史均保留。

## 本機暫存區

`GET /api/settings` 的 `staging_available_bytes` 為已儲存暫存路徑所在磁碟的可用位元組數。停用或無法取得時回傳 `null`，空間用完時回傳 `0`。`staging_refresh_seconds` 為 1 至 300 的整數，預設 5，由 `POST /api/settings` 儲存，並由設定與 `staging_status` 查詢回傳。它只控制畫面查詢頻率。

`POST /api/download/action` 的 `staging_status` 同時回報 `enabled`、`path`、`available_bytes`、`total_bytes`、`waiting_count` 及 `failed`。兩項容量取自同一次磁碟查詢，無法取得時回傳 `null`。佇列僅在容量有效時顯示已使用比例，並比對同一路徑及同一總容量的連續樣本。傳入 `capacity_only: true` 時省略 `failed` 及工作目錄掃描。下載佇列開啟且分頁可見時，依設定間隔使用精簡回應。手動更新或相關任務狀態改變時採用完整回應。每筆可清理項目含 `task_id`、`name`、`staging_bytes` 和該任務的 `staging_dir`。

容量明細的可清理項目沿用 `failed` 陣列，`waiting: true` 表示該任務正在等待暫存空間。使用者確認後以相同端點送 `action: "clear_staging"` 和單筆 `task_id`。後端只允許失敗或等待空間且未執行的任務，重新驗證本機工作目錄及輸出歸屬，才刪除工作目錄。清除等待中的暫存會暫停該任務。既有任務紀錄、發布檔與 NAS 資料保留。再次開始時重新下載該筆暫存。

一般下載、強制合併與立即下載共用暫存檢查。同一顆暫存磁碟同時只執行一筆。新任務在暫存磁碟開工預留 5,000,000,000 個可用位元組。一般下載估算一份額外影片的空間。強制合併原始片段時估算兩份，已有完整合併檔時只估算封裝輸出。已備齊片段或已有完整合併檔且可開工的任務優先。等待不占工作名額，條件允許後自動開始。

啟用本機暫存的 HLS 任務在寫入片段前檢查剩餘容量，將當前片段、後續合併與封裝都算入，合併開始前再以實際片段大小核對。一般下載可在派送時發現空間不足，或在暫存寫滿後，改用另一顆磁碟上的最終儲存位置。NAS 上傳模式會改在原指定的 NAS 目錄續傳及發布。轉移會先複製可確認歸屬的工作目錄，確認副本後儲存新位置和原暫存清理紀錄，隨即清掉原暫存，再用同一份片段或合併檔續傳。如切換後清理失敗，任務保留目的地副本，下次續傳或取消時補清。

若無法改用最終儲存位置，但暫存可用容量可能恢復且已知所需容量，保留片段，以 `status: "pending"` 和 `phase: "等待暫存空間"` 回到佇列。達到所需容量後，排程自動續傳。總容量不足或無法算出需要多少空間時，任務保留失敗狀態。等待或失敗原因由 `error` 回報。

任務完成目的地切換後，快照的 `staging_fallback` 為 `true`。Web 佇列在該筆影片仍在處理時顯示「改用最終儲存」及 SVG 圖示，重新整理畫面後仍可辨認。

使用暫存區的 SupJav 直連 MP4 採連續寫入。轉移後沿用已寫入的檔案，向來源要求未下載的位元組。來源拒絕續傳或回傳的內容範圍、檔案大小或識別資訊不一致時，保留已下載的資料並回報錯誤。

## 影片副本掃描與回收

查重服務只使用伺服器設定的下載或 NAS 根目錄。掃描記錄位置與檔案身分；取消或讀取失敗時不把未確認的紀錄標為缺檔。依番號及檔案內容產生的分組分開呈現，內容一致需完整雜湊確認。播放及回收前重新核對副本身分。

回收、還原及永久刪除需經可信 HTTPS 代理與 daemon 本機認證，並使用已設定 NAS 主機及分享區的帳號登入；工作階段保存在記憶體，十五分鐘過期，操作使用登入者的 SMB 權限。掃描、播放、預覽及查看回收紀錄不需登入。回收預覽回傳完整路徑、可辨認的專屬附檔及是否支援安全回收；其他可用副本數只計入重新確認且同番號與分片標記相同，或完整 SHA-256 一致的副本；有候選位置無法確認時為空值。本機及直接掛載儲存目前不支援安全回收。

原生 SMB 回收在下載及字幕任務閘門內使用單一控制代碼核對身分與重新命名，禁止覆寫。回收紀錄保存 UTC 建立時間及完成狀態；完整紀錄預設七天後由背景工作使用服務 NAS 帳號逐筆核身刪除，部署管理者可改為手動。既有無時間紀錄、未完成回收、開始還原的紀錄，以及直接永久刪除中斷的紀錄不自動清理。保留設定損壞或無法讀取時，自動清理暫停並顯示提示；仍可查看及手動處理紀錄。背景清理遇下載或字幕任務使用中時停止當次操作，稍後再檢查。直接永久刪除先建立不可自動清理的可恢復紀錄，逐項以同一 SMB 控制代碼核對並刪除；使用者亦可逐筆刪除回收紀錄，失敗時保留剩餘資料。還原遇同名保留兩份，已移動附檔採相同名稱；影片已還原後的附檔衝突須先排除才能重試。共用或歸屬不明的附檔留在原位。

批次確認先查詢索引。已驗證的同網址副本歸入「已下載」，只有其他候選副本或下載歷史時歸入「待確認」，查無副本及歷史時歸入「尚未下載」。分組預設收合，顯示已選及總數，提交保持原網址順序。查詢失敗時介面停用提交。提交時再檢查每筆未選擇仍要下載的網址；副本仍可確認、沒有分片標記、來源網址與解析度偏好相符，且已探測高度與該偏好一致時，建立為略過任務。掃描可補登檔案位置，但不會補回來源網址與下載畫質；缺少這些資訊時不會自動略過。索引資料庫無法開啟會使任務管理器初始化失敗。

## 下載佇列完整刪除

選單提供已完成的直接 SMB 下載「完整刪除」選項。瀏覽器以 `POST /api/duplicates/task-delete/preview` 傳入 `task_id`，顯示影片路徑及專屬附檔。確認後以 `POST /api/duplicates/task-delete` 傳入同一任務 ID、副本 ID `id`、預覽回傳的 `token` 與 NAS 登入 `session`。刪除沿用可信 HTTPS、本機認證、SMB 同一控制代碼核身及使用中檢查。

新成品依索引中的任務 ID 核對歸屬，重跑字幕後仍可依同一任務 ID 核對。沒有索引任務 ID 的舊成品須符合原任務已發布路徑、來源網址及檔案修改時間範圍。多筆完成任務指向的同一檔案或歸屬無法確認時停止。專屬附檔包括字幕來源紀錄及另存的字幕結果。完成檔案刪除後才移除佇列紀錄，下載歷史保留。檔案只刪除一部分時，保留原任務與回收紀錄。檔案已刪除但佇列寫入失敗時，保留任務紀錄供手動移除。
