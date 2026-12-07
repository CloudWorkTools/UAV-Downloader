# 部署版本保護

部署前讀取遠端正在執行的完整映像版本；候選版本必須包含該提交，且必須通過同一提交的 Web CI。PR CI 檢查實際合併候選，不能作為 exact-head 部署產物；上游 candidate_sha 相容性測試也不能用於部署。

## 部署前預檢

派送正式映像 CI 前執行：

```bash
python3 scripts/deploy_remote.py --preflight
```

確認目前映像、暫存來源與掛載、可用空間、佇列狀態及是否有待恢復的部署紀錄。預檢以唯讀方式取得資訊，任務只輸出狀態筆數。標示「planned change」表示部署設定將變更掛載。來源缺失、現有掛載唯讀、服務無法取得狀態時，依實際情況處理後再派送 CI。一般部署也會在下載映像前執行預檢。

供使用者驗收的預覽沿用相同的唯讀預檢，即使尚未建立 PR。預覽指令在建置前核對候選 Git 歷史包含正在執行的提交，無法確認時會停止。建置只使用核對過的候選提交內容，工作樹尚未提交的變更須先提交再展示。交付時記下線上與候選提交，以及候選相對線上的功能範圍。

建立部署 PR 或準備合併前先執行相同命令。對照正式機提交、遠端 `master` 和本機候選。正式機提交尚未進 `master` 時，查看預檢列出的相關 PR 與目標分支，確認完整合併範圍。

## 已測映像重用

對待部署分支派送 exact-head CI：

```bash
gh workflow run web-check.yml --repo CloudWorkTools/UAV-Downloader --ref <branch>
python3 scripts/deploy_remote.py --ci-run <successful-run-id>
```

已下載該次 GitHub Actions 原始 ZIP 時，可重用同一份產物：

```bash
python3 scripts/deploy_remote.py --ci-run <successful-run-id> --artifact-zip <artifact.zip>
```

工具會向 GitHub 核對本次提交、執行次數、產物名稱及未過期狀態，並以 GitHub 提供的 SHA-256 驗證 ZIP，只解開 `metadata.json` 和 `image.tar`。接著執行與一般下載相同的映像和部署驗證。未提供 ZIP 時，工具先以最多八路分段下載原始 ZIP，每段最多嘗試三次並顯示完成的位元組；若分段失敗，改用串流下載，每十秒顯示已下載位元組，失敗或連續 60 秒沒有進度時，最多嘗試三次。

不要提供 candidate_sha；需要指定流程比較基準時，使用 comparison_sha。成功的 exact-head push／workflow_dispatch CI 才會在正式映像、Web 與 SMB 測試後匯出產物；映像內的前端也會與候選原始碼雜湊核對，再核對 Docker manifest 與 OCI 索引引用的檔案及封存檔內部物件的 SHA-256，核對載入後的 image ID，並建立及清理未啟動的容器。Actions artifact 名稱含完整提交及 run attempt，保留三天。

部署工具透過已登入的 gh 下載 CloudWorkTools/UAV-Downloader 的產物，驗證成功的工作流程、相同提交、run／attempt、必要步驟、封存檔與內部物件的 SHA-256、引用檔案的完整性、標籤、Docker image ID 及容器建立；下載缺少、過期或任何核對失敗均停止，不回退為本機建置。image ID 是 Docker config 的內容識別值，並非 registry manifest digest。部署只傳送已測 archive，不重建應用映像，也不再次執行完整離線測試。

未指定 --ci-run 時，工具會找該 HEAD 最近成功的 exact-head push／workflow_dispatch；若沒有可用產物，重新派送 CI。不要將不同提交或不同 attempt 的產物混用。

## 部署結果

部署成功時，終端輸出的 `Deployment receipt:` JSON 可用於交付紀錄。它包含正式機提交、CI 執行連結、實際健康與儲存檢查，以及佇列核對結果。可用 `set -o pipefail` 搭配 `tee` 保存整份輸出。

```bash
set -o pipefail
python3 scripts/deploy_remote.py --ci-run <successful-run-id> | tee /tmp/uav-deploy.log
```

## 主服務與附屬服務

一般執行 `python3 scripts/deploy_remote.py` 只更新主服務，沿用既有 Speaches、Firecrawl、網路與私人設定，不執行 compose。首次安裝或要更新附屬服務時，明確加上 --update-services；--with-firecrawl 是同義參數。--without-firecrawl 明確更新 Speaches，略過 Firecrawl 安裝，且不停止既有 Firecrawl。

更新附屬服務仍使用既有 compose 的健康檢查。該步驟失敗時不切換主服務，但已更新的附屬容器不會自動回滾；重試前檢查附屬服務狀態。

## 回收保留及 HTTPS 入口

完整回收紀錄預設保留七天，背景工作約每小時檢查一次。部署管理者可在遠端部署根目錄的 `config/recycle-retention.json` 寫入 `{"mode":"manual"}`，改為手動逐筆刪除；寫入 `{"mode":"7"}` 可恢復七天模式。改動以原子取代完成。手動模式不會中斷已經開始的單筆操作。設定無法讀取或格式不符時，自動清理停止，頁面仍可查看並手動處理紀錄。下載或字幕任務使用中時，背景清理稍後重試。沒有建立時間或尚未完成的舊紀錄不會自動清理。

