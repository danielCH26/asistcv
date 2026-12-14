# eptus — foto de perfil y banners para redes

Archivos listos para subir a Meta (Facebook), Instagram y LinkedIn.

## Foto de perfil

| Archivo | Qué es | Dónde se usa |
|---|---|---|
| `eptus-avatar-1024.png` | Tile índigo + pieza blanca, 1024×1024 | Foto de perfil principal (Instagram, LinkedIn, Meta) |
| `eptus-avatar-400.png` | Lo mismo, 400×400 | Alternativa liviana; LinkedIn pide mínimo 400×400 |
| `eptus-mark-1024.png` | Marca completa (marco + pieza) sobre fondo transparente | Contexto claro (presentaciones, print, web) |
| `eptus-avatar-preview.png` | Comparativa de ambas variantes a tamaños reales | Para elegir antes de subir |

## Banners horizontales

| Archivo | Tamaño | Dónde se usa |
|---|---|---|
| `eptus-banner-facebook.png` | 820×312 | Portada de la página de Meta |
| `eptus-banner-linkedin.png` | 1128×627 | Portada de la página de LinkedIn |
| `eptus-banner-x.png` | 1500×500 | Cabecera de X / Twitter |
| `eptus-banner-og.png` | 1200×630 | Preview de enlaces (Open Graph) |
| `eptus-banner-preview.png` | — | Comparativa con la zona segura de Meta marcada |

El lockup es el mismo en los cuatro: marca + nombre como bloque compuesto
(como en el hero de la portada), el titular con el acento en el color de
marca y la bajada debajo. El eyebrow `VACANTE ↔ TU PERFIL` es el kicker de la
portada, en monoespaciada y versalitas.

### Zona segura de Meta

En móvil la portada de Meta recorta los lados: el móvil muestra los 640 px
centrales de los 820. Por eso el contenido del banner de Meta vive dentro de
esa banda (los 90 px de cada lado quedan libres). El recuadro de la comparativa
la marca.

En LinkedIn, el logo de la página se superpone en la esquina inferior
izquierda: por eso el bloque va centrado y no pegado a la izquierda. En X, el
avatar se superpone abajo a la izquierda; el bloque centrado tampoco choca.

## Por qué el tile y no la marca completa

`docs/brand.md` reserva la versión simplificada (solo la pieza sobre el tile
índigo) para los tamaños chicos, porque a 16 px el marco y la pieza se
embarrían. Una foto de perfil se ve a 40–180 px, o sea el mismo caso: el
avatar es el favicon grande. Además el tile es un color sólido, así que se ve
igual sobre interfaz clara u oscura y no depende del recorte circular de cada
red.

## Geometría y color

Sale de la marca del repo, no de un dibujo nuevo:

- Marco (hueco): `M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z`
- Pieza: círculo `cx=21.5 cy=10.5 r=5.2` (avatar: `r=5.6`, la del favicon)
- Tile: `#4f46e5` (`--color-action`), pieza `#ffffff`, esquinas `rx=7`
- Banner: fondo `--color-canvas`, placa `--color-surface` con borde
  `--color-line`, nombre en `--color-ink-strong`, acento en `--color-action`

Reglas que se respetan: la pieza nunca queda del tamaño del hueco y el trazo
nunca se estira ni se rota. Cambiar la marca implica cambiar también
`frontend/static/logo-mark.svg`, `frontend/static/favicon.svg` y
`frontend/src/lib/components/Logo.svelte` en el mismo commit.

## Regenerar los PNG

```bash
python make-assets.py     # foto de perfil
python make-banner.py     # banners
```

Los SVG se trazan con Chrome headless (el motor real del sitio, así que la
tipografía sale igual que en la web) y los PNG se reescalan con Pillow. El
banner en material oscuro sale cambiando `CANVAS`, `INK_STRONG` y `INK_MUTED`
por los tokens del modo oscuro (`#1c1c2b`, `#f8f8fc`, `#a5b4fc`).

