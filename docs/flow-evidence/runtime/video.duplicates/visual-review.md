# 影片查重介面視覺審查證據

- 結果：PASS。獨立 Claude Opus 審查者逐張檢視 20 張候選及基線截圖，確認字幕提交入口、分頁狀態、長路徑、回收確認、下載確認及空與錯誤狀態。複審報告原始 JSON 的 SHA-256 為 `4d5708a04483f7eeb1d735e619a969441d25a0c88bd40e513058467d579fa5ea`。
- 候選：`b16b070` 的前端內容；當時的 `index.html`、`duplicates.js`、`download-batch.js` 分別為 SHA-256 `0ee9b74d2b111355a8b13347427fe03c6dbfb66b6823ab743f09b4d179cc0630`、`7bcc7afc75e79529e3592f1cf52d1d0ff76cc6ccd7a0762261163a76b1fd2300`、`bb9f38cf21f6c61fcf804d092483acbf95182cc8b3f104a2e30aac92cf951b51`。截圖以正式 Rust 建置的候選前端及隔離 daemon 擷取。
- 畫面：[桌面查重](../../../assets/web-duplicates-desktop.png)為 1440 × 1000；[手機查重](../../../assets/web-duplicates-mobile.png)、[手機回收](../../../assets/web-duplicates-recycle-mobile.png)及[手機下載確認](../../../assets/web-duplicates-download-mobile.png)均為 390 × 844。
- 測試資料：截圖只包含合成影片、範例檔名、範例路徑與 loopback SMB 分享；回收權杖輸入欄位為空。沒有使用真實收藏。
- 擷取驗證：Chrome 以滑鼠事件切換字幕分頁，等待轉場後確認只有字幕分頁為選中狀態；另確認長路徑、副本操作按鈕及既有字幕提交按鈕在畫面內。
- 限制：審查者檢視的是靜態畫面。此記錄不代表已在真實 NAS 或生產環境驗證。