NAS 登入和修改操作需要 HTTPS 反向代理。部署管理者在部署根目錄建立兩個私密檔案 `recycle-proxy.env` 和 `recycle-daemon.env`，各由部署帳號持有且權限為 `600`，分別只放一行 `UAV_RECYCLE_HTTPS_PROXY_KEY=<密鑰>` 和 `UAV_DAEMON_TOKEN=<密鑰>`；密鑰須各自為至少 32 個 URL-safe 字元。部署時驗證後注入服務，未設定時 NAS 修改操作停用。

HTTPS 代理須保留原始 Host，並在代理設定中移除使用者送入的 `X-UAV-HTTPS-Proxy-Key`，並由代理覆寫為與 `recycle-proxy.env` 相同的密鑰。限制後端 Web 監聽埠只能由可信代理存取，不能讓外部直接存取；daemon 維持 loopback 並使用 `UAV_DAEMON_TOKEN`。不要把私密檔案或密鑰加入 Git。既有 `recycle-admin.env` 不再作為 NAS 使用者登入憑證。

### 將 Web 後端綁定本機

1. 在部署機的私密 `.deploy.local.json` 同時設定 `https_origin` 為客戶端使用的 HTTPS 來源，例如 `https://app.example.com`，並設定 `https_proxy_port` 為部署機上接收 HTTPS 轉送的本機 HTTP 埠。代理需保留來源的 Host，該 HTTP 埠只監聽 `127.0.0.1`。
2. 從既有 LAN 綁定遷移時，在代理先配置 `127.0.0.1:<port>` 為優先上游，並保留舊位址供切換前與回滾時使用。維持對舊 HTTP 埠的封鎖，直到不再需要回滾至仍發布舊位址的部署。
3. 從可解析且信任該 HTTPS 網址的電腦執行 `--preflight`。工具核對私密檔案、容器目前的 HTTP 綁定、本機轉接與客戶端 HTTPS，使用空登入資料確認請求抵達 NAS 登入驗證。
4. 部署時使用目前的綁定暫停佇列。候選容器改綁 `127.0.0.1`。部署鎖內先驗證本機轉接和儲存，再從客戶端驗證 HTTPS。檢查失敗或未收到客戶端確認時，工具會回復上一個容器，並用舊綁定恢復佇列。

### Tailscale Serve

- 正式機的 Tailscale Docker 節點使用持久的 `TS_STATE_DIR` 和 `TS_AUTH_ONCE=true`。首次加入時設定 `TS_BOOT_TIMEOUT=30m`，讓管理者有時間完成裝置授權。
- 用 `tailscale serve --bg http://127.0.0.1:<https_proxy_port>` 發布本機轉接埠。若管理台要求啟用 Serve，由 Tailnet 管理者核准。確認 `tailscale serve status` 顯示僅在 Tailnet 內可用。
- 從實際使用的裝置登入同一個 Tailnet，接受 Tailscale DNS 設定。先確認系統能解析 Serve 網址，再以瀏覽器開啟影匣。若顯示 `NXDOMAIN`，先查裝置的 Tailscale 連線及 MagicDNS，再查正式機代理。

## 鎖內切換與回復

無法確認目前版本或版本不在本機 Git 歷史時，先查明並取得版本，不得繼續切換。部署鎖內重新核對執行中的映像仍為檢查時的版本，並驗證已載入的候選 image ID。若不同，停止並保留既有服務及佇列。

只有明確需要回滾時才使用 --allow-rollback；它不略過 CI、產物、已知版本或鎖內核對。切換後仍驗證實際容器 image ID、前端雜湊、健康狀態、NAS 寫入與清理；失敗時回復上一版主服務。 本機暫存使用 4 KiB 測試檔，仍驗證寫入、改名、讀回及清理；此檢查只確認可執行檔案操作。佇列只恢復本次部署暫停的任務；中斷後使用 --recover-queue 處理既有恢復紀錄。

檢查線上版本是否包含於最新 origin/master。若尚未合併，保留其分支並建立或延續 PR，讓後續工作以包含線上版本的提交為基礎；部署工具會顯示警告。PR 轉為可審查前，依[流程同步政策](flow-docs-sync.md)完成文件、映射與獨立審查。

## 舊映像清理

驗證 CI 映像封存後、載入主映像前，工具在部署鎖內再次核對目前版本及佇列恢復紀錄，再清理本機 Git 已知且為目前版本祖先的 `uav-downloader:<完整提交>` 舊標籤。候選、目前版本與所有執行中或停止的容器所使用的映像均受保護，其他名稱與標籤不會清理；首次部署不執行清理。清理失敗會顯示訊息，部署仍繼續，空間不足時載入仍可能失敗。上一個回滾容器及其映像會保留至下一次部署；更早的回滾映像最快在後續部署前清理。

清理、主映像載入與切換共用部署鎖；明確要求更新附屬服務時，附屬映像仍先在鎖外載入，可能需要額外空間。
