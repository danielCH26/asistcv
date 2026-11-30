<script lang="ts">
	/**
	 * Interruptor de tema.
	 *
	 * Es un boton, no un checkbox escondido: la persona ve en que material
	 * esta y a que material va a saltar. El icono es el del tema de DESTINO
	 * (luna = "pasa a oscuro", sol = "pasa a claro") y el nombre accesible
	 * dice la accion, no el estado: un lector de pantalla anuncia "cambiar a
	 * tema oscuro", que es lo que va a pasar.
	 *
	 * La superficie importa: la portada es clara y la app es oscura, asi que
	 * "el material que se esta viendo" depende de donde este el boton. El
	 * store resuelve esa pregunta; el boton solo la usa para dibujar el icono
	 * y el nombre accesible.
	 */
	import { _ } from 'svelte-i18n';
	import { effectiveTheme, themeStore, type ThemeSurface } from '$stores/theme';

	export let surface: ThemeSurface = 'marketing';

	$: current = effectiveTheme($themeStore, surface);
	$: next = current === 'dark' ? 'light' : 'dark';
	$: label = next === 'dark' ? $_('theme.toDark') : $_('theme.toLight');
</script>

<button
	type="button"
	class="theme-toggle"
	on:click={() => themeStore.toggle(surface)}
	aria-label={label}
	title={label}
>
	{#if next === 'dark'}
		<!-- Luna: pasar al material oscuro. -->
		<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
			<path
				d="M13.1 10.2A5.5 5.5 0 0 1 5.9 3a5.6 5.6 0 1 0 7.2 7.2Z"
				fill="none"
				stroke="currentColor"
				stroke-width="1.5"
				stroke-linejoin="round"
			/>
		</svg>
	{:else}
		<!-- Sol: volver al material claro. -->
		<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
			<circle cx="8" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="1.5" />
			<g stroke="currentColor" stroke-width="1.5" stroke-linecap="round">
				<path d="M8 1.2v1.6M8 13.2v1.6M1.2 8h1.6M13.2 8h1.6M3.3 3.3l1.1 1.1M11.6 11.6l1.1 1.1M12.7 3.3l-1.1 1.1M4.4 11.6l-1.1 1.1" />
			</g>
		</svg>
	{/if}
</button>

<style>
	.theme-toggle {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: 2.25rem;
		height: 2.25rem;
		padding: 0;
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-control);
		background: var(--clay-fill);
		color: var(--color-ink);
		cursor: pointer;
		box-shadow: var(--clay-raised);
		transition:
			box-shadow var(--duration-fast) var(--ease-standard),
			color var(--duration-fast) var(--ease-standard);
	}

	.theme-toggle:hover {
		color: var(--color-ink-strong);
		box-shadow: var(--clay-lifted);
	}

	.theme-toggle:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}
</style>
