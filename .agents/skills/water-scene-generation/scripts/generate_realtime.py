#!/usr/bin/env python3
import argparse
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory


TEMPLATE = Path(__file__).resolve().parents[1] / "realtime"
ASSETS = (
    "index.html",
    "ocean-poster.webp",
    "wave-parallax.mjs",
    "wave-spectrum.webp",
    "LICENSE-UAV-Downloader",
    "LICENSE-Three",
)


def write_sky(source: Path, target: Path, horizon: float | None) -> None:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ValueError("使用照片需要 Pillow，請先執行 python3 -m pip install Pillow") from exc

    with Image.open(source, formats=("JPEG", "PNG", "WEBP")) as original:
        sky = ImageOps.exif_transpose(original)
        if horizon is not None:
            height = max(1, round(sky.height * horizon))
            sky = sky.crop((0, 0, sky.width, height))
        sky.thumbnail((2048, 2048))
        sky.convert("RGB").save(target, "WEBP", quality=88)


def main() -> None:
    parser = argparse.ArgumentParser(description="產生可以獨立部署的 3D-2 即時海景網頁。")
    parser.add_argument("--output", type=Path, required=True, help="新的網頁輸出目錄")
    parser.add_argument("--image", type=Path, help="作為遠景的 JPEG、PNG 或 WebP 照片")
    parser.add_argument("--horizon", type=float, help="從頂端量到水平線的比例，只保留水平線以上")
    args = parser.parse_args()
    if args.horizon is not None and (args.image is None or not 0 < args.horizon <= 1):
        parser.error("--horizon 需搭配 --image，且比例須大於 0、至多為 1")

    output = args.output
    if output.exists() or output.is_symlink():
        parser.error(f"輸出目錄已存在：{output}")

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as temp:
            site = Path(temp) / "site"
            site.mkdir()
            for name in ASSETS:
                copyfile(TEMPLATE / name, site / name)
            sky = site / "wave-sky.webp"
            if args.image is None:
                copyfile(TEMPLATE / sky.name, sky)
            else:
                write_sky(args.image, sky, args.horizon)
            site.rename(output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(output / "index.html")


if __name__ == "__main__":
    main()
