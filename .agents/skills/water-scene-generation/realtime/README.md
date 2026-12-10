# 3D-2 即時海面

從技能根目錄執行下列指令，產生可以獨立部署的網頁。生成需要 Python 3.11 以上。

```bash
python3 scripts/generate_realtime.py --output ocean-site
python3 -m http.server 8765 --bind 127.0.0.1 --directory ocean-site
```

點一下水面產生漣漪。拖曳載著武士的木舟會在水面留下尾流。使用鍵盤時，按 Tab 聚焦海面，再按方向鍵移船或按 Enter 產生漣漪。右上角可以展開操作說明、暫停或恢復海面。啟用減少動態、繪圖裝置停用或即時繪圖失敗時會顯示靜態海面。[開啟本機預覽](http://127.0.0.1:8765/)

部署時將 `ocean-site/` 的內容一起放到靜態網站。瀏覽器透過 HTTP 讀取同一個目錄內的 JS 模組、貼圖與靜態圖。只預覽內建版本時也可以把上面伺服器指令的 `--directory` 改為 `realtime`。

## 檢查水線與漣漪

用上面的指令產生網頁，開啟生成結果並保持動畫播放。

1. 讓木舟停在原處，觀察浪峰和浪谷經過船側時，船身露出與被水蓋住的交界是否隨浪改變。
2. 在前景水面點一下，從同一個落點觀察多道波脊是否向外擴散，並隨時間逐漸減弱。
3. 拖曳木舟，確認尾流沿著船尾走過的路徑留下，和從固定落點擴散的漣漪可清楚區分。

## 使用自己的照片

安裝 Pillow 後，以 JPEG、PNG 或 WebP 照片替換遠景。`--horizon` 以畫面頂端為 0，底端為 1。省略時使用整張照片。產生器會套用照片方向資訊，裁切水平線上方，再轉為網頁使用的 WebP。海浪採用照片的色彩作為倒影來源，靜態備用畫面仍使用內建海景。

```bash
python3 -m pip install Pillow
python3 scripts/generate_realtime.py --output photo-site --image photo.jpg --horizon 0.42
```

## 修改角色與場景

- 木舟、武士和船槳的模型在同一個群組。拖曳、鍵盤操作及船的移動由控制模組處理。 [模型](source/samurai-boat.mjs) · [操作](source/boat-controls.mjs)
- 在渲染器用 `scene.add(...)` 新增場景物件。`+Y` 向上，`X/Z` 是水平面，相機朝 `-Z` 看。海面與物件在同一個 Three.js 透視場景中依深度遮擋。 [渲染器](source/wave-parallax.mjs)
- 互動模組處理漣漪及尾流。浮力用與渲染相同的時間，取船首、船尾和兩側的波高來算升降與傾斜。 [水面互動](source/water-interactions.mjs) · [共用波浪與浮力計算](source/wave-physics.mjs)

## 重建渲染模組

修改來源後，在 `realtime/` 執行下列命令。重建使用 Node.js 22、Three.js 0.187.0、esbuild 0.28.2，首次安裝需要存取 npm registry。

```sh
npm ci --prefix source
npm run build --prefix source
node --check wave-parallax.mjs
```

重建會覆寫範本的 `wave-parallax.mjs`。重跑產生器並指定新目錄，即可預覽更新後的模組。

## 來源與授權

- [UAV-Downloader 35dc33d](https://github.com/CloudWorkTools/UAV-Downloader/tree/35dc33d4e8d0e6c83ead06ed2e54884b589fad45) 的 `wave-parallax.mjs`、`wave-physics.mjs`、`wave-sky.webp` 與 `wave-spectrum.webp`。渲染器的兩個貼圖網址改為相對路徑。靜態圖取自同版 `docs/assets/web-appearance-wave-ocean.mp4` 第 1 秒。[Apache 2.0 授權](LICENSE-UAV-Downloader)
- 打包模組包含 [Three.js 0.187.0](https://www.npmjs.com/package/three/v/0.187.0)。[MIT 授權](LICENSE-Three)
