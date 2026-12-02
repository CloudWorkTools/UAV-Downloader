# 書冊右欄與版面驗收

候選為 `90afc74638b9d5ad2de8eaca728e9eb2d08fe812`，基準為 `a86d11162bd6e18a7707cbbac869f36db4936062`。使用候選 Rust Web 服務及同一組 24 筆合成片名與封面。

| 視窗 | 封面尺寸比較 | 操作 |
| --- | --- | --- |
| 1440 × 900 | 157 × 88 → 200 × 112 px | 右側直接操作來源、分類與季節。勾選後可翻頁並保留選擇。[桌面](../../../assets/web-folio-options-desktop.png) · [已勾選](side-selected.jpg) |
| 1024 × 800 | 180 × 101 → 192 × 108 px | 查詢列保留選項開關。[窄桌面](view-1024.jpg) |
| 390 × 844 | 87 × 66 → 119 × 78 px | 展開選項切換季節。回到寬版後保留同一選項值。[手機](../../../assets/web-folio-options-mobile.png) · [選項展開](mobile-options.jpg) · [已勾選](mobile-selected.jpg) |
| 320 × 700 | 63 × 66 → 85 × 78 px | 書角控制完整可見，頁面無橫向溢出。[窄手機](view-320.jpg) |

牌卡標題由 15 px 調為 13 px。四個測試視窗的書框下緣到工作狀態列均為 24 px，外露的頁疊與陰影落在這段空間內。1440 與 320 px 的 24、1、0 筆結果均使用相同書框尺寸與書內頁碼位置。結果超出時在紙頁內捲動。經典介面可正常切回。

`node tests/browse_options.cjs`、`node tests/web_browse.cjs`、`node tests/web_ui.cjs`、`node tests/appearance.cjs` 通過。

Claude Opus 分兩次實際開啟共九張截圖，確認選項、封面、標題和書角均可讀，判定 PASS。獨立 Codex 代理重跑操作和定高驗證，五項流程通過。
