<script lang="ts">
	import { onMount } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { apiClient } from '$api/client';
	import { ApiError, type AdaptationSummary, type CVSummary } from '$api/types';
	import { adaptationStore } from '$stores/adaptation';
	import { requireSession, session } from '$stores/session';
	import AdaptationResult from '$components/AdaptationResult.svelte';
	import DownloadButtons from '$components/DownloadButtons.svelte';
	import CvChat from '$components/CvChat.svelte';

	let ready = false;
	let cvs: CVSummary[] = [];
	let listError = '';

	/** Mínimo de caracteres para que una JD cuente como vacante. */
	const MIN_JD_CHARS = 50;

	let selectedCvId: number | null = null;
	let adaptJdText = '';
	let previousAdaptations: AdaptationSummary[] = [];
	let loadingPrevious = false;
	let previousError = '';

	let chatOpen = false;
	let chatDone = false;
	let chatFailed = false;
	let chatApplied: number | null = null;

	$: activeCv = cvs.find((cv) => cv.id === selectedCvId) ?? null;
	$: chatLocale = chatLocaleOf($session?.user.locale);
	$: jdReady = adaptJdText.trim().length >= MIN_JD_CHARS;

	function chatLocaleOf(value: string | undefined): 'es' | 'en' {
		return value === 'en' ? 'en' : 'es';
	}

	function handleChatDone(event: CustomEvent<{ applied: number }>): void {
		chatDone = true;
		chatFailed = false;
		chatApplied = event.detail.applied;
	}

	function handleChatError(): void {
		chatFailed = true;
	}

	/**
	 * Salida del paso obligatorio: solo cuando el asistente falla (no
	 * responde o no puede guardar), el usuario puede seguir con su CV
	 * tal como está. Nunca es la vía normal.
	 */
	function bypassChat(): void {
		chatDone = true;
		chatFailed = false;
	}

	// El asistente es un paso obligatorio del flujo, pero arranca DESPUÉS
	// de la JD: las preguntas salen de los requisitos de la vacante que
	// el CV no muestra. Sin JD no hay entrevista (el backend tampoco
	// pregunta nada sin vacante). Cambiar de CV reinicia la conversación
	// (el bloque `{#key}` remonta el componente y el chat arranca de cero
	// con el CV nuevo).
	let chatCvId: number | null = null;
	$: if (selectedCvId !== null && jdReady && selectedCvId !== chatCvId) {
		chatCvId = selectedCvId;
		chatOpen = true;
		chatDone = false;
		chatFailed = false;
		chatApplied = null;
	}

	onMount(async () => {
		if (!(await requireSession())) return;
		await loadCvs();
		ready = true;
	});

	async function loadCvs() {
		listError = '';
		try {
			cvs = await apiClient.listCvs();
			if (selectedCvId === null && cvs.length > 0) selectedCvId = cvs[0].id;
		} catch (err) {
			listError = err instanceof ApiError ? err.message : $_('cv.listError');
		}
	}

	async function runAdapt() {
		if (selectedCvId === null) return;
		if (!jdReady) return;
		await adaptationStore.createAdaptation(selectedCvId, adaptJdText.trim());
		await loadPreviousAdaptations();
	}

	function adaptErrorMessage(code: string | null, fallback: string): string {
		switch (code) {
			case 'LLM_ERROR':
				return $_('adapt.errors.LLM_ERROR');
			case 'INVALID_HONESTY':
				return $_('adapt.errors.INVALID_HONESTY');
			case 'INVALID_OUTPUT':
				return $_('adapt.errors.INVALID_OUTPUT');
			case 'PLAN_LIMIT_REACHED':
				return $_('adapt.errors.PLAN_LIMIT_REACHED');
			case 'NO_CV_FOUND':
				return $_('adapt.errors.NO_CV_FOUND');
			case 'FEATURE_DISABLED':
				return $_('adapt.errors.FEATURE_DISABLED');
			case 'POLL_TIMEOUT':
				return $_('adapt.errors.POLL_TIMEOUT');
			default:
				return fallback;
		}
	}

	async function loadPreviousAdaptations() {
		if (selectedCvId === null) {
			previousAdaptations = [];
			return;
		}
		loadingPrevious = true;
		previousError = '';
		try {
			previousAdaptations = await adaptationStore.listAdaptationsForCv(selectedCvId);
		} catch (err) {
			previousError = err instanceof ApiError ? err.message : $_('adapt.previous.errorLoad');
		} finally {
			loadingPrevious = false;
		}
	}

	let prevLoadCvId: number | null = null;
	$: if (selectedCvId !== null && selectedCvId !== prevLoadCvId) {
		prevLoadCvId = selectedCvId;
		void loadPreviousAdaptations();
	}

	function formatAdaptDate(value: string): string {
		try {
			const d = new Date(value);
			if (Number.isNaN(d.getTime())) return value;
			return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(d);
		} catch {
			return value;
		}
	}
