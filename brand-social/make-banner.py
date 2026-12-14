"""Genera los banners horizontales de eptus.

Un solo lockup (marca + nombre + titular) reescalado por tamano, para que las
tres redes y el preview de enlaces hablen el mismo idioma. El bloque toma la
jerarquia del hero de la portada: el simbolo con el nombre (que es lo que
cuenta la metafora) y al lado el titular con su acento en el color de marca.

Los SVG se trazan con Chrome headless; este script arma el SVG, lo renderiza y
arma la comparativa.

    python make-banner.py
"""

import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

CANVAS = "#f8f8fc"  # --color-canvas
SURFACE = "#ffffff"  # --color-surface
LINE = "#e3e4ef"  # --color-line
INK_STRONG = "#111120"  # --color-ink-strong
INK_MUTED = "#4c4c63"  # --color-ink-muted
ACTION = "#4f46e5"  # --color-action

FRAME = "M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z"

FONT_STACK = "'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif"
MONO_STACK = "ui-monospace, 'Cascadia Mono', Consolas, monospace"
SEMIBOLD = "C:/Windows/Fonts/seguisb.ttf"  # Segoe UI Semibold
REGULAR = "C:/Windows/Fonts/segoeui.ttf"
MONO = "C:/Windows/Fonts/consola.ttf"

EYEBROW = "Vacante ↔ tu perfil"
WORDMARK = "eptus"
TITLE_A = "Sabes si encajas"
TITLE_B = "antes de postular."
SUBLINE = "Match honesto entre tu CV y la vacante."


def measure(text: str, size: float, font: str = SEMIBOLD, tracking: float = 0.0) -> float:
    """Ancho del texto ya con el tracking aplicado, para centrar el bloque.

    Chrome va a usar Segoe UI en esta maquina (Inter no esta instalada), asi
    que se mide con la misma familia. El tracking entra en la cuenta porque
    Chrome lo aplica sobre cada glifo: sin eso el bloque queda descentrado.
    """
    try:
        base = ImageFont.truetype(font, int(round(size))).getlength(text)
    except OSError:
        base = len(text) * size * 0.5
    return base + tracking * size * len(text)


def mark_svg(size: float, frame: str, piece: str, stroke: float = 3.6) -> str:
    """La marca completa (marco + pieza) escalada a `size` px."""
    scale = size / 32
    return (
        f'<g transform="scale({scale:.4f})">'
        f'<path d="{FRAME}" fill="none" stroke="{frame}" stroke-width="{stroke}"/>'
        f'<circle cx="21.5" cy="10.5" r="5.2" fill="{piece}" stroke="none"/>'
        f"</g>"
    )


def build_svg(w: int, h: int, scale: float) -> tuple[str, dict]:
    """Arma el SVG del banner y devuelve los datos de su zona segura."""
    eye_size = 0.3 * scale
    word_size = 0.95 * scale
    title_size = 0.5 * scale
    sub_size = 0.34 * scale
    plate = 1.35 * word_size
    gap = 0.42 * scale
    radius = 0.3 * scale

    # Ancho del bloque de texto: manda la linea mas larga.
    text_w = max(
        measure(EYEBROW.upper(), eye_size, MONO, 0.14),
        measure(WORDMARK, word_size, SEMIBOLD, -0.03),
        measure(TITLE_A + " " + TITLE_B, title_size, SEMIBOLD, -0.02),
        measure(SUBLINE, sub_size, REGULAR),
    )
    block_w = plate + gap + text_w

    # Zona segura: el recorte de Meta en movil se come los lados.
    safe_inset = 90 if w <= 900 else 0
    block_w = min(block_w, w - 2 * safe_inset)

    # Alturas: del eyebrow al final de la bajada.
    top = 0.0
    eb_y = top + 0.78 * eye_size
    wb_y = eb_y + 0.95 * scale
    tb_y = wb_y + 0.62 * scale
    sb_y = tb_y + 0.52 * scale
    bottom = sb_y + 0.05 * sub_size
    height = bottom - eb_y + 0.78 * eye_size

    # El bloque va centrado en el canvas.
    shift = (h - height) / 2
    eb_y += shift
    wb_y += shift
    tb_y += shift
    sb_y += shift

    left = (w - block_w) / 2
    text_x = left + plate + gap

    # La placa se alinea al nombre, que es donde el hero pone el simbolo.
    plate_y = wb_y - 0.36 * word_size - plate / 2

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}">',
        f'<defs><filter id="clay" x="-30%" y="-30%" width="160%" height="160%">'
        f'<feDropShadow dx="0" dy="{0.1 * scale:.1f}" stdDeviation="{0.18 * scale:.1f}" '
        f'flood-color="#1c1c2b" flood-opacity="0.10"/></filter></defs>',
        f'<rect width="{w}" height="{h}" fill="{CANVAS}"/>',
    ]

    # Placa de la marca: mismo tratamiento que el hero (superficie, borde, sombra).
    parts.append(
        f'<rect x="{left:.1f}" y="{plate_y:.1f}" width="{plate:.1f}" height="{plate:.1f}" '
        f'rx="{radius:.1f}" fill="{SURFACE}" stroke="{LINE}" stroke-width="1" filter="url(#clay)"/>'
    )
    pad = plate * 0.22
    parts.append(
        f'<g transform="translate({left + pad:.1f},{plate_y + pad:.1f})">'
        + mark_svg(plate - 2 * pad, INK_STRONG, ACTION)
        + "</g>"
    )

    # Eyebrow: monoespaciada en versalitas, como el de la portada.
    parts.append(
        f'<text x="{text_x:.1f}" y="{eb_y:.1f}" font-family="{MONO_STACK}" '
        f'font-size="{eye_size:.1f}" letter-spacing="{0.14 * eye_size:.2f}" '
        f'fill="{INK_MUTED}">{EYEBROW.upper()}</text>'
    )

    # Nombre de la marca.
    parts.append(
        f'<text x="{text_x:.1f}" y="{wb_y:.1f}" font-family="{FONT_STACK}" '
        f'font-size="{word_size:.1f}" font-weight="600" letter-spacing="{-0.03 * word_size:.2f}" '
        f'fill="{INK_STRONG}">{WORDMARK}</text>'
    )

    # Titular, con el acento en el color de marca.
    parts.append(
        f'<text x="{text_x:.1f}" y="{tb_y:.1f}" font-family="{FONT_STACK}" '
        f'font-size="{title_size:.1f}" font-weight="600" letter-spacing="{-0.02 * title_size:.2f}" '
        f'fill="{INK_STRONG}">{TITLE_A} '
        f'<tspan fill="{ACTION}">{TITLE_B}</tspan></text>'
    )

    # Bajada.
    parts.append(
        f'<text x="{text_x:.1f}" y="{sb_y:.1f}" font-family="{FONT_STACK}" '
        f'font-size="{sub_size:.1f}" fill="{INK_MUTED}">{SUBLINE}</text>'
    )
    parts.append("</svg>")

    meta = {"block_w": block_w, "safe_inset": safe_inset, "plate": plate}
    return "\n".join(parts), meta


