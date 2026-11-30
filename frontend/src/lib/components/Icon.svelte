<script lang="ts">
	/**
	 * Iconos de línea de eptus.
	 *
	 * Un solo trazo, remates redondeados y el índigo de marca para el detalle:
	 * la misma gramática que el logo (el marco y la pieza). Son decorativos: el
	 * texto de al lado ya dice qué es cada cosa, así que van fuera del árbol de
	 * accesibilidad.
	 */
	export let name: 'match' | 'adapt' | 'audit' | 'offers';
	export let size = 24;
</script>

<svg
	class="icon"
	width={size}
	height={size}
	viewBox="0 0 24 24"
	fill="none"
	stroke="currentColor"
	stroke-width="1.75"
	stroke-linecap="round"
	stroke-linejoin="round"
	aria-hidden="true"
	focusable="false"
>
	{#if name === 'match'}
		<!-- El medidor: el score con su aguja. -->
		<path d="M4 16a8 8 0 0 1 16 0" />
		<path class="icon__accent" d="M12 16 16.5 9.5" />
		<circle class="icon__accent-fill" cx="12" cy="16" r="2" />
	{:else if name === 'adapt'}
		<!-- La hoja y el lápiz: reescribimos los logros. -->
		<path d="M12.5 3.5H7.5A2.5 2.5 0 0 0 5 6v12a2.5 2.5 0 0 0 2.5 2.5h3.5" />
		<path d="M12.5 3.5V6a2.5 2.5 0 0 0 2.5 2.5H17" />
		<path d="M8 11h3.5" />
		<path class="icon__accent" d="M8 15h2.5" />
		<path class="icon__accent" d="M16.9 9.4l2.6 2.6-5.2 5.2-3.3.8.8-3.3z" />
	{:else if name === 'audit'}
		<!-- El ojo tachado: la auditoría no te identifica. -->
		<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" />
		<circle cx="12" cy="12" r="3" />
		<path class="icon__accent" d="M4 20 20 4" />
	{:else}
		<!-- La campana: los avisos. -->
		<path d="M18 9a6 6 0 1 0-12 0c0 5-2 6-2 6h16s-2-1-2-6" />
		<path d="M13.7 19a2 2 0 0 1-3.4 0" />
		<path class="icon__accent" d="M12 3v2" />
	{/if}
</svg>

<style>
	.icon {
		display: block;
	}

	.icon__accent {
		stroke: var(--color-action);
	}

	.icon__accent-fill {
		fill: var(--color-action);
		stroke: none;
	}
</style>
