"""Genera los PNG de la foto de perfil de eptus a partir de los SVG de marca.

Los SVG se trazan con Chrome headless (ver README.md); este script hace el
resto: reescala el avatar a 400x400 y arma la comparativa de variantes a los
tamanos reales en que se ven las fotos de perfil.

    python make-assets.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent

CANVAS = (248, 248, 252)  # --color-canvas
SURFACE = (255, 255, 255)  # --color-surface
INK = (28, 28, 43)  # --color-ink
INK_MUTED = (76, 76, 99)  # --color-ink-muted
DARK_CARD = (28, 28, 43)  # material oscuro de la app
DARK_INK = (248, 248, 252)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    name = "arialbd.ttf" if bold else "arial.ttf"
    try:
        return ImageFont.truetype(str(Path("C:/Windows/Fonts") / name), size)
    except OSError:
        return ImageFont.load_default()


def avatar_400() -> Image.Image:
    """Reescala el tile de 1024 a 400 con LANCZOS.

    No se vuelve a trazar el SVG: al redibujar el circulo a 400 px el borde
    queda mas duro que el del PNG grande, y en redes el avatar se ve a 40 px.
    """
    src = Image.open(HERE / "eptus-avatar-1024.png").convert("RGBA")
    dst = src.resize((400, 400), Image.LANCZOS)
    dst.save(HERE / "eptus-avatar-400.png")
    return dst


def _circular(img: Image.Image, size: int) -> Image.Image:
    """Recorte circular, como el que aplican Instagram, LinkedIn y Meta."""
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    out.paste(img.resize((size, size), Image.LANCZOS), (0, 0), mask)
    return out


def preview(tile: Image.Image, mark: Image.Image) -> Image.Image:
    """Comparativa: las dos variantes, en claro y en oscuro, a tamanos reales."""
    w, h = 1280, 720
    sheet = Image.new("RGB", (w, h), CANVAS)
    d = ImageDraw.Draw(sheet)

    d.text((60, 44), "eptus — foto de perfil", font=_font(28, True), fill=INK)
    d.text(
        (60, 84),
        "Variantes y tamanos reales (200 / 96 / 40 px, con recorte circular).",
        font=_font(16),
        fill=INK_MUTED,
    )

    columns = [
        ("Tile índigo", "Claro — avatar recomendado", tile, SURFACE, INK),
        ("Tile índigo", "Oscuro — avatar recomendado", tile, DARK_CARD, DARK_INK),
        ("Marca completa", "Claro — solo en superficies grandes", mark, SURFACE, INK),
    ]

    x = 60
    for title, mode, art, card_bg, text_fg in columns:
        d.text((x, 140), title, font=_font(19, True), fill=INK)
        d.text((x, 166), mode, font=_font(14), fill=INK_MUTED)

        card = Image.new("RGBA", (340, 420), card_bg + (255,))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle((0, 0, 339, 419), radius=16, fill=card_bg + (255,))

        # Avatar grande con recorte circular (como se ve en la red).
        big = _circular(art, 200)
        card.paste(big, (24, 24), big)
        cd.ellipse((24, 24, 223, 223), outline=(229, 228, 239), width=1)

        # Tamanos reales en perfil, con su etiqueta debajo.
        thumb = art.resize((96, 96), Image.LANCZOS)
        card.paste(thumb, (250, 30), thumb)
        cd.text((250, 134), "96 px", font=_font(13), fill=text_fg)

        thumb = art.resize((40, 40), Image.LANCZOS)
        card.paste(thumb, (250, 182), thumb)
        cd.text((250, 230), "40 px", font=_font(13), fill=text_fg)

        sheet.paste(card, (x, 200), card)
        x += 380

    d.text(
        (60, 660),
        "El tile gana en redes: la pieza queda dentro del circulo inscrito, "
        "asi que el recorte no la toca y funciona sobre fondo claro u oscuro.",
        font=_font(15),
        fill=INK_MUTED,
    )
    return sheet


def main() -> None:
    tile = Image.open(HERE / "eptus-avatar-1024.png").convert("RGBA")
    mark = Image.open(HERE / "eptus-mark-1024.png").convert("RGBA")
    small = avatar_400()
    sheet = preview(tile, mark)
    sheet.save(HERE / "eptus-avatar-preview.png")

    for name in (
        "eptus-avatar-1024.png",
        "eptus-avatar-400.png",
        "eptus-mark-1024.png",
        "eptus-avatar-preview.png",
    ):
        im = Image.open(HERE / name)
        print(f"{name}: {im.size[0]}x{im.size[1]} {im.mode}")


if __name__ == "__main__":
    main()
