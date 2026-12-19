"""compare-d.png: D's main public page beside each comparison variant.
Run in Docker with Pillow: python /t/compare.py <screens dir> <out dir>"""
import sys
from PIL import Image, ImageDraw, ImageFont

screens, out = sys.argv[1], sys.argv[2]
F = lambda n: ImageFont.load_default(size=n)
SCALE, PAD, CROP = 0.5, 28, 900  # the top 900px of each page: header to code
PAIRS = [
    (("d-about-light-1280", "Main: azurite links, light"), ("d-about-light-1280-stone-links", "Compare: stone blue-green links (C), light")),
    (("d-about-dark-1280", "Main: azurite night, dark"), ("d-about-dark-1280-slate-night", "Compare: slate night (C), dark")),
]


def tile(name):
    im = Image.open(f"{screens}/{name}.png").convert("RGB")
    im = im.crop((0, 0, im.width, min(im.height, CROP)))
    return im.resize((round(im.width * SCALE), round(im.height * SCALE)), Image.LANCZOS)


tiles = [[(tile(n), lab) for n, lab in row] for row in PAIRS]
tw, th = tiles[0][0][0].size
sheet = Image.new("RGB", (PAD * 3 + tw * 2, 80 + (th + 40 + PAD) * 2), (250, 250, 247))
d = ImageDraw.Draw(sheet)
d.text((PAD, 22), "Candidate D: the two open choices", fill=(30, 30, 30), font=F(30))
y = 80
for row in tiles:
    x = PAD
    for t, lab in row:
        d.text((x, y), lab, fill=(30, 30, 30), font=F(17))
        sheet.paste(t, (x, y + 28))
        d.rectangle([x - 1, y + 27, x + t.width, y + 28 + t.height], outline=(170, 170, 170))
        x += tw + PAD
    y += th + 40 + PAD
sheet.save(f"{out}/compare-d.png", optimize=True)
print(f"{out}/compare-d.png", sheet.size)
