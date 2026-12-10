#!/usr/bin/env python3
import argparse
import hashlib
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps, __version__ as pillow_version


GRAVITY = 9.81


def wave_components(seed, height, wavelength, wind):
    rng = np.random.default_rng(seed)
    wavelengths = wavelength * np.array([
        1.62, 1.24, 1.0, 0.83, 0.70, 0.59, 0.49, 0.38, 0.30,
        0.24, 0.19, 0.15, 0.118, 0.091, 0.071, 0.055, 0.044, 0.037,
    ])
    weights = np.array([
        1.0, 0.78, 0.88, 0.64, 0.61, 0.49, 0.50, 0.36, 0.30,
        0.25, 0.21, 0.16, 0.13, 0.09, 0.065, 0.050, 0.038, 0.029,
    ])
    amplitudes = height * weights / (2 * math.sqrt(2) * np.linalg.norm(weights))
    directions = np.array([-22, 48, 5, -59, 31, 83, -36, 63, -83, 12, -103, 91, -26, 74, -67, 42, -45, 104])
    angles = np.deg2rad(wind + directions + rng.uniform(-13, 13, weights.size))
    return [
        {
            "wavelength_m": float(length),
            "amplitude_m": float(amplitude),
            "direction_xz": [float(np.sin(angle)), float(-np.cos(angle))],
            "phase_rad": float(phase),
            "angular_frequency_rad_s": math.sqrt(GRAVITY * math.tau / length),
        }
        for length, amplitude, angle, phase in zip(wavelengths, amplitudes, angles, rng.uniform(0, math.tau, weights.size))
    ]


class WaveField:
    def __init__(self, width, height, horizon, camera_height, components, *, project_surface=False):
        focal = float(height)
        self.y, self.x = np.ogrid[:height, :width]
        y = ((self.y + 0.5 - horizon * height) / focal).astype(np.float32)
        x = ((self.x + 0.5 - width * 0.5) / focal).astype(np.float32)
        self.ray_y = y
        self.ray_x = x
        self.camera_height = camera_height
        self.focal = focal
        if project_surface:
            highest_crest = sum(wave["amplitude_m"] for wave in components)
            if camera_height <= highest_crest:
                raise ValueError("相機可能落在水下，請提高 --camera-height 或降低 --wave-height。")
            near = 0.9 * (camera_height - highest_crest) / y[-1, 0]
            far = max(320, 450 * camera_height)
            count = min(720, max(280, height + 100))
            self.depth = np.geomspace(near, far, count, dtype=np.float32)[:, None]
            # Limit mesh and pixel aliasing independently at long distances.
            sample_step = np.maximum(np.gradient(self.depth, axis=0), self.depth**2 / (camera_height * focal))
        else:
            self.depth = np.minimum(camera_height / np.maximum(y, 0.001), 320)
            sample_step = self.depth**2 / (camera_height * focal)
        self.components = []
        for wave in components:
            dx, dz = wave["direction_xz"]
            k = math.tau / wave["wavelength_m"]
            ray_direction = dz + x * dx
            phase = k * self.depth * ray_direction + wave["phase_rad"]
            spacing = np.hypot(self.depth / focal * dx, sample_step * ray_direction)
            amplitude = wave["amplitude_m"] / (1 + (1.7 * spacing / wave["wavelength_m"]) ** 4)
            self.components.append((phase, amplitude, k * dx, k * dz, wave["angular_frequency_rad_s"]))

    def at(self, time):
        height = np.zeros_like(self.components[0][0])
        slope_x = np.zeros_like(height)
        slope_z = np.zeros_like(height)
        for phase, amplitude, kx, kz, frequency in self.components:
            position = phase - frequency * time
            height += amplitude * np.sin(position)
            slope = amplitude * np.cos(position)
            slope_x += kx * slope
            slope_z += kz * slope
        return height, slope_x, slope_z

    def visible_surface(self, time):
        height, slope_x, slope_z = self.at(time)
        projected = (self.camera_height - height) / self.depth
        # Only the first crossing from the camera contributes, including where a crest hides a trough.
        nearest = np.ascontiguousarray(-np.minimum.accumulate(projected, axis=0).T)
        rows = -self.ray_y[:, 0]
        indices = np.stack([np.searchsorted(column, rows) for column in nearest], axis=1)
        visible = (indices > 0) & (indices < len(self.depth))
        upper = np.clip(indices, 1, len(self.depth) - 1)
        lower = upper - 1
        start = self.depth[lower, 0]
        end = self.depth[upper, 0]
        base = height[lower, self.x]
        delta = height[upper, self.x] - base
        distance = end - start
        denominator = delta + self.ray_y * distance
        weight = np.divide(
            self.camera_height - base - self.ray_y * start,
            denominator,
            out=np.zeros_like(base),
            where=visible & (np.abs(denominator) > 1e-7),
        )
        weight = np.clip(weight, 0, 1)
        return (
            visible,
            start + distance * weight,
            base + delta * weight,
            slope_x[lower, self.x] + (slope_x[upper, self.x] - slope_x[lower, self.x]) * weight,
            slope_z[lower, self.x] + (slope_z[upper, self.x] - slope_z[lower, self.x]) * weight,
        )

    def reflection(self, slope_x, slope_z):
        view_length = np.sqrt(self.ray_x**2 + self.ray_y**2 + 1)
        vx, vy, vz = -self.ray_x / view_length, self.ray_y / view_length, -1 / view_length
        normal_length = np.sqrt(1 + slope_x**2 + slope_z**2)
        nx, ny, nz = -slope_x / normal_length, 1 / normal_length, -slope_z / normal_length
        cosine = np.clip(nx * vx + ny * vy + nz * vz, 0, 1)
        return 2 * cosine * nx - vx, 2 * cosine * ny - vy, 2 * cosine * nz - vz, cosine


