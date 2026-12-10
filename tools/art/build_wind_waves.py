"""重建 3D-2 風浪斜率貼圖：uv run --with numpy --with pillow tools/art/build_wind_waves.py"""

from pathlib import Path

import numpy as np
from PIL import Image

SIZE = 128
PATCH_METERS = 11.2
PERIOD = 6
FRAMES = 64


def build():
    rng = np.random.default_rng(94)
    freq = np.fft.fftfreq(SIZE, d=PATCH_METERS / SIZE) * 2 * np.pi
    kx, kz = np.meshgrid(freq, freq)
    k = np.hypot(kx, kz)
    k[0, 0] = 1
    # 風向分布與長短波截止共同決定離散 Phillips 波譜，零頻不抬升海平面。
    along = (0.86 * kx + 0.51 * kz) / k
    spectrum = np.exp(-(2.6 / k)**2 - (k / 21)**2) * (0.12 + np.maximum(along, 0)**3) / k**4
    phase = (rng.normal(size=k.shape) + 1j * rng.normal(size=k.shape)) * np.sqrt(spectrum)
    phase[0, 0] = 0
    omega = np.rint(np.sqrt(9.81 * k) * PERIOD / (2 * np.pi)) * (2 * np.pi / PERIOD)
    frames = []
    for i in range(FRAMES):
        h = phase * np.exp(-1j * omega * i * PERIOD / FRAMES)
        frames.append(np.stack([np.fft.ifft2(kernel * h).real
                                for kernel in (1j * kx, 1j * kz, k**2)], axis=-1))

    values = np.stack(frames)
    values /= np.sqrt(np.mean(values**2, axis=(0, 1, 2)))
    pixels = np.rint((values.clip(-3, 3) / 6 + 0.5) * 255).astype(np.uint8)
    # 每格附上週期邊界，雙線性取樣跨過格邊時會接到同一格的另一端。
    tiles = np.pad(pixels, ((0, 0), (1, 1), (1, 1), (0, 0)), mode='wrap')
    atlas = np.concatenate([np.concatenate(row, axis=1) for row in np.array_split(tiles, 8)])
    dest = Path(__file__).resolve().parents[2] / 'uav-web/frontend/wave-spectrum.webp'
    Image.fromarray(atlas).save(dest, lossless=True, method=6)


if __name__ == '__main__':
    build()
