"""Monta el reel de eptus de 30 s en local (ffmpeg), sin generacion de video.

    python build.py

Pipeline:
  1. render de 10 planos (capas PNG del sprite + fondo de marca)
  2. concat de los planos
  3. rotulo inferior como third (banda opaca, tipografia real de la marca)
  4. voz por frases con retardo fijo sobre la linea de tiempo
  5. mux final H.264 + AAC en 1080x1920

Todo el arte es vectorial propio (assets/assets.html), con la geometria de la
marca oficial: marco en tinta, pieza en el color de accion.

Nota de portabilidad: en este build de ffmpeg el filtro `scale` no expone
variables de tiempo en `eval=frame` (solo `overlay` las tiene). Por eso el
anillo de pulso se arma con varias copias de escala fija y fades escalonados,
en vez de con una escala animada.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).parent
ASSETS = HERE / "assets"
VIDEOS = HERE / "videos"


def _find_ffmpeg() -> Path:
    """ffmpeg del PATH; el bundle de la extension de VS Code es el plan B.

    El path hardcodeado no sirve en otra maquina (ni con otra version de la
    extension), asi que el PATH manda y el bundle solo hace de respaldo.
    """
    on_path = shutil.which("ffmpeg")
    if on_path:
        return Path(on_path)
    bundled = Path(
        r"C:\Users\danie\.vscode\extensions\kilocode.kilo-code-7.8.27-win32-x64\bin\ffmpeg.exe"
    )
    if bundled.exists():
        return bundled
    raise SystemExit("No se encontro ffmpeg: instalalo o agregalo al PATH.")


FFMPEG = _find_ffmpeg()

FPS = 30
W, H = 1080, 1920
BG = "0xf8f8fc"

BOT = ASSETS / "bot.png"
CORE = ASSETS / "core.png"
SHEET = ASSETS / "sheet.png"
PULSE = ASSETS / "pulse.png"
FOPEN = ASSETS / "funnel-open.png"
FCLOSED = ASSETS / "funnel-closed.png"
PILLS = ASSETS / "pills.png"
PILL1 = ASSETS / "pill1.png"
WALL = ASSETS / "wall.png"
CAPTION = ASSETS / "caption.png"
ENDCARD = HERE / "brand" / "endcard.png"

# Anclas dentro de cada asset (pixeles del asset, sin escalar).
ANCH = {
    "bot": (310, 200),      # centro de la cabeza
    "core": (100, 100),    # centro del circulo
    "sheet": (110, 140),   # centro del rect de la hoja
    "pulse": (100, 100),   # centro del anillo
    "fopen": (40, 60),     # boca del embudo, esquina izquierda
    "fclosed": (40, 60),
    "pills": (130, 55),    # centro de la primera pill
    "pill1": (115, 55),
    "wall": (550, 600),    # centro del muro
    "endcard": (540, 960),
}

# La hoja la sostiene la mano derecha del bot: esquina superior izquierda del
# rect, en coordenadas locales del bot.
SHEET_LOCAL = (430, 500)


def smooth(t0: float, t1: float) -> str:
    """Expresion ffmpeg de un ease smoothstep entre t0 y t1."""
    p = f"((t-{t0})/({t1}-{t0}))"
    return f"clip({p},0,1)"


def bot_overlay(scale: float, head_x: float, head_y: float) -> tuple[float, float]:
    """Esquina superior izquierda del bot, dado el centro de su cabeza."""
    return head_x - 310 * scale, head_y - 200 * scale


def sheet_center(scale: float, head_x: float, head_y: float) -> tuple[float, float]:
    """Centro de la hoja cuando la sostiene el bot."""
    bx, by = bot_overlay(scale, head_x, head_y)
    tx = bx + SHEET_LOCAL[0] * scale
    ty = by + SHEET_LOCAL[1] * scale
    return tx + 90 * scale, ty + 120 * scale


def run(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise SystemExit(f"ffmpeg fallo:\n{proc.stderr[-3000:]}")


class Layer:
    """Una capa PNG del sprite, con su transformacion."""

    def __init__(
        self,
        asset: Path,
        key: str,
        scale: float = 1.0,
        px: float | str = 0,
        py: float | str = 0,
        fade_in: tuple[float, float] | None = None,
        fade_out: tuple[float, float] | None = None,
        blur: float | None = None,
        crop: tuple[int, int, int, int] | None = None,
    ) -> None:
        self.asset = asset
        self.key = key
        self.scale = scale
        self.px = px
        self.py = py
        self.fade_in = fade_in
        self.fade_out = fade_out
        self.blur = blur
        self.crop = crop

    def chain(self, idx: int, tag: str) -> str:
        filters: list[str] = []
        if self.scale != 1.0:
            filters.append(f"scale=w=iw*{self.scale}:h=ih*{self.scale}")
        filters.append("format=rgba")
        if self.blur:
            filters.append(f"gblur=sigma={self.blur}")
        if self.crop:
            c = self.crop
            filters.append(f"crop={c[0]}:{c[1]}:{c[2]}:{c[3]}")
        if self.fade_in:
            filters.append(f"fade=t=in:st={self.fade_in[0]}:d={self.fade_in[1]}:alpha=1")
        if self.fade_out:
            filters.append(f"fade=t=out:st={self.fade_out[0]}:d={self.fade_out[1]}:alpha=1")
        return f"[{idx}:v]" + ",".join(filters) + f"[{tag}]"


def pulse_layers(cx: float, cy: float, t0: float, step: float = 0.11, n: int = 5) -> list[Layer]:
    """El anillo que se expande: copias de escala fija con fades escalonados."""
    layers = []
    for i in range(n):
        s = 0.40 + 0.28 * i
        layers.append(
            Layer(
                PULSE, "pulse", scale=s, px=cx, py=cy,
                fade_in=(t0 + step * i, 0.14),
                fade_out=(t0 + step * i + 0.16, 0.36),
            )
        )
    return layers


def render_segment(name: str, dur: float, layers: list[Layer], out: Path) -> None:
    cmd = [str(FFMPEG), "-y", "-loglevel", "error"]
    cmd += ["-f", "lavfi", "-i", f"color=c={BG}:s={W}x{H}:r={FPS}:d={dur}"]
    for lay in layers:
        cmd += ["-loop", "1", "-framerate", str(FPS), "-i", str(lay.asset)]

    chains = [lay.chain(i, f"L{i}") for i, lay in enumerate(layers, start=1)]

    last = "0:v"
    for i, lay in enumerate(layers):
        nxt = f"v{i+1}"
        ax, ay = ANCH[lay.key]
        if isinstance(lay.px, str):
            x = lay.px
        else:
            x = f"{lay.px - ax * lay.scale}"
        if isinstance(lay.py, str):
            y = lay.py
        else:
            y = f"{lay.py - ay * lay.scale}"
        chains.append(f"[{last}][L{i+1}]overlay=x='{x}':y='{y}'[{nxt}]")
        last = nxt

    cmd += [
        "-filter_complex", ";".join(chains),
        "-map", f"[{last}]",
        "-t", f"{dur}",
        "-r", str(FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18",
        "-pix_fmt", "yuv420p", "-an",
        str(out),
    ]
    run(cmd)
    print(f"  {name}  {dur}s -> {out.name}")


def build_scenes() -> list[tuple[str, float, list[Layer]]]:
    """Los 10 planos del reel, con su duracion y sus capas."""
    scenes: list[tuple[str, float, list[Layer]]] = []

    # --- PLANO 1: cold open, el muro de postulaciones (1.5 s) ---
    scene = [
        Layer(WALL, "wall", scale=1.42, px=540, py=960, fade_in=(0.30, 0.50)),
        Layer(
            SHEET, "sheet", scale=0.80, px=540,
            py=f"(-150-{140*0.80}+{700}*{smooth(0, 1.0)})",
            fade_out=(1.10, 0.30),
        ),
    ]
    scenes.append(("s01-muro", 1.5, scene))

    # --- PLANO 2: el bot con la hoja, las postulaciones se van (3.4 s) ---
    sx, sy = sheet_center(1.0, 540, 420)
    scene = [
        Layer(BOT, "bot", scale=1.0, px=540, py=420),
        Layer(CORE, "core", scale=1.0, px=700, py=250),
        Layer(SHEET, "sheet", scale=1.0, px=sx, py=sy),
        Layer(
            SHEET, "sheet", scale=0.55, px=110,
            py=f"(1900-{140*0.55}-({1900+260})*{smooth(0, 3.4)})",
            fade_in=(0.1, 0.3), fade_out=(2.8, 0.5),
        ),
        Layer(
            SHEET, "sheet", scale=0.45, px=955,
            py=f"(2100-{140*0.45}-({2100+40})*{smooth(0.3, 3.4)})",
            fade_in=(0.3, 0.3), fade_out=(2.9, 0.5),
        ),
    ]
    scenes.append(("s02-bot", 3.4, scene))

    # --- PLANO 3: el filtro se traga las hojas (4.4 s) ---
    scene = [
        Layer(BOT, "bot", scale=0.85, px=200, py=700),
        Layer(FOPEN, "fopen", scale=0.85, px=430, py=640),
        Layer(SHEET, "sheet", scale=0.45, px=560,
              py=f"(260-{140*0.45}+{350}*{smooth(0, 1.1)})",
              fade_in=(0.05, 0.2), fade_out=(1.05, 0.25)),
        Layer(SHEET, "sheet", scale=0.45, px=700,
              py=f"(260-{140*0.45}+{350}*{smooth(0.5, 1.6)})",
              fade_in=(0.05, 0.2), fade_out=(1.55, 0.25)),
        Layer(SHEET, "sheet", scale=0.45, px=840,
              py=f"(260-{140*0.45}+{350}*{smooth(1.0, 2.1)})",
              fade_in=(0.05, 0.2), fade_out=(2.05, 0.25)),
    ]
    scenes.append(("s03-embudo", 4.4, scene))

    # --- PLANO 4: los requisitos, que el bot nunca ve (2.9 s) ---
    scene = [
        Layer(PILLS, "pills", scale=0.50, px=700, py=520, blur=9, fade_in=(0.2, 0.5)),
        Layer(BOT, "bot", scale=0.85, px=180, py=700),
        Layer(FOPEN, "fopen", scale=0.85, px=430, py=640),
        Layer(CORE, "core", scale=1.0, px=960, py=590),
    ]
    scenes.append(("s04-requisitos", 2.9, scene))

    # --- PLANO 5: la rejilla se cierra (2.7 s) ---
    scene = [
        Layer(FOPEN, "fopen", scale=0.85, px=430, py=640),
        Layer(FCLOSED, "fclosed", scale=0.85, px=430, py=640, fade_in=(0.40, 0.50)),
        Layer(CORE, "core", scale=1.0, px=960, py=590),
        *pulse_layers(960, 590, t0=0.55),
    ]
    scenes.append(("s05-cierre", 2.7, scene))

    # --- PLANO 6: corte de continuidad, la rejilla se abre (1.0 s) ---
    scene = [
        Layer(PILLS, "pills", scale=0.50, px=700, py=520, blur=9, fade_in=(0.45, 0.35)),
        Layer(FCLOSED, "fclosed", scale=0.85, px=430, py=640, fade_out=(0.10, 0.35)),
        Layer(FOPEN, "fopen", scale=0.85, px=430, py=640, fade_in=(0.30, 0.45)),
        Layer(CORE, "core", scale=1.0,
              px=f"(960+90*{smooth(0.3, 1.0)})", py=f"(590-110*{smooth(0.3, 1.0)})"),
    ]
    scenes.append(("s06-apertura", 1.0, scene))

    # --- PLANO 7: ahora los requisitos si se ven (4.7 s) ---
    sx, sy = sheet_center(0.80, 300, 640)
    scene = [
        Layer(BOT, "bot", scale=0.80, px=300, py=640),
        Layer(CORE, "core", scale=0.80, px=416, py=528),
        Layer(SHEET, "sheet", scale=0.80, px=sx, py=sy),
        Layer(PILLS, "pills", scale=0.80, px=830, py=520, fade_in=(0.25, 0.5)),
    ]
    scenes.append(("s07-claro", 4.7, scene))

    # --- PLANO 8: una pill cruza y hace coincidir (2.9 s) ---
    e = smooth(0.35, 1.8)
    scene = [
        Layer(SHEET, "sheet", scale=0.90, px=430 + 81, py=380 + 126),
        Layer(
            PILL1, "pill1", scale=0.50,
            px=f"(742.5-295*{e})", py=f"(322.5+120*{e})",
            fade_in=(0.05, 0.2),
        ),
        Layer(CORE, "core", scale=0.20, px=505, py=520, fade_in=(1.75, 0.35)),
        Layer(
            PILLS, "pills", scale=0.50, px=800, py=470,
            crop=(130, 325, 0, 55), fade_in=(0.2, 0.4),
        ),
    ]
    scenes.append(("s08-coincide", 2.9, scene))

    # --- PLANO 9: la pieza encaja y entra la tarjeta (4.2 s) ---
    e9 = smooth(1.0, 2.4)
    sx, sy = sheet_center(0.85, 540, 620)
    scene = [
        Layer(BOT, "bot", scale=0.85, px=540, py=620),
        Layer(SHEET, "sheet", scale=0.85, px=sx, py=sy),
        Layer(
            CORE, "core", scale=0.85,
            px=f"(663-85-74*{e9})", py=f"(501-85+70*{e9})",
        ),
        *pulse_layers(589, 571, t0=2.45, step=0.10),
        Layer(ENDCARD, "endcard", scale=1.0, px=540, py=960, fade_in=(3.50, 0.70)),
    ]
    scenes.append(("s09-encaja", 4.2, scene))

    # --- PLANO 10: tarjeta de cierre (2.3 s) ---
    scene = [
        Layer(ENDCARD, "endcard", scale=1.0, px=540, py=960),
    ]
    scenes.append(("s10-cierre", 2.3, scene))

    return scenes


VOZ = [
    # (archivo, retardo en ms, gain) — el gain normaliza el pico de cada frase
    # a -6 dBFS; el master de la mezcla los deja en -3 dBFS.
    ("voz-1", 1650, "1.16"),
    ("voz-2", 5100, "1.08"),
    ("voz-3", 9500, "0.91"),
    ("voz-4", 16000, "0.67"),
    ("voz-5", 20750, "0.64"),
    ("voz-6", 23700, "0.50"),
]


def main() -> None:
    VIDEOS.mkdir(parents=True, exist_ok=True)
    tmp = HERE / ".build"
    tmp.mkdir(exist_ok=True)

    print("1) planos")
    scenes = build_scenes()
    segs = []
    for name, dur, layers in scenes:
        out = tmp / f"{name}.mp4"
        render_segment(name, dur, layers, out)
        segs.append(out)

    print("2) concat")
    listing = tmp / "concat.txt"
    listing.write_text(
        "".join(f"file '{s.resolve().as_posix()}'\n" for s in segs), encoding="utf-8"
    )
    body = tmp / "body.mp4"
    run([str(FFMPEG), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", str(body)])

    print("3) rotulo inferior")
    video = tmp / "video.mp4"
    run([
        str(FFMPEG), "-y", "-loglevel", "error",
        "-i", str(body), "-loop", "1", "-framerate", str(FPS), "-i", str(CAPTION),
        "-filter_complex",
        "[1:v]format=rgba,fade=t=in:st=1.2:d=0.5:alpha=1,"
        "fade=t=out:st=14.4:d=0.5:alpha=1[c];"
        "[0:v][c]overlay=x=0:y=1150:enable='between(t,1.2,14.9)'[v]",
        "-map", "[v]", "-t", "30", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        str(video),
    ])

    print("4) voz")
    audio = tmp / "voz.m4a"
    cmd = [str(FFMPEG), "-y", "-loglevel", "error"]
    for name, _, _ in VOZ:
        cmd += ["-i", str(HERE / "audio" / f"{name}.mp3")]
    # Una pista de silencio de 30 s entra en la mezcla: `amix` con
    # duration=longest deja la pista completa en 30 s. (No se usa `apad`:
    # genera un flujo infinito y en este build no termina.)
    cmd += ["-f", "lavfi", "-t", "30", "-i", "anullsrc=r=44100:cl=stereo"]

    chains = []
    labels = []
    for i, (_, delay, gain) in enumerate(VOZ):
        chains.append(
            f"[{i}:a]atempo=1.05,"
            f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={gain},adelay={delay}|{delay}[a{i}]"
        )
        labels.append(f"[a{i}]")
    chains.append(
        "[6:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[ap]"
    )
    labels.append("[ap]")
    chains.append(
        "".join(labels) + f"amix=inputs={len(VOZ) + 1}:duration=longest,volume=8.5[ao]"
    )
    cmd += ["-filter_complex", ";".join(chains), "-map", "[ao]",
            "-t", "30", "-c:a", "aac", "-b:a", "192k", str(audio)]
    run(cmd)

    print("5) mux final")
    final = VIDEOS / "eptus-reel-30s-filtros-ats.mp4"
    run([str(FFMPEG), "-y", "-loglevel", "error", "-i", str(video), "-i", str(audio),
         "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
         "-shortest", str(final)])
    print(f"listo: {final}")


if __name__ == "__main__":
    main()
