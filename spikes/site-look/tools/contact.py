"""One labeled contact sheet per candidate, from the screenshots. Run in
Docker with Pillow: python /t/contact.py <screens dir> <contrast.json> <out dir> [keys]"""
import json
import sys
from PIL import Image, ImageDraw, ImageFont

screens, report, out = sys.argv[1], json.load(open(sys.argv[2])), sys.argv[3]
F = lambda n: ImageFont.load_default(size=n)
SCALE, PAD, BG, FG = 0.5, 28, (250, 250, 247), (30, 30, 30)

TILES = [  # (file, label), rows
    [("about-light-1280", "Public page, light, 1280"), ("about-dark-1280", "Public page, dark, 1280"),
     ("about-light-390", "Public page, light, 390")],
    [("editor-light-1280", "Admin editor, light, 1280"), ("editor-dark-1280", "Admin editor, dark, 1280")],
]


def tile(key, name):
    im = Image.open(f"{screens}/{key}-{name}.png").convert("RGB")
    return im.resize((round(im.width * SCALE), round(im.height * SCALE)), Image.LANCZOS)


keys = sys.argv[4].split(",") if len(sys.argv) > 4 else ["a", "b", "c", "d"]
for key in keys:
    cand = report[key]
    rows = [[(tile(key, n), lab) for n, lab in row] for row in TILES]
    width = max(sum(t.width for t, _ in r) + PAD * (len(r) + 1) for r in rows)
    swatch_h = 2 * 58 + 20
    height = 90 + swatch_h + sum(max(t.height for t, _ in r) + 40 + PAD for r in rows) + PAD
    sheet = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(sheet)
    d.text((PAD, 22), f"Candidate {key.upper()}: {cand['name']}", fill=FG, font=F(34))
    fails = sum(not r["pass"] for r in cand["contrast"])
    d.text((PAD, 64), f"WCAG AA: {len(cand['contrast']) - fails}/{len(cand['contrast'])} checks pass (contrast pairs and link-vs-error hue, light and dark)",
           fill=(90, 90, 90), font=F(16))
    y = 96
    for mode in ("light", "dark"):
        x = PAD
        d.text((x, y + 18), mode, fill=FG, font=F(16))
        x += 60
        for role, hexv in cand["colors"][mode].items():
            d.rectangle([x, y, x + 64, y + 30], fill=hexv, outline=(160, 160, 160))
            d.text((x, y + 33), role, fill=FG, font=F(11))
            d.text((x, y + 45), hexv, fill=(90, 90, 90), font=F(11))
            x += 74
        y += 58
    y += 20
    for row in rows:
        x = PAD
        for t, lab in row:
            d.text((x, y), lab, fill=FG, font=F(18))
            sheet.paste(t, (x, y + 28))
            d.rectangle([x - 1, y + 27, x + t.width, y + 28 + t.height], outline=(170, 170, 170))
            x += t.width + PAD
        y += max(t.height for t, _ in row) + 40 + PAD
    sheet.save(f"{out}/contact-{key}.png", optimize=True)
    print(f"{out}/contact-{key}.png", sheet.size)
