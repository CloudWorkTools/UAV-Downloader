"""核對風浪圖集的空間貼邊及時間循環。"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "uav-web/frontend/wave-spectrum.webp")
    with Image.open(path) as image:
        assert image.size == (1040, 1040) and image.mode == "RGB", "預期 8 × 8 格、含貼邊的 RGB 圖集"
        tiles = np.asarray(image).reshape(8, 130, 8, 130, 3).transpose(0, 2, 1, 3, 4).reshape(64, 130, 130, 3)

    assert np.array_equal(tiles[:, 0], tiles[:, -2]), "上邊與下方原始像素未貼合"
    assert np.array_equal(tiles[:, -1], tiles[:, 1]), "下邊與上方原始像素未貼合"
    assert np.array_equal(tiles[:, :, 0], tiles[:, :, -2]), "左邊與右方原始像素未貼合"
    assert np.array_equal(tiles[:, :, -1], tiles[:, :, 1]), "右邊與左方原始像素未貼合"

    data = tiles[:, 1:-1, 1:-1].astype(np.float64)
    changes = np.sqrt(np.mean((data - np.roll(data, -1, axis=0)) ** 2, axis=(1, 2)))
    typical = np.median(changes[:-1], axis=0)
    wrap = changes[-1]
    assert np.all(changes > 0), "相鄰畫格有停止變化的色頻"
    ratio = wrap / typical
    assert np.all((0.5 <= ratio) & (ratio <= 1.5)), f"末格回到首格的變化量偏離相鄰格：{ratio}"
    print(f"PASS：1040 × 1040、64 格四邊貼合，循環接縫相對各色頻的相鄰格中位變化量 {ratio}")


if __name__ == "__main__":
    main()
