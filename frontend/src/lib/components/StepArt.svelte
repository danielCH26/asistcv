<script lang="ts">
	/**
	 * Las tres ilustraciones de "Cómo funciona".
	 *
	 * Cada una cuenta su paso en la gramática de la marca: un solo trazo, las
	 * esquinas redondeadas y el índigo para el detalle. Son maquetas del
	 * producto, no capturas: el paso 1 (el CV que eptus estructura), el paso 2
	 * (la vacante pegada) y el paso 3 (el score con sus razones).
	 *
	 * El lienzo es 160x100 (16:10) y el trazo pesa 3 unidades. Son
	 * decorativas: el título y el texto de cada paso ya explican el paso, así
	 * que van fuera del árbol de accesibilidad.
	 */
	export let step: 'one' | 'two' | 'three';
</script>

<svg
	class="step-art"
	viewBox="0 0 160 100"
	fill="none"
	stroke-linecap="round"
	stroke-linejoin="round"
	aria-hidden="true"
	focusable="false"
>
	{#if step === 'one'}
		<!-- 01 · Carga tu CV: el documento entra y eptus lo estructura. -->
		<rect class="surface-fill ink" x="22" y="20" width="48" height="60" rx="6" stroke-width="3" />
		<path class="muted" d="M34 36h24M34 48h24M34 60h14" stroke-width="3" />
		<path class="accent" d="M74 50h20M88 44l6 6-6 6" stroke-width="3" />
		<rect class="surface-fill ink" x="100" y="20" width="42" height="60" rx="6" stroke-width="3" />
		<circle class="accent-fill" cx="112" cy="38" r="6" />
		<path class="muted" d="M124 38h10M108 54h26M108 66h16" stroke-width="3" />
	{:else if step === 'two'}
		<!-- 02 · Pega la vacante: la descripción pegada, con el requisito marcado. -->
		<rect class="surface-fill ink" x="16" y="12" width="128" height="76" rx="10" stroke-width="3" />
		<path class="muted-line" d="M16 32h128" stroke-width="3" />
		<circle class="muted-fill" cx="30" cy="22" r="3.5" />
		<circle class="muted-fill" cx="42" cy="22" r="3.5" />
		<circle class="muted-fill" cx="54" cy="22" r="3.5" />
		<path class="muted" d="M30 46h58M30 78h40" stroke-width="3" />
		<rect class="tint-fill" x="26" y="52" width="78" height="16" rx="8" />
		<path class="accent" d="M32 60h66" stroke-width="3" />
		<path class="accent" d="M104 53v14" stroke-width="3" />
	{:else}
		<!-- 03 · Mira la coincidencia: el score y las razones detrás de cada uno. -->
		<path class="ink" d="M20 76a32 32 0 0 1 64 0" stroke-width="3" />
		<path class="accent" d="M52 76 72 52" stroke-width="3" />
		<circle class="accent-fill" cx="52" cy="76" r="5" />
		<rect class="surface-fill ink" x="96" y="24" width="48" height="58" rx="7" stroke-width="3" />
		<rect class="accent-fill" x="106" y="36" width="28" height="7" rx="3.5" />
		<rect class="ink-fill" x="106" y="52" width="22" height="7" rx="3.5" />
		<path class="muted" d="M108 69h14" stroke-width="3" stroke-dasharray="1 6" />
	{/if}
</svg>

<style>
	.step-art {
		display: block;
		width: 100%;
		height: auto;
	}

	.ink {
		stroke: var(--color-ink-strong);
	}

	.muted {
		stroke: var(--color-ink-muted);
	}

	.muted-line {
		stroke: var(--color-line-strong);
	}

	.accent {
		stroke: var(--color-action);
	}

	.accent-fill {
		fill: var(--color-action);
		stroke: none;
	}

	.ink-fill {
		fill: var(--color-ink-strong);
		stroke: none;
	}

	.muted-fill {
		fill: var(--color-ink-muted);
		stroke: none;
	}

	.tint-fill {
		fill: var(--color-action-muted);
		stroke: none;
	}

	.surface-fill {
		fill: var(--color-surface);
	}
</style>