def render(svg: str, png: Path, w: int, h: int, ud: str) -> None:
    src = HERE / f".render-{png.stem}.svg"
    src.write_text(svg, encoding="utf-8")
    cmd = [
        CHROME,
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        f"--user-data-dir={ud}",
        "--default-background-color=00000000",
        f"--window-size={w},{h}",
        f"--screenshot={png}",
        src.resolve().as_uri(),
    ]
    for _ in range(4):
        if png.exists():
            png.unlink()
        subprocess.run(cmd, capture_output=True)
        if png.exists() and png.stat().st_size > 0:
            break
    src.unlink(missing_ok=True)


def preview(items: list[tuple[str, Path, tuple[int, int], dict]]) -> Image.Image:
    """Comparativa de los banners con sus zonas seguras marcadas."""
    pad = 48
    width = 1400
    gutter = 220  # espacio para la etiqueta de tamano, a la derecha
    max_w = width - pad * 2 - gutter

    rows = []
    for name, path, (w, h), meta in items:
        s = min(1.0, max_w / w)
        im = Image.open(path).convert("RGB").resize((int(w * s), int(h * s)), Image.LANCZOS)
        rows.append((name, im, (w, h), meta, s))

    height = 104 + sum(im.height + 62 for _, im, _, _, _ in rows) + pad
    sheet = Image.new("RGB", (width, height), (248, 248, 252))
    d = ImageDraw.Draw(sheet)
    d.text(
        (pad, 26),
        "eptus — banners",
        font=ImageFont.truetype(SEMIBOLD, 26),
        fill=(17, 17, 32),
    )
    d.text(
        (pad, 60),
        "Mismo lockup reescalado. El recuadro es la zona segura de Meta (recorte en movil).",
        font=ImageFont.truetype(REGULAR, 15),
        fill=(76, 76, 99),
    )

    y = 104
    for name, im, (w, h), meta, s in rows:
        d.text((pad, y), name, font=ImageFont.truetype(SEMIBOLD, 17), fill=(17, 17, 32))
        top = y + 26
        sheet.paste(im, (pad, top))
        inset = int(meta["safe_inset"] * s)
        if inset:
            d.rectangle(
                (pad + inset, top, pad + im.width - inset, top + im.height),
                outline=(79, 70, 229),
                width=1,
            )
        d.text(
            (pad + im.width + 16, top + im.height // 2 - 8),
            f"{w} x {h} px",
            font=ImageFont.truetype(REGULAR, 14),
            fill=(76, 76, 99),
        )
        y = top + im.height + 36

    return sheet


def main() -> None:
    ud = tempfile.mkdtemp(prefix="eptus-banner-")
    specs = [
        ("facebook", "Meta (Facebook)", 820, 312, 52),
        ("linkedin", "LinkedIn", 1128, 627, 78),
        ("x", "X / Twitter", 1500, 500, 64),
        ("og", "Preview de enlaces (OG)", 1200, 630, 76),
    ]

    items = []
    for key, label, w, h, scale in specs:
        svg, meta = build_svg(w, h, scale)
        png = HERE / f"eptus-banner-{key}.png"
        render(svg, png, w, h, ud)
        items.append((label, png, (w, h), meta))
        print(f"{png.name}: {w}x{h}")

    sheet = preview(items)
    sheet.save(HERE / "eptus-banner-preview.png")
    print("eptus-banner-preview.png:", sheet.size)


if __name__ == "__main__":
    main()
