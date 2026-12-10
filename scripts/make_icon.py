"""生成桌面快捷方式图标 assets/app.ico（多尺寸）与 assets/app.png。"""
from __future__ import annotations

import pathlib

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)

SIZE = 512
image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)

# 圆角深绿底 + 浅色描边（与界面侧栏配色一致）
radius = int(SIZE * 0.22)
draw.rounded_rectangle(
    (int(SIZE * 0.04), int(SIZE * 0.04), int(SIZE * 0.96), int(SIZE * 0.96)),
    radius=radius,
    fill=(31, 77, 58, 255),
    outline=(126, 201, 166, 255),
    width=max(2, SIZE // 64),
)

# 中央白色“素”字（Windows 自带微软雅黑）
font = None
for candidate in (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
):
    try:
        font = ImageFont.truetype(candidate, int(SIZE * 0.52))
        break
    except OSError:
        continue
text = "素"
if font is not None:
    box = draw.textbbox((0, 0), text, font=font)
    x = (SIZE - (box[2] - box[0])) / 2 - box[0]
    y = (SIZE - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), text, font=font, fill=(245, 250, 247, 255))

png_path = ASSETS / "app.png"
image.save(png_path)
ico_path = ASSETS / "app.ico"
image.save(
    ico_path,
    format="ICO",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
print("icon:", ico_path, ico_path.stat().st_size, "bytes")
print("png:", png_path, png_path.stat().st_size, "bytes")