def sky_color(ray_y):
    elevation = np.sqrt(np.clip(ray_y, 0, 1))
    return np.array([172, 199, 209], np.float32) + elevation[..., None] * np.array([-104, -70, -36], np.float32)


def lattice_value(x, z, seed):
    value = x * np.uint32(0x8DA6B343) ^ z * np.uint32(0xD8163841) ^ seed
    value = (value ^ (value >> 16)) * np.uint32(0x7FEB352D)
    value = (value ^ (value >> 15)) * np.uint32(0x846CA68B)
    return ((value ^ (value >> 16)) >> 8).astype(np.float32) / (1 << 24)


def value_noise(x, z, seed):
    ix, iz = np.floor(x), np.floor(z)
    fx, fz = x - ix, z - iz
    fx = fx * fx * (3 - 2 * fx)
    fz = fz * fz * (3 - 2 * fz)
    ix, iz = ix.astype(np.int64).astype(np.uint32), iz.astype(np.int64).astype(np.uint32)
    next_x, next_z = ix + np.uint32(1), iz + np.uint32(1)
    top = lattice_value(ix, iz, seed) * (1 - fx) + lattice_value(next_x, iz, seed) * fx
    bottom = lattice_value(ix, next_z, seed) * (1 - fx) + lattice_value(next_x, next_z, seed) * fx
    return top * (1 - fz) + bottom * fz


def foam_grain(field, depth, seed):
    x = field.ray_x * depth
    footprint = np.hypot(depth / field.focal, depth**2 / (field.camera_height * field.focal))
    grain = np.full_like(depth, 0.58)
    seed = (seed ^ (seed >> 32)) & 0xFFFFFFFF
    # Rotate successive spatial scales so their interpolation grids do not align.
    for index, (scale, strength, cosine, sine) in enumerate([
        (1.15, 0.52, 0.89, 0.46), (3.8, 0.30, 0.57, -0.82), (10.4, 0.15, 0.31, 0.95),
    ]):
        px = scale * (cosine * x - sine * depth)
        pz = scale * (sine * x + cosine * depth)
        noise = value_noise(px, pz, np.uint32((seed + index * 0x9E3779B9) & 0xFFFFFFFF))
        grain += strength * (noise - 0.5) / (1 + (1.6 * scale * footprint) ** 2)
    return grain


