# 影匣

<img src="docs/assets/brand-icon.png" alt="女孩從電影收納盒探出頭的影匣圖示" width="96" height="96">

影匣提供繁體中文影片搜尋、下載佇列與字幕處理 Web 介面，支援本機目錄及 NAS 儲存。

下載佇列的「全選」包含已完成任務；按「取消／移除所選」後可依任務類別勾選處理範圍，已完成影片保留。

## 能做什麼

- 瀏覽與搜尋 JableTV、MissAV、SupJav、Hanime1，跨頁選取影片並加入下載佇列。
- Firecrawl 無法取得有效網頁時，影匣可[自動切換到 Chrome](#站台擷取與自動切換)，無須手動重試。
- 批次下載確認按「尚未下載」、「待確認」、「已下載」統計。點開分組即可逐部勾選，「已下載」會顯示已確認的儲存位置。可將符合條件的既有影片搬到本次指定的資料夾。[下載確認說明](docs/web-ui.md)
- 一般下載自動合併時，佇列會顯示片段進度、MP4 封裝百分比及儲存階段。補抓時會顯示[重試輪次、剩餘片段及失敗原因](docs/assets/web-segment-retry.png)。
- 強制合併未完成的影片。佇列顯示分片進度，並將有標記的 MP4 存到原指定目錄。見[操作說明](docs/web-ui.md#強制合併未完成影片)。
- 暫停、續傳、重試及整理下載任務，保留影片與下載歷史；單項「立即下載」可繞過同時下載數上限。 可向仍有任務的資料夾追加影片，重複影片自動略過。
- 將影片儲存到本機或 NAS，支援 SMB 連線及系統掛載目錄。 可用容量條查看[暫存剩餘空間](docs/web-ui.md#暫存區可用空間)，並在下載佇列清理選定的失敗暫存。
- 可設定下載後產生日文辨識與英文或繁體中文字幕，也能為已下載影片建立獨立字幕工作。 透過受管 Speaches 辨識時，影片庫與下載後自動字幕共用時間和異常重複檢查。
- 用 NAS 影片索引跨資料夾找片，篩選缺繁中字幕和字幕結果過期，直接進入預覽或重做階段。[字幕工作說明](docs/web-ui.md#獨立字幕工作)
- 從下載佇列的「需要處理」查看失敗與等待暫存空間的任務。[下載管理說明](docs/web-ui.md#下載管理)
- 在影片庫掃描重複副本，預覽各份影片並管理原生 SMB 回收區。操作方式與限制見[影片查重及回收](docs/web-ui.md#影片查重及回收)。
- 在下載佇列勾選任務後，可從底部操作列移除已完成紀錄，或預覽並永久刪除直接存到 SMB 的影片及專屬附檔。永久刪除需透過受信任的 HTTPS 入口登入 NAS。

Web 與 NAS 操作、字幕設定及限制見[使用說明](docs/web-ui.md)。架構、上游更新及桌面工具文件見[文件索引](docs/README.md)。

### 介面預覽

新版頁籤統一寬度和間距，設定依視窗寬度排列成等寬雙欄或單欄。[頁首與設定的版面規則](docs/web-ui.md#頁首與設定的設計語言)

![新版桌面頁首與等寬的兩欄設定](docs/assets/web-settings-layout-desktop.webp)

頁首可切換經典、新版、3D 與 3D-2 介面。新版顯示山谷溪流，3D 介面顯示風雨海浪，3D-2 呈現富士山前的晨光海面，可看到交叉的湧浪、浪沫與反光。瀏覽器會記住選擇。動態背景可暫停，佇列卡片會在影片存到指定位置後顯示「已送達」。[介面切換與操作](docs/web-ui.md#切換介面)

![新版介面的山谷溪流與書冊](docs/assets/web-appearance-valley-desktop.webp)

[桌面 3D 海浪](docs/assets/web-appearance-storm-desktop.webp) · [手機新版](docs/assets/web-appearance-valley-mobile.webp) · [手機 3D](docs/assets/web-appearance-storm-mobile.webp) · [桌面 3D-2](docs/assets/web-appearance-wave-desktop.webp) · [手機 3D-2](docs/assets/web-appearance-wave-mobile.webp)

![新版 2.5D 下載佇列，顯示本機暫存、NAS 容量和單列任務摘要](docs/assets/web-2p5d-queue-desktop.png)

新版和 3D 介面的書冊右下角星印顯示跨頁已選數量，勾選封面時會看到光牌飛向星印。點開星印即可全選本頁、下載已選或清除勾選，書冊維持原位。手機版下載佇列可用右下角選單新增任務、批次處理與整理佇列。新版佇列容量卡支援手機收合，篩選無結果時自動顯示全部任務，字幕工作可從佇列快捷進入。

網站頁首與瀏覽器分頁共用新版「影匣」圖示：女孩從電影收納盒探出頭，盒蓋結合場記板，盒身保留播放符號。

新版的首頁片單、站台分類和關鍵字結果都呈現在書頁上，牌卡以封面和一行標題為主，點封面可選取，點三點按鈕可看日期及原頁、下載圖示。寬螢幕可在書冊左側切換來源、分類和季節。窄螢幕可按查詢列的「選項」。翻頁等待載入期間，原本頁面會保留為半透明並顯示載入訊息；資料就緒後書頁朝讀者方向掀起並向左側書脊翻轉，伴隨紙張摺痕高光與短紙聲，翻頁過程保留已選影片。搜尋結果提供接續載入與取消查詢。

![新版左側裝訂的單頁書冊，翻頁時原頁內容伴隨摺痕高光與投影向左翻起，露出底下新頁](docs/assets/web-folio-lift-desktop.webp)

<details>
<summary>查看其他介面畫面</summary>

![翻頁等待載入時保留原本書頁呈半透明，並在中央顯示等待提示](docs/assets/web-folio-loading-desktop.webp)

![取消查詢後保留已顯示結果，並確認後端工作已移除](docs/assets/web-search-cancelled.png)

下載佇列提供容量資訊、任務工作流程及批次管理。本機暫存空間充足時，佇列會依設定的名額並行下載。空間不足時會保留片段，空間恢復後自動續傳。也可用「強制清除」一次清掉可安全移除的暫存。[暫存容量與清理方式](docs/web-ui.md#暫存空間不足)

![暫存空間足夠時，下載佇列同時處理五筆測試任務](docs/assets/web-staging-parallel-desktop.png)

![來源分頁異常時保留 14 筆交集結果，顯示警告並繼續比對其他來源](docs/assets/web-search-warning.png)

</details>

## 人類安裝

在要執行影匣的 Docker 主機上準備 Docker Compose v2、Buildx 與 Python 3，然後執行：

```bash
git clone https://github.com/CloudWorkTools/UAV-Downloader.git
cd UAV-Downloader
```

首次啟動時建立 Firecrawl 資料庫密碼。已有 `.env` 時，保留原檔及密碼：

```bash
(umask 077; test -e .env || python3 -c 'import secrets; print("FIRECRAWL_POSTGRES_PASSWORD=" + secrets.token_urlsafe(40))' > .env)
```

建置並啟動服務：

```bash
docker compose up -d --build --wait
```

在瀏覽器開啟 <http://127.0.0.1:8080>，再確認服務狀態：

```bash
curl --fail http://127.0.0.1:8080/api/status
```

Web 介面目前沒有登入驗證，Compose 預設只綁定本機位址。遠端使用前，請先在外層設定 HTTPS 與存取驗證。資料保存、服務管理及遠端部署細節見[安裝與部署說明](docs/install.md)；Web 與 NAS 操作見[使用說明](docs/web-ui.md)。

影匣 Web 可查詢 NAS 容量、同步影片索引並逐層閱覽下載目錄。操作見 [NAS 影片索引與檔案瀏覽](docs/web-ui.md#nas-影片索引與檔案瀏覽)。

### 站台擷取與自動切換

在「系統設定」的「網路連線」勾選「站台連線失敗時使用 Firecrawl」並儲存。影匣會先直連原站或鏡像。連線失敗或遭阻擋時，影匣會請 Firecrawl 擷取網頁。若 Firecrawl 連線失敗、回傳 403，或頁面未通過站台檢查，影匣會在可用時自動啟動隔離的 Google Chrome，再試一次。

**「儲存並測試目前站台」只測試 Firecrawl。** 即使測試失敗，仍可回到 SupJav 開啟首頁，或搜尋已知番號，確認能否載入影片清單。若 Chrome 也停在站方驗證頁，影匣不會自動完成人機驗證。關閉 Firecrawl 後，SupJav 的清單和標籤目錄仍可直接使用 Chrome。

在 SupJav 搜尋「絲襪」時，影匣會用「丝袜」查詢站內索引，並比對繁簡兩種標籤。搜尋欄會保留原文。

採用 [PR #95](https://github.com/CloudWorkTools/UAV-Downloader/pull/95) 的 Web 映像已包含 Chrome 和 Xvfb。Chrome 在伺服器端執行，需使用 Linux、非 root 帳號及直連模式。遠端部署工具會自動套用 Chrome 沙箱設定。一般 Docker Compose 安裝預設未套用這份設定，若 Chrome 無法建立沙箱，請在 `uav-web` 的 `security_opt` 加入 `seccomp=./scripts/chrome-seccomp.json`，再重新建立容器。

### 透過 Tailscale 從電腦或手機開啟

使用 Tailscale Serve 時，提供 HTTPS 入口的主機須保持連線。電腦或手機安裝 Tailscale、連上同一個 Tailnet 並接受 Tailscale DNS 設定後，即可在瀏覽器開啟管理者提供的 `*.ts.net` 網址。瀏覽器可直接信任這個 HTTPS 憑證，無須手動匯入根憑證。

用來存影片的 NAS 只要能與影匣主機建立 SMB 連線，就無須安裝 Tailscale。在主機本機開啟影匣時，也可直接使用上面的本機網址。若要透過 Serve 執行永久刪除等 NAS 操作，請一併設定可信 HTTPS 代理。詳見[HTTPS 代理及 Tailscale Serve 設定](docs/agents/deployment-safety.md#回收保留及-https-入口)。

## 給 AI 的安裝提示

複製以下提示，請 AI 在你的主機上協助安裝：

```text
請先閱讀專案根目錄 README.md、docs/install.md、docs/web-ui.md，以及適用的 AGENTS.md 和部署指引。檢查目前作業系統、Docker Compose v2、Buildx、Python 3、專案目錄，以及 .env、downloads、config、appdata 是否已存在。

若部署指引指定遠端主機且該主機已配置，依指引在遠端部署；否則依 README 的人類安裝步驟在指定 Docker 主機安裝。若目標已有專案或資料，先沿用並保留，不要覆寫、刪除或清空。尚未下載專案時，只在目標目錄不存在時 clone。先回報環境檢查結果，再執行適用的部署步驟。

不要輸出 .env、密碼、金鑰或其他秘密內容。不要執行會刪除資料卷或使用者資料的命令，也不要把服務公開到網路；維持 Compose 預設的本機綁定位址。完成後以 /api/status 檢查服務，回報開啟網址、檢查結果及未完成事項，秘密資訊一律遮蔽。
```

下載核心與桌面工具來自 [Alos21750/UAV-Downloader](https://github.com/Alos21750/UAV-Downloader)，並沿用 [Apache License 2.0](LICENSE)。
