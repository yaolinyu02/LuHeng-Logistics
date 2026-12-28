"""生成物流调度管理系统的桌面图标（可重复运行，无外部素材）。"""
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent
S = 1024


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return m


base = Image.new("RGB", (S, S), "#246bfd")
grad = Image.new("RGB", (S, S))
top, bottom = (55, 137, 255), (26, 92, 238)
px = grad.load()
for y in range(S):
    t = y / (S - 1)
    col = tuple(round(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
    for x in range(S):
        px[x, y] = col
mask = rounded_mask(S, 225)
base.paste(grad, (0, 0), mask)
base = base.convert("RGBA")

# 轻微的高光圆弧和底部深色投影，保持明亮但不花哨。
overlay = Image.new("RGBA", (S, S), (0, 0, 0, 0))
od = ImageDraw.Draw(overlay)
od.ellipse((530, -460, 1420, 430), fill=(255, 255, 255, 20))
od.ellipse((-420, 610, 700, 1630), fill=(5, 40, 150, 26))
overlay.putalpha(ImageChops.multiply(overlay.getchannel("A"), mask))
base = Image.alpha_composite(base, overlay)

layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(layer)
white = (255, 255, 255, 255)
blue = (27, 96, 244, 255)

# 速度线，强调“调度 / 准时”。
for i, (y, x1, x2) in enumerate([(320, 125, 315), (380, 105, 270), (440, 125, 225)]):
    d.rounded_rectangle((x1, y, x2, y + 27), radius=13, fill=(255, 255, 255, 150 - i * 18))

# 货厢
d.rounded_rectangle((185, 350, 628, 625), radius=38, fill=white)
# 货厢内的三条蓝色装载标记
for x in (250, 330, 410):
    d.rounded_rectangle((x, 422, x + 44, 552), radius=12, fill=(55, 124, 253, 210))

# 驾驶室
d.polygon([(650, 440), (776, 440), (872, 530), (872, 625), (650, 625)], fill=white)
# 车窗
d.polygon([(688, 474), (764, 474), (817, 531), (688, 531)], fill=(28, 98, 244, 255))
d.line([(777, 452), (777, 532)], fill=(28, 98, 244, 110), width=9)

# 车灯与底盘
d.rounded_rectangle((166, 601, 866, 649), radius=24, fill=white)
d.rounded_rectangle((812, 555, 876, 596), radius=14, fill=(170, 225, 255, 255))
d.ellipse((806, 570, 842, 606), fill=(255, 255, 255, 235))

# 阴影与车轮
shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
sd = ImageDraw.Draw(shadow)
sd.ellipse((202, 660, 852, 748), fill=(4, 36, 130, 115))
shadow = shadow.filter(ImageFilter.GaussianBlur(16))
shadow.putalpha(ImageChops.multiply(shadow.getchannel("A"), mask))
base = Image.alpha_composite(base, shadow)

for cx in (315, 748):
    d.ellipse((cx - 82, 567, cx + 82, 731), fill=(18, 52, 130, 255))
    d.ellipse((cx - 62, 587, cx + 62, 711), fill=white)
    d.ellipse((cx - 35, 614, cx + 35, 684), fill=(31, 107, 255, 255))
    d.ellipse((cx - 13, 636, cx + 13, 662), fill=(186, 224, 255, 255))

layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
base = Image.alpha_composite(base, layer)
final = base.resize((512, 512), Image.Resampling.LANCZOS)
final.putalpha(rounded_mask(512, 113))
final.save(ROOT / "icon.png", optimize=True)
final.save(ROOT / "icon.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
print("generated", ROOT / "icon.png", "and", ROOT / "icon.ico")