def render_ocean(field, time, foam, wave_height, seed=42, wind_angle=25):
    visible, depth, height, slope_x, slope_z = field.visible_surface(time)
    rx, ry, rz, cosine = field.reflection(slope_x, slope_z)
    sun = np.clip(-0.39 * rx + 0.29 * ry + 0.874 * rz, 0, 1)
    sky = sky_color(ry) + np.array([92, 66, 31], np.float32) * sun[..., None] ** 44
    fresnel = 0.02 + 0.98 * (1 - cosine) ** 5
    facing = np.clip(0.12 + cosine * 0.65 + slope_z * 0.45, 0, 1)
    body = np.array([9, 38, 53], np.float32) + facing[..., None] * np.array([11, 55, 57], np.float32)
    water = body + fresnel[..., None] * (sky - body)
    water += np.array([140, 114, 65], np.float32) * (sun**110)[..., None]
    if foam:
        wind = math.radians(wind_angle % 360)
        front_slope = math.sin(wind) * slope_x - math.cos(wind) * slope_z
        crest = np.clip((height / wave_height - 0.16) * 3.9, 0, 1)
        # A narrow band on the forward face breaks into streaks instead of filling the whole wave top.
        crest_edge = np.exp(-((front_slope + 0.052) / 0.052) ** 2)
        grain = foam_grain(field, depth, seed)
        coverage = np.maximum(crest * crest_edge * grain - 0.14, 0) / (1 + (depth / 48) ** 2)
        broken_crest = 0.70 * (1 - np.exp(-4.1 * coverage))
        water += (np.array([221, 232, 226], np.float32) - water) * broken_crest[..., None]
    haze = 1 - np.exp(-depth / 105)
    water += (np.array([172, 199, 209], np.float32) - water) * haze[..., None]
    sky = sky_color(-field.ray_y) + np.array([58, 40, 17], np.float32) * (
        np.exp(-7 * ((field.ray_x + 0.45) ** 2 + (field.ray_y + 0.20) ** 2))
        * np.clip(-3 * field.ray_y, 0, 1)
    )[..., None]
    return np.clip(np.where(visible[..., None], water, sky), 0, 255).astype(np.uint8)


