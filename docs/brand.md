# eptus — identidad de marca

La marca vive en tres lugares y **cambian juntos, en el mismo commit**:

| Dónde | Qué | Archivo |
|---|---|---|
| Frontend | la marca (SVG inline, hereda el color) | `frontend/src/lib/components/Logo.svelte` |
| Frontend | favicon (tile índigo + marca blanca) | `frontend/static/favicon.svg` |
| Frontend | la marca suelta, para OG / redes | `frontend/static/logo-mark.svg` |
| Backend | copia del servidor, para los correos HTML | `backend/app/core/brand.py` |

> La geometría está **duplicada** a propósito: los correos se arman con
> strings (no hay motor de plantillas) y el backend no puede importar el SVG
> del frontend. Si cambia la marca, cambian los dos lados en el mismo commit.

## La marca

**"La pieza que encaja"**: un marco —cuadrado con la esquina superior
derecha abierta en un cuarto de círculo— y la pieza, un círculo **más chico
que el hueco**, todavía por colocar. Es la metáfora del producto: tu perfil
por encajar en la vacante.

Geometría (viewBox `0 0 32 32`):

- el marco: `M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z`
  — el arco final (`sweep 0`) abre la esquina de forma **cóncava**;
- la pieza: `<circle cx="21.5" cy="10.5" r="5.2" />` — radio **menor** que
  el 7 del hueco, y esa diferencia es la que dice "todavía no encajó".

**Por qué no una letra.** La primera versión de la marca fue una "e"
geométrica monoline. Funcionaba, pero se leía como **tipografía**: una "e"
de fuente, sin idea propia, indistinguible de un millar de logos de SaaS. La
pieza que encaja es un símbolo con concepto: por eso tiene silueta propia y
se reconoce sin el nombre al lado.

**Dos tonos, con significado:**

| Parte | Color | Por qué |
|---|---|---|
| el marco | la tinta del tema (`currentColor`) | es la estructura: el marco donde encaja la pieza |
| la pieza | el color de marca (`--color-action`) | es lo único de la marca propiamente dicho |

En el header, el marco va en `--color-ink-strong` y la pieza en
`--color-action` (índigo en light, índigo claro en dark). El favicon es la
excepción: es una versión **simplificada** (solo la pieza sobre el tile
índigo) porque a 16 px el marco y la pieza se embarrian.

### La marca se mueve

La animación de marca (el marco se dibuja y la pieza entra a encajar, con un
rebote de resorte) es **opt-in**: vive en el hero de la portada, donde la
metáfora tiene que contar algo. En el header (26 px) sería ruido.

En el hero el símbolo **va siempre acompañado del nombre**: el símbolo cuenta
la metáfora ("la pieza que encaja") y el nombre la firma. Los dos entran
animados —el símbolo se dibuja y el nombre letra por letra, con el mismo
resorte del titular— y forman un solo bloque compuesto, no dos cosas
separadas por un vacío.

El compás es **lento: la entrada completa dura 3 s**. El marco se dibuja en el
primer segundo, la pieza entra a encajar y se asienta hacia el segundo 2, el
pulso se apaga en el 2,6 s y la última letra del nombre se asienta en el
segundo 3. El titular entra con el mismo compás (cada palabra tarda 900 ms,
escalonadas cada 160 ms) y termina un poco antes, en el 2,7 s. Un nombre que
aparece de golpe no dice nada: el símbolo tiene que contar su metáfora.

Las reglas de marca se respetan en las dos situaciones:

- la pieza **nunca** queda del tamaño del hueco — se acerca, se asienta y para;
- el trazo **nunca** se estira ni se rota: solo se dibuja;
- las duraciones salen de los tokens de movimiento, así que
  `prefers-reduced-motion` apaga la animación y la marca aparece ya encajada
  (colapsar a `0.01ms`, no a `0`: una transición de 0 s nunca dispara
  `transitionend`).

### El hero tiene dos secciones

El hero se lee en dos secciones, en este orden:

