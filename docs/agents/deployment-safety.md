# 部署版本保護

部署前讀取遠端正在執行的完整映像版本；候選版本必須包含該提交，且必須通過同一提交的 Web CI。PR CI 檢查實際合併候選，不能作為 exact-head 部署產物；上游 candidate_sha 相容性測試也不能用於部署。

## 部署前預檢

派送正式映像 CI 前執行：

```bash
python3 scripts/deploy_remote.py --preflight
```

確認目前映像、暫存來源與掛載、可用空間、佇列狀態及是否有待恢復的部署紀錄。預檢以唯讀方式取得資訊，任務只輸出狀態筆數。標示「planned change」表示部署設定將變更掛載。來源缺失、現有掛載唯讀、服務無法取得狀態時，依實際情況處理後再派送 CI。一般部署也會在下載映像前執行預檢。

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

## 回收管理權杖

要啟用回收與還原時，在遠端部署根目錄建立 `recycle-admin.env`，由執行部署的帳號持有，權限設為 `600`。檔案必須是一般檔案，不可為符號連結，且只能包含一行 `UAV_RECYCLE_ADMIN_TOKEN=<權杖>`。權杖使用 1 至 512 個英文字母、數字、底線或連字號；不要把檔案或權杖加入 Git，並以安全管道提供權杖給管理者。

部署時工具會驗證檔案與內容，再把驗證後的資料交給新容器；內容不會印在部署命令或日誌。檔案不存在時沿用未設定權杖的行為；檔案不合規時停止部署。變更權杖後，重新執行部署以讓新容器載入。

## 鎖內切換與回復

無法確認目前版本或版本不在本機 Git 歷史時，先查明並取得版本，不得繼續切換。部署鎖內重新核對執行中的映像仍為檢查時的版本，並驗證已載入的候選 image ID。若不同，停止並保留既有服務及佇列。

只有明確需要回滾時才使用 --allow-rollback；它不略過 CI、產物、已知版本或鎖內核對。切換後仍驗證實際容器 image ID、前端雜湊、健康狀態、NAS 寫入與清理；失敗時回復上一版主服務。 本機暫存使用 4 KiB 測試檔，仍驗證寫入、改名、讀回及清理；此檢查只確認可執行檔案操作。佇列只恢復本次部署暫停的任務；中斷後使用 --recover-queue 處理既有恢復紀錄。

檢查線上版本是否包含於最新 origin/master。若尚未合併，保留其分支並建立或延續 PR，讓後續工作以包含線上版本的提交為基礎；部署工具會顯示警告。PR 轉為可審查前，依[流程同步政策](flow-docs-sync.md)完成文件、映射與獨立審查。
