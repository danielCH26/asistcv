<script lang="ts">
	/**
	 * Los tres momentos de la sección "Antes de la entrevista".
	 *
	 * Ilustración editorial, no fotografía: son siluetas sin rostro y sin
	 * nombre. eptus promete "coincidencia honesta, sin adornos" — poner en
	 * la portada una foto de una persona con una cita que esa persona nunca
	 * dijo sería exactamente el adorno que la marca no vende. Acá la figura
	 * representa a quien busca empleo y el objeto al lado es lo que eptus
	 * hace por esa persona.
	 *
	 * Los colores salen de tokens (`--color-ink`, `--color-action`, …), así
	 * que la misma ilustración sirve en el material claro y en el oscuro sin
	 * tener dos versiones.
	 */
	export let variant: 'cv' | 'match' | 'offer' = 'cv';
</script>

<svg
	class="art"
	viewBox="0 0 200 140"
	width="200"
	height="140"
	aria-hidden="true"
	focusable="false"
>
	<rect class="art__panel" x="0.5" y="0.5" width="199" height="139" rx="12" />

	<!-- La persona: silueta, sin rasgos. Deliberadamente genérica — no
	     representa a nadie en particular, representa a quien llega. -->
	<g class="art__person">
		<circle cx="50" cy="48" r="17" />
		<path d="M12 122a38 62 0 0 1 76 0z" />
	</g>

	{#if variant === 'cv'}
		<!-- 1. La vacante, descompuesta: una hoja con sus requisitos. -->
		<rect class="art__sheet" x="106" y="22" width="70" height="92" rx="7" />
		<path class="art__line" d="M120 44h42M120 60h42M120 76h28" />
		<path class="art__line art__line--accent" d="M120 94h28" />
	{:else if variant === 'match'}
		<!-- 2. La pieza encaja: la propia marca de eptus, en su sitio. -->
		<rect class="art__sheet" x="102" y="22" width="78" height="68" rx="9" />
		<g transform="translate(118 32) scale(1.5)">
			<path
				class="art__frame"
				d="M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z"
			/>
			<circle class="art__piece" cx="21.5" cy="10.5" r="5.2" />
		</g>
		<path class="art__line art__line--accent" d="M102 108h78" />
	{:else}
		<!-- 3. Listo para la entrevista: el papel que sí es tuyo. -->
		<rect class="art__sheet" x="102" y="22" width="78" height="68" rx="9" />
		<path class="art__check" d="M122 56l12 12 24-26" />
		<path class="art__line" d="M102 108h44" />
		<path class="art__line art__line--accent" d="M152 108h28" />
	{/if}
</svg>

<style>
	.art {
		display: block;
		width: 100%;
		height: auto;
	}

	.art__panel {
		fill: var(--color-surface-alt);
		stroke: var(--color-line);
		stroke-width: 1;
	}

	.art__person {
		fill: var(--color-ink);
		fill-opacity: 0.13;
	}

	.art__sheet {
		fill: var(--color-surface);
		stroke: var(--color-line-strong);
		stroke-width: 1.5;
	}

	.art__line {
		fill: none;
		stroke: var(--color-line-strong);
		stroke-width: 3.5;
		stroke-linecap: round;
	}

	.art__line--accent {
		stroke: var(--color-action);
	}

	/* El marco y la pieza de la marca: el marco es estructura (tinta) y la
	   pieza es el color de marca, igual que en `Logo.svelte`. */
	.art__frame {
		fill: none;
		stroke: var(--color-ink-strong);
		stroke-width: 3.4;
		stroke-linejoin: round;
	}

	.art__piece {
		fill: var(--color-action);
	}

	.art__check {
		fill: none;
		stroke: var(--color-action);
		stroke-width: 5;
		stroke-linecap: round;
		stroke-linejoin: round;
	}
</style>