</script>

<svelte:head>
	<title>eptus · {$_('adapt.pageTitle')}</title>
</svelte:head>

{#if ready}
	<section class="adapt">
		<header class="page-header">
			<div>
				<h1 class="page-header__title">{$_('adapt.heading')}</h1>
				<p class="page-header__intro">{$_('adapt.subtitle')}</p>
			</div>
		</header>

		{#if listError}<p class="adapt__error" role="alert">{listError}</p>{/if}

		{#if cvs.length === 0}
			<p class="adapt__empty">{$_('adapt.form.cvPlaceholder')}</p>
		{:else}
			<label class="adapt__field">
				<span>{$_('adapt.form.cvLabel')}</span>
				<select bind:value={selectedCvId} disabled={$adaptationStore.status === 'pending'}>
					{#each cvs as cv (cv.id)}
						<option value={cv.id}>{cv.original_filename}</option>
					{/each}
				</select>
			</label>
		{/if}

		<label class="adapt__field">
			<span>{$_('adapt.form.jdLabel')}</span>
			<textarea
				class="adapt__jd"
				rows="6"
				bind:value={adaptJdText}
				placeholder={$_('adapt.form.jdPlaceholder')}
				disabled={$adaptationStore.status === 'pending'}
			/>
		</label>

		{#if selectedCvId !== null && !jdReady}
			<p class="adapt__chat-hint">{$_('adapt.chat.jdFirst')}</p>
		{/if}

		{#if selectedCvId !== null && jdReady}
			<div class="adapt__chat-step">
				<p class="adapt__chat-step-title">{$_('adapt.chat.step')}</p>
				<p class="adapt__chat-required">{$_('adapt.chat.required')}</p>
			</div>
		{/if}

		{#if selectedCvId !== null && jdReady && chatOpen}
			{#key selectedCvId}
				<CvChat
					cvId={selectedCvId}
					jdText={adaptJdText}
					locale={chatLocale}
					on:done={handleChatDone}
					on:error={handleChatError}
				/>
			{/key}
		{/if}

		{#if chatDone && chatApplied !== null && chatApplied > 0}
			<p class="adapt__chat-updated" role="status">{$_('adapt.chat.updated')}</p>
		{/if}

		{#if chatFailed}
			<div class="adapt__chat-bypass" role="alert">
				<p>{$_('adapt.chat.bypassHint')}</p>
				<button type="button" class="adapt__chat-bypass-btn" on:click={bypassChat}>
					{$_('adapt.chat.bypass')}
				</button>
			</div>
		{/if}

		<button
			type="button"
			class="adapt__cta"
			disabled={$adaptationStore.status === 'pending' || selectedCvId === null || !jdReady || !chatDone}
			on:click={runAdapt}
		>
			{$adaptationStore.status === 'pending' ? $_('adapt.status.pending') : $_('adapt.cta.submit')}
		</button>

		{#if $adaptationStore.status === 'failed' && $adaptationStore.errorCode === 'PLAN_LIMIT_REACHED'}
			<div class="adapt__upsell" role="alert">
				<p>{$_('adapt.errors.PLAN_LIMIT_REACHED')}</p>
				<p class="adapt__upsell-text">{$_('adapt.upsell.text')}</p>
				<a href="/billing">{$_('adapt.upsell.cta')}</a>
			</div>
		{:else if $adaptationStore.status === 'failed'}
			<p class="adapt__error" role="alert">
				{adaptErrorMessage($adaptationStore.errorCode, $adaptationStore.errorMessage ?? $_('adapt.errors.GENERIC'))}
				<button type="button" on:click={() => adaptationStore.reset()}>{$_('adapt.cta.retry')}</button>
			</p>
			{#if $adaptationStore.errorCode === 'INVALID_HONESTY' && $adaptationStore.errorMessage}
				<details class="adapt__error-detail">
					<summary>{$_('adapt.errors.detailLabel')}</summary>
					<p>{$adaptationStore.errorMessage}</p>
				</details>
			{/if}
		{/if}

		{#if $adaptationStore.status === 'pending'}
			<div class="adapt__loading" role="status">
				<div class="adapt__spinner" aria-hidden="true"></div>
				<p>{$_('adapt.status.pending')}</p>
			</div>
		{/if}

		{#if $adaptationStore.status === 'completed' && $adaptationStore.adaptation?.adapted_cv}
			{@const adaptationId = $adaptationStore.adaptation.id}
			<div class="adapt__result">
				<h2>{$_('adapt.result.heading')}</h2>
				<AdaptationResult adapted={$adaptationStore.adaptation.adapted_cv} />
				<DownloadButtons
					label={$_('adapt.result.downloadLabel')}
					load={(format) => apiClient.exportAdaptation(adaptationId, format)}
				/>
			</div>
		{/if}

		<details class="adapt__previous">
			<summary>{$_('adapt.previous.heading')}</summary>
			{#if loadingPrevious}
				<p class="adapt__muted">…</p>
			{:else if previousError}
				<p class="adapt__error" role="alert">{previousError}</p>
			{:else if previousAdaptations.length === 0}
				<p class="adapt__muted">{$_('adapt.previous.empty')}</p>
			{:else}
				<ul class="adapt__list">
					{#each previousAdaptations as item (item.id)}
						<li class="adapt__list-item">
							<span class="adapt__list-id">#{item.id}</span>
							<span class="adapt__list-status adapt__list-status--{item.status}">
								{item.status === 'completed'
									? $_('adapt.previous.statusCompleted')
									: item.status === 'failed'
										? $_('adapt.previous.statusFailed')
										: $_('adapt.previous.statusPending')}
							</span>
							<span class="adapt__list-date">{formatAdaptDate(item.created_at)}</span>
						</li>
					{/each}
				</ul>
			{/if}
		</details>
	</section>
{/if}

<style>
	.adapt {
		display: flex;
		flex-direction: column;
		gap: var(--space-6);
	}

	.adapt h2 {
		margin: 0 0 var(--space-2);
		font-size: var(--text-lg);
		color: var(--color-ink-strong);
	}

	.adapt__error {
		margin: 0;
		color: var(--color-danger);
		font-size: var(--text-sm);
	}

	.adapt__error-detail {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-xs);
	}

	.adapt__error-detail p {
		margin: var(--space-2) 0 0;
		white-space: pre-wrap;
	}

	.adapt__empty {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.adapt__field {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		font-size: var(--text-sm);
		color: var(--color-ink);
	}

	.adapt__field select {
		padding: var(--space-2) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--clay-fill);
		color: var(--color-ink);
		font-family: inherit;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.adapt__field select:focus-visible {
		outline: 2px solid var(--color-action);
		outline-offset: 1px;
		border-color: var(--color-action);
		box-shadow: var(--clay-lifted);
	}

	.adapt__jd {
		width: 100%;
		padding: var(--space-2) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--clay-fill);
		color: var(--color-ink);
		font-family: inherit;
		resize: vertical;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.adapt__jd:focus {
		outline: 2px solid var(--color-action);
		outline-offset: 1px;
		border-color: var(--color-action);
		box-shadow: var(--clay-lifted);
	}

	.adapt__cta {
		align-self: flex-start;
		padding: var(--space-2) var(--space-4);
		border: none;
		border-radius: var(--radius-card);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		cursor: pointer;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.adapt__cta:hover:not(:disabled) {
		background: var(--color-accent-hover);
		box-shadow: var(--clay-lifted);
	}

	.adapt__cta:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	.adapt__cta:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	/* Asistente de completado: es un paso obligatorio del flujo, así que
	   se anuncia como tal (no como una opción secundaria). */
	.adapt__chat-step {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		padding: var(--space-3) var(--space-4);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--color-surface);
	}

	.adapt__chat-step-title {
		margin: 0;
		color: var(--color-ink-strong);
		font-weight: 600;
		font-size: var(--text-sm);
	}

	.adapt__chat-required {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.adapt__chat-hint {
		margin: 0;
		padding: var(--space-3) var(--space-4);
		border: var(--border-width) dashed var(--color-line);
		border-radius: var(--radius-card);
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.adapt__chat-bypass {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--space-2);
		padding: var(--space-3) var(--space-4);
		border: var(--border-width) solid var(--color-danger);
		border-radius: var(--radius-card);
		background: var(--color-surface);
	}

	.adapt__chat-bypass p {
		margin: 0;
		color: var(--color-ink);
		font-size: var(--text-sm);
	}

	.adapt__chat-bypass-btn {
		padding: var(--space-2) var(--space-4);
		border: none;
		border-radius: var(--radius-card);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		cursor: pointer;
	}

	.adapt__chat-bypass-btn:hover {
		background: var(--color-accent-hover);
	}

	.adapt__chat-bypass-btn:focus-visible {
		box-shadow: var(--clay-focus-ring);
		outline: none;
	}

	.adapt__chat-updated {
		margin: 0;
		color: var(--score-high-ink);
		font-size: var(--text-sm);
		font-weight: 600;
	}

	.adapt__upsell {
		padding: var(--space-4);
		border: var(--border-width) solid var(--color-action);
		border-radius: var(--radius-card);
		background: var(--color-surface);
	}

	.adapt__upsell-text {
		margin: var(--space-2) 0;
		color: var(--color-ink);
	}

	.adapt__upsell a {
		font-weight: 600;
	}

	.adapt__loading {
		display: flex;
		align-items: center;
		gap: var(--space-3);
		padding: var(--space-3) var(--space-4);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card-lg);
		background: var(--color-surface);
		color: var(--color-ink-muted);
	}

	.adapt__spinner {
		width: var(--space-4);
		height: var(--space-4);
		border-radius: var(--radius-circle);
		border: var(--border-width-thick) solid var(--color-line);
		border-top-color: var(--color-action);
		animation: adapt-spin 0.9s linear infinite;
	}

	@keyframes adapt-spin {
		to {
			transform: rotate(360deg);
		}
	}

	.adapt__result {
		padding: var(--space-4) var(--space-5);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--color-surface);
	}

	.adapt__previous {
		margin-top: var(--space-2);
	}

	.adapt__muted {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.adapt__list {
		list-style: none;
		margin: var(--space-2) 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
	}

	.adapt__list-item {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		padding: var(--space-2) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--color-surface);
		font-size: var(--text-sm);
	}

	.adapt__list-id {
		color: var(--color-ink-muted);
		font-variant-numeric: tabular-nums;
	}

	.adapt__list-status {
		padding: var(--space-1) var(--space-2);
		border-radius: var(--radius-pill);
		font-size: var(--text-xs);
		font-weight: 600;
		border: var(--border-width) solid var(--color-line);
		color: var(--color-ink-muted);
	}

	.adapt__list-status--completed {
		border-color: var(--score-high-ink);
		color: var(--score-high-ink);
	}

	.adapt__list-status--failed {
		border-color: var(--color-danger);
		color: var(--color-danger);
	}

	.adapt__list-status--pending {
		border-color: var(--color-action);
		color: var(--color-action);
	}

	.adapt__list-date {
		margin-left: auto;
		color: var(--color-ink-muted);
	}
</style>
