"""Draws the app icon: a picture squeezed between two arrows."""

from pathlib import Path

from PIL import Image, ImageDraw

S, BLUE = 1024, "#2356B8"
here = Path(__file__).parent
assets = here.parent / "src/imgshrink"
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle([64, 64, 960, 960], 200, fill=BLUE)
d.rounded_rectangle([292, 372, 732, 652], 28, fill="white")
d.ellipse([352, 416, 424, 488], fill="#F2B544")
d.polygon([(324, 620), (446, 500), (530, 584), (606, 470), (700, 620)], fill=BLUE)
for tip, base in ((332, 200), (692, 824)):
    d.line([(392, base), (512, tip - (20 if base < tip else -20)), (632, base)],
           fill="white", width=52, joint="curve")
    for x in (392, 632):
        d.ellipse([x - 26, base - 26, x + 26, base + 26], fill="white")
im.save(here / "icon.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
im.save(here / "icon.icns")
im.resize((256, 256), Image.Resampling.LANCZOS).save(assets / "icon.png")

for kind, tick, arrow in (("light", "#FFFFFF", "#586373"), ("dark", "#0B1B38", "#9CA7B6")):
    for name, points, color in (("tick", [(24, 58), (48, 82), (90, 32)], tick),
                                ("arrow", [(22, 40), (56, 74), (90, 40)], arrow)):
        t = Image.new("RGBA", (112, 112), (0, 0, 0, 0))
        ImageDraw.Draw(t).line(points, fill=color, width=16, joint="curve")
        t.resize((28, 28), Image.Resampling.LANCZOS).save(assets / f"{name}-{kind}.png")
