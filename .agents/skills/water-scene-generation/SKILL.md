---
name: water-scene-generation
description: 產生 3D-2 即時海景網頁，可點水面產生漣漪，拖曳載著武士的木舟留下尾流。支援內建遠景及使用照片作遠景。需要水景短片時也可輸出 MP4。
---

# 產生水景

預設交付有即時互動的 3D-2 網頁。複製整個技能目錄，從包含 `water-scene-generation/` 的目錄執行下列指令。使用 Python 3.11 以上。

```bash
python3 water-scene-generation/scripts/generate_realtime.py --output ocean-site
python3 -m http.server 8000 --bind 127.0.0.1 --directory ocean-site
```

指定尚未存在的輸出目錄。打開 `http://127.0.0.1:8000/`，點水面確認漣漪，拖曳載著武士的木舟確認尾流。交付整個輸出目錄，放到靜態網站即可開啟。瀏覽器由同一個目錄讀取模組與貼圖。

有照片時，先安裝 Pillow，生成時加上 `--image photo.jpg`。可用 JPEG、PNG 或 WebP。照片含有水面時，加上 `--horizon 0.42` 保留畫面上方 42% 當遠景。省略 `--horizon` 會採用全圖。照片提供固定遠景及倒影色彩，近處水面與木舟由 3D 場景繪製。[操作與重建方式](realtime/README.md)

## 輸出 MP4

使用者指定影片或需要保留照片原構圖的水面動畫時，使用 `water_scene.py`。準備 NumPy、Pillow，以及 PATH 上含 libx264 的 FFmpeg。

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install numpy Pillow
```

下列指令假設技能目錄在目前工作目錄中。影片與同名 JSON 會一起儲存。請指定新的輸出檔名。

### 有照片

先看原圖，確認水面、岸線、船和倒影各在哪裡。下半部有大片藍綠水面時，可先用自動估計預覽。

```bash
python water-scene-generation/scripts/water_scene.py --image photo.png --output photo-water.mp4
```

暖色水面、有岸船遮擋或反光被自動估計漏掉時，直接從使用者提供的照片製作同尺寸的灰階 PNG 遮罩。白色標出水面和水中倒影，黑色保護岸、船、人物和天空，灰色控制交界的影響程度。能開圖的執行代理可標出下例兩組多邊形，換成照片上實際的像素座標。白色沿岸線圍住水域，黑色扣掉水域內被包住的船或其他前景。

```bash
python - <<'PYMASK'
from PIL import Image, ImageDraw, ImageOps

with Image.open("photo.png") as photograph:
    size = ImageOps.exif_transpose(photograph).size
mask = Image.new("L", size)
draw = ImageDraw.Draw(mask)
draw.polygon([(0, 170), (359, 142), (639, 162), (639, 359), (0, 359)], fill=255)
draw.polygon([(288, 181), (364, 167), (385, 186), (299, 195)], fill=0)
mask.save("water-mask.png")
PYMASK
python water-scene-generation/scripts/water_scene.py --image photo.png --mask water-mask.png --horizon 0.42 --output masked-water.mp4
```

`--horizon 0.42` 指畫面高度 42% 的水平線。照片同時給遮罩時，水平線只用來定透視。只有水平線時，整片線下都會動，適合下方沒有遮擋的海景。省略水平線時從水域上緣估計。全景無清楚水面時，找另一張有水的圖，或用下方的無圖模式。

動畫依波高與坡度移動水域貼圖，再依反射角加上局部亮暗變化。需要看清照片原有浪冠的位移時，把白色遮罩沿浪冠畫到水側邊界，將 `--photo-motion` 從預設 1 調高到 1.5 或 2，必要時調整 `--wind-angle` 改變行進方向。畫面沿用原始構圖和尺寸，奇數邊長為了 H.264 相容性會在右側或下側補一像素。遮罩外的像素在編碼前保持原值。影片壓縮仍可能帶來小幅色差。照片提供的是二維紋理，水深、真實波況與被遮住的倒影須仰賴額外資料。

### 無照片

```bash
python water-scene-generation/scripts/water_scene.py --output ocean.mp4 --width 960 --height 540 --seed 42
```

18 組不同方向與尺度的正弦波疊成起伏的表面。每條相機視線從近到遠測試波面網格，取第一個交點，前方浪峰由此遮住後面的浪谷。各分波用深水重力波色散 `k = 2π / λ`、`ω = √(9.81 k)`，相速為 `ω / k`。交點的坡度決定天空反射與陽光亮斑。白沫沿較高浪峰的順風側形成窄帶，再依固定種子的多尺度紋理破碎。遠處濾掉細紋，白沫也隨距離淡去。

### 調整與檢查

- `--seconds` 預設 4 秒，`--fps` 預設 24。固定 `--seed`、參數、素材和工具版本可重現畫面。JSON 記錄實際秒數、格數、各分波參數及素材雜湊。
- `--wave-height` 控制高度，單位為公尺。純海景預設 0.85、照片 0.40。它是依 `4σ` 設定的目標尺度，有限片段量到的浪高會變動。`--wavelength` 預設 7 公尺，最長與最短分波約為設定值的 1.62 倍與 0.037 倍。浪向 `--wind-angle` 從朝相機方向往畫面右側量，預設 25 度。`--camera-height` 預設 3.6 公尺。
- 平靜湖面可先用 `--wave-height 0.08 --wavelength 4 --no-foam`。小而緩的起伏也可用於池塘外觀。近岸碎浪、河溪流向、淺水反射或折射，以及物體入水都需要額外的水深、流速或邊界。這組分波採線性深水近似，適合水深約大於波長一半且波高相對波長較小的情況。相機高度須高於各分波振幅總和，浪尖與網格密度仍限制了可見細節。
- 播放成品，檢查近遠景浪峰各自移動、反光隨浪面變化、照片的岸和船維持原位、倒影有輕微扭曲。無圖海景須能看出近處與遠處的尺度差。自動水域有誤時以明確遮罩重跑。
- 執行 `ffmpeg -v error -i ocean.mp4 -f null -` 檢查可完整解碼，核對 JSON 中的尺寸、格數和種子。要核對可重現性，可用相同的命令改成新輸出檔名，再以 `ffmpeg -v error -i ocean.mp4 -f framemd5 ocean.md5` 提取逐格雜湊比較。分波可跨過畫面邊界，短片首尾通常需要另外處理才可循環。
