"""Verifica el reel final: streams, duracion, nivel de voz y una hoja de contacto.

    python verify.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).parent


def _find_tool(name: str) -> Path:
    """ffmpeg/ffprobe del PATH; el bundle de la extension de VS Code es el plan B."""
    on_path = shutil.which(name)
    if on_path:
        return Path(on_path)
    bundled = (
        Path(
            r"C:\Users\danie\.vscode\extensions\kilocode.kilo-code-7.8.27-win32-x64\bin"
        )
        / f"{name}.exe"
    )
    if bundled.exists():
        return bundled
    raise SystemExit(f"No se encontro {name}: instalalo o agregalo al PATH.")


FFMPEG = _find_tool("ffmpeg")
FFPROBE = _find_tool("ffprobe")
FINAL = HERE / "videos" / "eptus-reel-30s-filtros-ats.mp4"

# Instantes representativos: cold open, bot, embudo, requisitos, cierre,
# apertura, claro, coincidencia, encaje, tarjeta.
STAMPS = [0.6, 2.6, 6.0, 10.4, 13.4, 15.4, 18.5, 22.0, 24.6, 26.4, 28.5, 29.6]


def run(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return proc.stdout + proc.stderr


def probe() -> None:
    if not FFPROBE.exists():
        print("(ffprobe no esta junto al ffmpeg; se usa el propio ffmpeg)")
        out = run([str(FFMPEG), "-hide_banner", "-i", str(FINAL)])
        for line in out.splitlines():
            if "Duration" in line or "Stream #" in line:
                print(" ", line.strip())
        return
    out = run([
        str(FFPROBE), "-v", "error", "-show_format", "-show_streams",
        "-of", "json", str(FINAL),
    ])
    data = json.loads(out)
    fmt = data["format"]
    print(f"  duracion   : {float(fmt['duration']):.2f} s")
    print(f"  tamano     : {int(fmt['size']) / 1_048_576:.2f} MB")
    for s in data["streams"]:
        if s["codec_type"] == "video":
            print(f"  video      : {s['codec_name']} {s['width']}x{s['height']} "
                  f"{s.get('avg_frame_rate')} fps  pix={s.get('pix_fmt')}")
        else:
            print(f"  audio      : {s['codec_name']} {s.get('sample_rate')} Hz "
                  f"{s.get('channels')}ch {s.get('bit_rate')} bps")


def levels() -> None:
    out = run([
        str(FFMPEG), "-hide_banner", "-i", str(FINAL),
        "-af", "volumedetect", "-f", "null", "-",
    ])
    for key in ("mean_volume", "max_volume"):
        for line in out.splitlines():
            if key in line:
                print(" ", line.strip())


def contact() -> Path:
    tmp = HERE / ".build"
    tmp.mkdir(exist_ok=True)
    frames = []
    for i, ts in enumerate(STAMPS):
        p = tmp / f"frame{i:02d}.png"
        run([str(FFMPEG), "-y", "-loglevel", "error", "-ss", str(ts),
             "-i", str(FINAL), "-frames:v", "1", "-vf", "scale=360:640", str(p)])
        frames.append(p)

    cols = 6
    rows = (len(frames) + cols - 1) // cols
    sheet = tmp / "frames.png"
    inputs = []
    for p in frames:
        inputs += ["-i", str(p)]
    chains = []
    for i in range(len(frames)):
        chains.append(f"[{i}:v]drawtext=text='{STAMPS[i]}s':x=8:y=8:"
                      f"fontfile='{(HERE / 'brand' / 'segoeuib.ttf').as_posix()}':fontsize=22:"
                      f"fontcolor=0x4f46e5:box=1:boxcolor=0xffffff@0.75:boxborderw=4[t{i}]")
    for r in range(rows):
        row = [f"[t{r*cols+c}]" for c in range(cols) if r * cols + c < len(frames)]
        chains.append("".join(row) + f"hstack=inputs={len(row)}[r{r}]")
    chains.append("".join(f"[r{r}]" for r in range(rows)) + f"vstack=inputs={rows}[v]")
    run([str(FFMPEG), "-y", "-loglevel", "error", *inputs,
         "-filter_complex", ";".join(chains), "-map", "[v]", str(sheet)])
    return sheet


def main() -> None:
    print("streams")
    probe()
    print("nivel de voz")
    levels()
    sheet = contact()
    print(f"hoja de contactos: {sheet}")


if __name__ == "__main__":
    main()
