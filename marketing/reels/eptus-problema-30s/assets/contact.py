"""Contact sheet de los assets del reel, para revisarlos de un vistazo.

    python contact.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent

ITEMS = [
    ("bot", 620, 900),
    ("core", 200, 200),
    ("sheet", 220, 280),
    ("pulse", 200, 200),
    ("funnel-open", 700, 620),
    ("funnel-closed", 700, 620),
    ("pills", 260, 760),
    ("pill1", 230, 110),
    ("wall", 1100, 1200),
    ("caption", 1080, 360),
]

CELL = 420
PAD = 26
COLS = 5


def _font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(Path("C:/Windows/Fonts/segoeuib.ttf")), size)
    except OSError:
        return ImageFont.load_default()


def main() -> None:
    rows = (len(ITEMS) + COLS - 1) // COLS
    w = COLS * (CELL + PAD) + PAD
    h = rows * (CELL + PAD + 34) + PAD
    sheet = Image.new("RGB", (w, h), (232, 232, 240))
    d = ImageDraw.Draw(sheet)

    for i, (name, aw, ah) in enumerate(ITEMS):
        col, row = i % COLS, i // COLS
        x = PAD + col * (CELL + PAD)
        y = PAD + row * (CELL + PAD + 34)
        d.text((x, y), f"{name}  {aw}x{ah}", font=_font(17), fill=(28, 28, 43))
        im = Image.open(HERE / f"{name}.png").convert("RGBA")
        scale = min(CELL / im.width, CELL / im.height)
        im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
        box = Image.new("RGBA", (CELL, CELL), (255, 255, 255, 255))
        box.paste(im, ((CELL - im.width) // 2, (CELL - im.height) // 2), im)
        sheet.paste(box.convert("RGB"), (x, y + 30))
        d.rectangle([x, y + 30, x + CELL - 1, y + 30 + CELL - 1], outline=(200, 200, 214))

    sheet.save(HERE / "contact.png")
    print(f"contact.png {sheet.size[0]}x{sheet.size[1]}")


if __name__ == "__main__":
    main()