def load_photo(path, mask_path, horizon):
    with Image.open(path) as source:
        photo = np.asarray(ImageOps.exif_transpose(source).convert("RGB"), dtype=np.uint8)
    height, width = photo.shape[:2]
    if mask_path:
        with Image.open(mask_path) as source:
            grayscale = ImageOps.exif_transpose(source).convert("L")
            if grayscale.size != (width, height):
                raise ValueError("遮罩尺寸必須與依 EXIF 轉正後的照片一致。")
            mask = np.asarray(grayscale, dtype=np.float32) / 255
        mask_source = "image"
    elif horizon is not None:
        mask = np.broadcast_to((np.arange(height)[:, None] + 0.5) / height >= horizon, (height, width)).astype(np.float32)
        mask_source = "horizon"
    else:
        # shortcut: color-based water estimate, use an explicit mask for complex shores or non-blue water.
        red, green, blue = photo.astype(np.float32).transpose(2, 0, 1)
        below = (np.arange(height)[:, None] + 0.5) / height > 0.40
        water_color = below & (blue - red >= 10) & (green - red >= 5) & (red < 205)
        image = Image.fromarray(water_color.astype(np.uint8) * 255)
        coherence = np.asarray(image.filter(ImageFilter.BoxBlur(max(1, height // 100))), dtype=np.float32) / 255
        mask = np.where(water_color & (coherence >= 0.8), coherence, 0)
        if np.count_nonzero(mask) < width * height * 0.03:
            raise ValueError("照片沒有足夠明顯的藍綠色水域，請確認有水面並提供遮罩。")
        mask_source = "estimated"
    if not np.any(mask > 0):
        raise ValueError("遮罩沒有可動畫的水域。")
    if horizon is None:
        rows = np.nonzero(mask > 0)[0]
        horizon = max(0, float(np.quantile(rows, 0.03)) / height - 0.035)
    inside = Image.fromarray((mask > 0).astype(np.uint8) * 255)
    edge = np.asarray(inside.filter(ImageFilter.GaussianBlur(1.7)), dtype=np.float32) / 255
    return photo, mask, mask * np.clip((edge - 0.36) / 0.64, 0, 1), horizon, mask_source


def render_photo(field, time, photo, mask, opacity, motion=1):
    height, slope_x, slope_z = field.at(time)
    _, ry, _, cosine = field.reflection(slope_x, slope_z)
    # Source sampling stays within the water so that shores and boats do not bleed into it.
    displacement = motion * field.focal * np.clip(0.95 / field.depth, 0.044, 0.21)
    limit = min(42, 0.045 * photo.shape[0])
    dx = np.clip(displacement * 0.85 * slope_x, -limit, limit)
    dy = np.clip(displacement * (0.60 * slope_z + 0.85 * height), -limit, limit)
    sx = np.clip(field.x + dx, 0, photo.shape[1] - 1)
    sy = np.clip(field.y + dy, 0, photo.shape[0] - 1)
    x0, y0 = sx.astype(np.intp), sy.astype(np.intp)
    x1, y1 = np.minimum(x0 + 1, photo.shape[1] - 1), np.minimum(y0 + 1, photo.shape[0] - 1)
    fx, fy = (sx - x0).astype(np.float32)[..., None], (sy - y0).astype(np.float32)[..., None]
    top = photo[y0, x0] * (1 - fx) + photo[y0, x1] * fx
    bottom = photo[y1, x0] * (1 - fx) + photo[y1, x1] * fx
    texture = top * (1 - fy) + bottom * fy
    valid = np.minimum(np.minimum(mask[y0, x0], mask[y0, x1]), np.minimum(mask[y1, x0], mask[y1, x1]))
    flat_reflection = field.ray_y / np.sqrt(1 + field.ray_y**2 + field.ray_x**2)
    ripple = 44 * motion * np.clip(ry - flat_reflection, -0.55, 0.55) * (0.35 + 0.65 * (1 - cosine) ** 3)
    edited = photo + (texture - photo) * valid[..., None] + ripple[..., None]
    return np.clip(photo + (edited - photo) * opacity[..., None], 0, 255).astype(np.uint8)


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ffmpeg_write(ffmpeg, destination, frames, width, height, fps):
    command = [
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo",
        "-pixel_format", "rgb24", "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0",
        "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-an", "-c:v", "libx264", "-crf", "17",
        "-threads", "1", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(destination),
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as ff:
        try:
            for frame in frames:
                ff.stdin.write(frame.tobytes())
            ff.stdin.close()
            if ff.wait():
                raise ValueError("FFmpeg 無法輸出影片，請確認可以使用 libx264 編碼。")
        except BaseException:
            if ff.poll() is None:
                ff.kill()
            raise


def parse_args():
    parser = argparse.ArgumentParser(description="從照片或物理波場生成一段水景 MP4。")
    parser.add_argument("--output", type=Path, required=True, help="新 MP4 路徑，同名 JSON 會放在旁邊")
    parser.add_argument("--image", type=Path, help="輸入照片，省略時產生開放海面")
    parser.add_argument("--mask", type=Path, help="與轉正後照片同尺寸的灰階遮罩，白色為水，黑色保持原圖")
    parser.add_argument("--horizon", type=float, help="由畫面頂至水平線的高度比例，0 至 0.95")
    parser.add_argument("--width", type=int, help="純海景寬，預設 960")
    parser.add_argument("--height", type=int, help="純海景高，預設 540")
    parser.add_argument("--seconds", type=float, default=4, help="秒數，預設 4")
    parser.add_argument("--fps", type=int, default=24, help="每秒格數，預設 24")
    parser.add_argument("--seed", type=int, default=42, help="亂數種子，預設 42")
    parser.add_argument("--wave-height", type=float, help="目標顯著波高比例換算成公尺，海景預設 0.85，照片 0.40")
    parser.add_argument("--wavelength", type=float, default=7, help="代表波長，公尺，預設 7")
    parser.add_argument("--wind-angle", type=float, default=25, help="從朝相機方向轉往畫面右方的角度，預設 25")
    parser.add_argument("--camera-height", type=float, default=3.6, help="相機離平均水面高度，公尺，預設 3.6")
    parser.add_argument("--photo-motion", type=float, default=1, help="照片水面動態倍率，0.1 至 3，預設 1")
    parser.add_argument("--no-foam", action="store_true", help="純海景關閉白沫")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".mp4":
        parser.error("--output 副檔名須為 .mp4")
    if args.image is None and args.mask is not None:
        parser.error("--mask 需要 --image")
    if args.image is not None and (args.width is not None or args.height is not None):
        parser.error("照片模式沿用原尺寸，請省略 --width 及 --height")
    if args.horizon is not None and not 0 <= args.horizon <= 0.95:
        parser.error("--horizon 須介於 0 和 0.95")
    if args.wave_height is None:
        args.wave_height = 0.40 if args.image else 0.85
    if not 0 < args.seconds <= 120 or not 1 <= args.fps <= 60 or round(args.seconds * args.fps) < 2:
        parser.error("長度須在 0 到 120 秒之間，1 到 60 FPS，至少 2 格")
    if not 0 <= args.seed < 2**64:
        parser.error("--seed 須為 0 至 2^64-1 的整數")
    if not (0 < args.wave_height <= 8 and 0.3 <= args.wavelength <= 100 and 0.2 <= args.camera_height <= 60):
        parser.error("波高須大於 0 且不超過 8 公尺，波長 0.3 至 100 公尺，相機高度 0.2 至 60 公尺")
    if not 0.1 <= args.photo_motion <= 3:
        parser.error("--photo-motion 須介於 0.1 和 3")
    if not math.isfinite(args.wind_angle):
        parser.error("--wind-angle 須為有限數字")
    return parser, args


def main():
    parser, args = parse_args()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        parser.error("請先安裝 FFmpeg 並將 ffmpeg 放進 PATH。")
    sidecar = args.output.with_suffix(".json")
    if args.output.exists() or sidecar.exists() or args.output.is_symlink() or sidecar.is_symlink():
        parser.error("輸出影片或同名 JSON 已存在，請使用新檔名。")
    try:
        version = subprocess.check_output([ffmpeg, "-version"], text=True).splitlines()[0]
        if args.image:
            photo, mask, opacity, horizon, mask_source = load_photo(args.image, args.mask, args.horizon)
            height, width = photo.shape[:2]
        else:
            width = 960 if args.width is None else args.width
            height = 540 if args.height is None else args.height
            horizon = 0.40 if args.horizon is None else args.horizon
            mask_source = None
        if min(width, height) < 16 or width * height > 3840 * 2160:
            raise ValueError("長寬至少各 16 像素，總像素最多 3840 × 2160。")
        waves = wave_components(args.seed, args.wave_height, args.wavelength, args.wind_angle % 360)
        field = WaveField(width, height, horizon, args.camera_height, waves, project_surface=args.image is None)
        frame_count = round(args.seconds * args.fps)
        times = (index / args.fps for index in range(frame_count))
        foam = args.image is None and not args.no_foam
        if args.image:
            frames = (render_photo(field, time, photo, mask, opacity, args.photo_motion) for time in times)
        else:
            frames = (render_ocean(field, time, foam, args.wave_height, args.seed, args.wind_angle) for time in times)
        metadata = {
            "mode": "photo" if args.image else "ocean",
            "seed": args.seed, "fps": args.fps, "frames": frame_count, "seconds": frame_count / args.fps,
            "source_size": [width, height], "video_size": [width + width % 2, height + height % 2],
            "horizon": horizon, "mask_source": mask_source, "foam": foam,
            "photo_motion": args.photo_motion if args.image else None,
            "image_sha256": file_hash(args.image) if args.image else None,
            "mask_sha256": file_hash(args.mask) if args.mask else None,
            "wave_height_m": args.wave_height, "wavelength_m": args.wavelength,
            "wind_angle_degrees": args.wind_angle, "camera_height_m": args.camera_height,
            "gravity_m_s2": GRAVITY, "waves": waves,
            "renderer_sha256": file_hash(Path(__file__)),
            "numpy": np.__version__, "pillow": pillow_version, "ffmpeg": version,
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".water-", dir=args.output.parent) as folder:
            video = Path(folder) / "video.mp4"
            details = Path(folder) / "details.json"
            ffmpeg_write(ffmpeg, video, frames, width, height, args.fps)
            details.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            sidecar.hardlink_to(details)
            try:
                args.output.hardlink_to(video)
            except OSError:
                sidecar.unlink()
                raise
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"無法生成水景影片：{error}\n")
    print(f"{args.output}\n{sidecar}")


if __name__ == "__main__":
    main()
