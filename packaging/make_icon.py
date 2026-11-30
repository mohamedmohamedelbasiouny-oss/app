"""أيقونة البرنامج (icon.ico + icon.png) من لوجو MMB الدهبي على خلفية سودا."""
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
S = 1024
mark = Image.open(HERE / "logo_mark.png").convert("RGBA")

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=210, fill=(8, 8, 9, 255))
m = mark.copy()
m.thumbnail((int(S * 0.78), int(S * 0.78)), Image.LANCZOS)
img.alpha_composite(m, ((S - m.width) // 2, (S - m.height) // 2))
img.resize((512, 512), Image.LANCZOS).save(HERE / "icon.png", optimize=True)
img.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                   (128, 128), (256, 256)])
print("icon ok")
