<script lang="ts">
	import { _ } from 'svelte-i18n';
	import { ApiError } from '$api/types';
	import { saveBlob, type DownloadFormat } from '$lib/download';

	/**
	 * Loads the file for a given format. The parent decides WHAT is
	 * downloaded (a CV, an adapted CV); this component only renders the
	 * buttons and handles the browser-side plumbing.
	 */
	export let load: (format: DownloadFormat) => Promise<{ blob: Blob; filename: string }>;
	export let disabled = false;
	export let label: string | null = null;

	let busy: DownloadFormat | null = null;
	let error = '';

	async function download(format: DownloadFormat) {
		busy = format;
		error = '';
		try {
			const { blob, filename } = await load(format);
			saveBlob(blob, filename);
		} catch (err) {
			error = err instanceof ApiError ? err.message : $_('download.error');
		} finally {
			busy = null;
		}
	}
</script>

<div class="download">
	{#if label}
		<span class="download__label">{label}</span>
	{/if}
	<div class="download__actions">
		<button
			type="button"
			class="download__button"
			disabled={disabled || busy !== null}
			on:click={() => download('pdf')}
		>
			{busy === 'pdf' ? $_('download.pending') : $_('download.pdf')}
		</button>
		<button
			type="button"
			class="download__button"
			disabled={disabled || busy !== null}
			on:click={() => download('docx')}
		>
			{busy === 'docx' ? $_('download.pending') : $_('download.docx')}
		</button>
	</div>
	{#if error}
		<p class="download__error" role="alert">{error}</p>
	{/if}
</div>

<style>
	.download {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}

	.download__label {
		font-size: var(--text-xs);
		text-transform: uppercase;
		letter-spacing: var(--tracking-wide);
		color: var(--color-ink-muted);
	}

	.download__actions {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2);
	}

	.download__button {
		padding: var(--space-1) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--color-surface);
		color: var(--color-ink);
		font-family: inherit;
		font-size: var(--text-sm);
		cursor: pointer;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.download__button:hover:not(:disabled) {
		box-shadow: var(--clay-lifted);
	}

	.download__button:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	.download__button:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	.download__error {
		margin: 0;
		color: var(--color-danger);
		font-size: var(--text-sm);
	}
</style>
