# 精簡查詢與書冊翻頁驗收

候選為 `dcf885ddaa554d9eb268a24d152d22f241c704d7`。比較基準為 `b4ae57eba4b9066e89d7d63887b0ae52e1466d81`。候選由正式 Dockerfile 建置，透過隔離驗證啟動。前後版本使用同一組 24 筆合成片名、封面與分類。

| 視窗 | 前版首屏完整可見 | 候選首屏完整可見 | 候選畫面 |
| --- | ---: | ---: | --- |
| 1440 × 900 | 8 張 | 12 張 | [前版](before-desktop.jpg) · [候選](../../../assets/web-reading-home.png) |
| 1024 × 800 | 2 張 | 8 張 | [候選](candidate-1024.jpg) |
| 320 × 844 | 0 張 | 3 張 | [候選](../../../assets/web-reading-mobile.png) |

計數以卡片完全落在瀏覽視窗以及捲動區可見部分為準。桌面及手機對 24、1、0 筆維持相同書框和書內頁碼位置。

- 按查詢旁的「選項」。來源、分類、季節、說明和全選出現在面板，Escape 關閉。切換來源與分類會讀取新的片單。勾選出現下載工具，清除後收起。[桌面選項](options-desktop.jpg) · [手機選項](options-mobile.jpg)
- 按書角翻頁。紙緣先抬起，再向另一側彎過書縫，光帶和投影隨紙緣改變。紙頁和勾選框各自留在正確圖層，書角在動畫上方。以鍵盤翻頁後，焦點回到有外框的閱讀區。開啟系統減少動態時直接換頁。[掀頁](turn-desktop-next-rise.jpg) · [彎曲與投影](turn-desktop-next-curve.jpg) · [上一頁](turn-desktop-previous-curve.jpg) · [手機翻頁](turn-mobile-next-curve.jpg) · [手機書角](mobile-footer.jpg) · [鍵盤焦點](keyboard.jpg)
- 查詢等待時顯示取消，來源異常時在書頁內顯示訊息。經典介面及沒有原生彈出面板支援的瀏覽器可使用原有控制。[等待](search-pending.jpg) · [錯誤](search-error.jpg)

Claude Opus 實際開啟 15 張前後版本的畫面，確認雙向彎曲、移動的光影、桌面與手機書角、等待中的查詢欄及手機縮圖時長均可讀，判定 PASS。獨立 Codex 代理重跑瀏覽操作與尺寸斷言，五項流程審查通過。