1. **la marca y su mensaje**: el símbolo con su nombre y el titular ("Sabes si
   encajas antes de postular"). Nada más. Es el momento de marca: se presenta
   eptus y lo que promete;
2. **el problema y el resto**: la frase que rota, el subtítulo, las acciones y
   la línea de confianza.

La marca no comparte escenario con el problema: si el titular comparte bloque
con la frase en rotación, la portada deja de decir quién es eptus y pasa a
explicar el producto de una sola vez.

### La voz del hero: el problema, no el testimonio

El hero rota cinco frases que describen **la problemática que eptus
resuelve** ("40 postulaciones y ninguna certeza", "El mismo CV para todas las
vacantes"). Reglas:

- describen el problema real de quien busca empleo, nunca un testimonio
  firmado por alguien que no lo firmó;
- la rotación es decorativa: para lectores de pantalla hay una versión fija,
  y con movimiento reducido la frase se queda quieta;
- la frase tiene que leerse de un vistazo: va en `--text-display-sm` (36 px),
  en peso 600 y con el filete de `--color-action` en `--border-width-heavy`.
  El titular sigue siendo lo más grande de la portada, pero la frase ya no es
  un pie de foto;
- la rotación va a **6 s**: a 3,6 s las frases no se alcanzaban a leer. El alto
  del bloque se reserva por líneas (dos en escritorio, tres en móvil) para que
  el hero no salte al cambiar de frase;
- van en español neutro (tú, sin voseo), como el resto de la portada.

### El dibujo de la portada

Las ilustraciones de "Cómo funciona" y los iconos de "Qué te da" son **dibujo
de línea, no fotografía**: la misma gramática que el logo.

- un solo trazo, remates redondeados, esquinas redondeadas;
- el índigo (`--color-action`) solo para el detalle —la flecha, la aguja, el
  requisito marcado—, nunca para el contorno;
- las maquetas de producto (el CV que se estructura, la vacante pegada, el
  score con sus razones) son **dibujadas, no capturas**: una captura del
  producto real envejece el diseño, y además promete una interfaz que cambia;
- son decorativas: el texto de al lado ya dice qué es, así que van fuera del
  árbol de accesibilidad (`aria-hidden`).

El color nunca es el único portador de sentido: en el paso 2, el requisito
marcado se reconoce por el subrayado de la píldora y por el cursor, no solo
por el color.

### Reglas de uso

- **El color de la pieza lo pone `--color-action`**, no el de la marca. En
  light es el índigo `#4f46e5`; en dark, el índigo claro `#a5b4fc`.
- **Zona de respeto**: el alto de la marca (26 px en el header). Nada
  adentro de esa caja.
- **Nunca** estirar, rotar ni cambiar el grosor del trazo, ni hacer la pieza
  del tamaño del hueco (eso sería la pieza ya encajada: otra marca).
- La marca es decorativa (`aria-hidden`): el nombre va siempre en texto.
- Para iterar sobre la geometría, `qa-reports/logo-ideas.html` y
  `qa-reports/logo-refine.html` dejan ver las variantes lado a lado.

## La paleta

Índigo profundo + neutros fríos con matiz violeta. El hue de marca
(`--color-action`) está **separado del verde de los estados** (éxito,
`score-high`), así que un botón primario nunca se lee como "estado: bueno".

Los tokens viven en `frontend/src/app.css` (canónico) y
`frontend/src/lib/tokens/colors.ts` (registro tipado). El test de paridad
`tokens.test.ts` exige que sean **byte-idénticos**, y `contrast.test.ts`
recalcula todos los pares WCAG desde esos hex en cada `vitest`.

### Dos materiales, un interruptor

eptus tiene dos materiales: el **claro editorial** (la portada) y el **oscuro
instrumentado** (la app). Son dos bloques de tokens, no dos preferencias del
sistema. El interruptor de tema **no agrega un tercer material**: usa el
oscuro que ya existe.

| Estado | Portada | App |
|---|---|---|
| sin preferencia (lo normal) | clara | oscura |
| tema oscuro elegido | oscura | oscura |
| tema claro elegido | clara | clara |

El atributo `data-theme` va en `<html>` y la paleta oscura se aplica al
elemento raíz, para que también el fondo de la página sea oscuro y no quede
un halo claro alrededor. Un script inline en `app.html` lo escribe **antes
del primer pintado**: sin eso la portada en oscuro parpadea en claro mientras
Svelte hidrata.

Los dos materiales comparten la misma regla de marca: la pieza del logo usa
`--color-action`, y ese token ya se invierte solo en oscuro.

### Tokens de marca (light)

| Token | Hex | Rol |
|---|---|---|
| `--color-action` | `#4f46e5` | hue de marca: botones, enlaces, focus |
| `--color-on-action` | `#ffffff` | label sobre el action (6.29:1) |
| `--color-action-muted` | `#e0e7ff` | fondo pálido para chips de marca |
| `--color-accent-hover` | `#4338ca` | hover (7.90:1 con el label) |
| `--color-accent-pressed` | `#3730a3` | pressed (9.93:1) |
| `--color-info` | `#4f46e5` | comparte el hue de marca (5.10:1 sobre su tinte) |

### Tokens de marca (dark)

| Token | Hex |
|---|---|
| `--color-action` | `#a5b4fc` |
| `--color-on-action` | `#1e1b4b` (8.02:1) |
| `--color-action-muted` | `#312e81` |
| `--color-accent-hover` | `#c7d2fe` |
| `--color-accent-pressed` | `#a5b4fc` |

En dark el label del action **se invierte** (oscuro sobre índigo claro): con
blanco daría 1.8:1.

### Los neutros fríos

| Token | Hex | Antes (AsistCV) |
|---|---|---|
| `--color-canvas` | `#f8f8fc` | `#f8fafc` |
| `--color-surface` | `#ffffff` | `#ffffff` |
| `--color-surface-alt` | `#f1f1f9` | `#f1f5f9` |
| `--color-line` | `#e3e4ef` | `#e2e8f0` |
| `--color-line-strong` | `#6b6b83` | `#64748b` |
| `--color-ink` | `#1c1c2b` | `#1f2937` |
| `--color-ink-strong` | `#111120` | `#0f172a` |
| `--color-ink-muted` | `#4c4c63` | `#475569` |

Los neutros llevan un punto de violeta: es lo que hace que el índigo no
parezca pegado sobre una superficie neutra genérica.

### Estados (no son marca, no se tocan)

`--color-success #047857` · `--color-warning #92400e` · `--color-danger #b91c1c` ·
los `--score-*` (fills mode-invariant) · `--color-on-score-fill #ffffff`.

## Ratios medidos (WCAG 2.1)

Los del esquema light, recalculados por `contrast.test.ts`:

| Par | Ratio |
|---|---|
| `--color-ink` sobre `--color-canvas` | 15.85:1 (AAA) |
| `--color-ink` sobre `--color-surface` | 16.80:1 |
| `--color-ink-muted` sobre `--color-surface` | 8.33:1 (AAA) |
| `--color-line-strong` sobre `--color-canvas` | 4.89:1 (≥3:1 de 1.4.11) |
| `--color-on-action` sobre `--color-action` | 6.29:1 (AA) |
| `--color-on-action` sobre `--color-accent-hover` | 7.90:1 (AAA) |
| `--color-on-action` sobre `--color-accent-pressed` | 9.93:1 (AAA) |
| `--color-action` sobre `--color-action-muted` | 5.10:1 (AA) |

El cuerpo de texto (ink sobre canvas) queda en 15.85:1, muy por encima del
AAA de 7:1 que el test exige.

## Lo que NO cambia en este rename

- Las claves de `localStorage` (`asistcv.session`, `asistcv.locale`,
  `asistcv.activeProfileId`): renombrarlas saca la sesión de todos los
  usuarios que ya tienen cuenta.
- El dominio (`asistcv-frontend.pages.dev`) y el nombre del repo.
- Los `id` de planos y los `price_id` de los proveedores de pago: cambiarlos
  rompe la suscripción de los que ya compraron.
- `EMAIL_FROM`: el dominio emisor tiene que estar verificado en Resend. El
  default es `eptus <noreply@eptus.com>`; en producción se sobreescribe con
  el dominio real.
