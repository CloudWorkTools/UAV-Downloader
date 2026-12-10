# 即時海面預覽

把整個 `realtime/` 複製到任一目錄。用 Python 3 開啟本機預覽。

```sh
cd realtime
python3 -m http.server 8765 --bind 127.0.0.1
```

開啟 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。右上角可暫停和恢復，滑鼠移動會微調視角。減少動態、繪圖裝置停用或即時繪圖失敗時會顯示靜態海面。瀏覽器會從本機伺服器讀取模組與貼圖。

## 重建渲染模組

修改來源後，在 `realtime/` 執行下列命令。重建使用 Node.js 22、Three.js 0.187.0、esbuild 0.28.2，首次安裝需要存取 npm registry。

```sh
npm ci --prefix source
npm run build --prefix source
node --check wave-parallax.mjs
```

重建會覆寫 `wave-parallax.mjs`。回復時可取回散布包內的原模組。

## 來源與授權

- [UAV-Downloader 35dc33d](https://github.com/CloudWorkTools/UAV-Downloader/tree/35dc33d4e8d0e6c83ead06ed2e54884b589fad45) 的 `wave-parallax.mjs`、`wave-physics.mjs`、`wave-sky.webp` 與 `wave-spectrum.webp`。渲染器的兩個貼圖網址改為相對路徑。靜態圖取自同版 `docs/assets/web-appearance-wave-ocean.mp4` 第 1 秒。[Apache 2.0 授權](LICENSE-UAV-Downloader)
- 打包模組包含 [Three.js 0.187.0](https://www.npmjs.com/package/three/v/0.187.0)。[MIT 授權](LICENSE-Three)
