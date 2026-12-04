"""Рисует значок программы (зелёный квадрат со знаком ₸) -> icon.ico"""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "icon.ico")
S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((8, 8, S - 8, S - 8), radius=56, fill=(31, 111, 92))
font = None
for name in ("segoeuib.ttf", "arialbd.ttf", "seguisym.ttf"):
    try:
        font = ImageFont.truetype(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", name), 170)
        break
    except OSError:
        continue
d.text((S / 2, S / 2 + 6), "₸", font=font, fill="white", anchor="mm")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon:", out)
