---
name: ocean-motion-verification
description: 驗證影匣 3D-2 海面的物理波形、反光、白沫、暫停及靜態備援。調整海面、風浪圖集或繪圖後端時使用。
---

# 3D-2 海面驗證

比較候選版本與仍有 3D-2 的上一個已知版本。兩版使用相同的瀏覽器設定、視窗尺寸和測試資料。如果 PR 基準還沒有 3D-2，選擇最接近的既有 3D-2 版本當視覺對照，記下兩種基準各自的提交。驗收門檻依 [CONTRIBUTING.md](../../../CONTRIBUTING.md#ui-視覺驗收門檻)。

## 調整海面

- 波長、方向、振幅和陡度由 `WAVE_COMPONENTS` 決定。調浪速時先核對深水色散 `k = 2π / λ`、`ω = √(gk)`、波峰速度 `ω / k`，長波的波峰比短波快。 [wave-physics.mjs](../../../uav-web/frontend/wave-physics.mjs)
- 浪峰位置與陡度來自水面的水平和垂直位移。細紋來自多尺度風浪取樣，白沫由壓縮觸發並短暫殘留，反光取決於水面法線與視角。要調這些外觀，檢查 `animateOcean` 及 `windWaves`，連同遠方取樣的柔化一起看。 [wave-parallax.mjs](../../../uav-web/frontend/wave-parallax.mjs)
- 變更風向、頻譜、尺寸或週期時，在專案根目錄跑 `uv run --with numpy --with pillow tools/art/build_wind_waves.py`，會重建 `uav-web/frontend/wave-spectrum.webp`。若調整圖集大小、格數或週期，同步核對瀏覽器的取樣參數。 [build_wind_waves.py](../../../tools/art/build_wind_waves.py)

## 執行驗證

在候選版根目錄執行。這兩項 Node 檢查同樣由 Web CI 的 `scripts/check_web.sh` 執行，涵蓋物理取樣與外觀選擇。

```bash
node tests/wave_physics.cjs
node tests/appearance.cjs
```

用下列指令檢查候選版圖集的長寬、64 格的四邊週期貼合，以及末格回到首格的變化量是否與相鄰格同量級。只有對照舊版尚未實作波譜時可以略過該版的圖集檢查。

```bash
uv run --no-project --with numpy --with pillow python .agents/skills/ocean-motion-verification/scripts/check_atlas.py
```

使用兩個已啟動、只綁定 `127.0.0.1` 的隔離 Docker 預覽。工具會從容器取出實際的本機網址。尚未有預覽時，在各自的 checkout 建置，用完整 Git 提交和容器 ID 記錄兩版身分。候選正式展示用 `python3 scripts/preview_web.py`。較早的對照版可由指定提交獨立啟動，無須遠端部署設定。

```bash
sha=$(git rev-parse '<要建置的提交>^{commit}')
git archive "$sha" | docker build -f Dockerfile.web -t "uav-web-preview:${sha:0:12}" -
docker run --rm -d -p 127.0.0.1::8080 -e UAV_FIRECRAWL_ENABLED=0 "uav-web-preview:${sha:0:12}"
```

用 Node.js 及 Chrome 或 Chromium 執行錄影，並備妥 `ffmpeg`、`ffprobe`。將以下四個佔位值換成實際提交與容器 ID。可用 `CHROME_BIN` 指定瀏覽器。每次使用新目錄並保留舊證據。

```bash
evidence=$(mktemp -d /tmp/uav-ocean.XXXXXX)
capture=.agents/skills/ocean-motion-verification/scripts/capture.cjs
node "$capture" '<候選提交>' '<候選容器>' "$evidence/candidate" hardware
node "$capture" '<前版提交>' '<前版容器>' "$evidence/baseline" hardware
```

如有可信的本機 Tailwind CDN JavaScript，執行前設定 `export OCEAN_TAILWIND_JS=/路徑/tailwind.js`，兩版使用同一檔案。工具會核對實際樣式生效。未提供也可跑完海面和控制回歸，完整介面樣式記為 `BLOCKED`，另用樣式完整的本機預覽補擷取。瀏覽器會用空白測試清單代替分類、瀏覽或搜尋資料，並阻擋外部 HTTPS 請求。

查看 `hardware.json` 或 `software.json` 的 `glRenderer`、裝置和每個視窗的 `contexts`。若硬體模式失敗或實際使用軟體渲染，記錄現象，用新目錄加 `software` 重跑。SwiftShader 結果可供功能與視覺診斷，硬體表現保留待驗。手機錄影採 Chrome 的 390 × 844 觸控模擬，實機裝置結果另行標示。各次測試另起停用 WebGPU 與 WebGL 的瀏覽器核對靜態備援。

## 檢查錄影與交付

- 開啟 `desktop-ui.mp4` 與 `mobile-ui.mp4`。桌面用空白鍵、手機用觸控暫停與恢復。核對按鈕可見、標籤切換、海面停住及繼續，並檢查主要前景有無遮擋。確認 `*-reduced.png` 和 `*-no-gpu.png` 都顯示靜態海景。
- 並排重播兩版的 `*-ocean.mp4`，用純海面畫面追近景和遠景各一道浪峰。觀察長浪與短紋的移動速度與方向、浪峰收窄後的消散、白沫何時出現與殘留，以及倒影有無隨浪面起伏而變寬或破碎。若只看到整張圖平移、固定條紋滑動或亮暗交替，海面的自然度判為 `FAIL`。像素有變只代表畫面有動。
- 請未參與實作的 Claude Code Opus 開啟桌面和手機候選與前版的截圖，逐項回報遮擋、裁切、按鈕和上述海面判準。把證據路徑和檢查項目寫進提示，再執行 `claude -p --model opus --effort high --tools Read --no-session-persistence '候選及前版提交、實際證據路徑與檢查項目'`。錄影須讓獨立審查者實際播放；若環境只能開圖片，可先取時間序列協助定位問題，錄影審查仍記為 `BLOCKED`。
- 保留 `candidate.json` 的完整提交、Docker 映像 ID、網址與海面資源雜湊，以及瀏覽器報告、截圖與連續短片。交付時列兩版提交、尺寸、繪圖後端、CI 結果、可開啟的本機網址、重現步驟、證據連結與審查者的 `PASS`、`FAIL` 或 `BLOCKED`。證據不符、缺少對照或沒有完成獨立審查時，依專案門檻保留草稿。
