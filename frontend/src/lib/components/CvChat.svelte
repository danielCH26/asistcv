<script lang="ts">
	import { _ } from 'svelte-i18n';
	import { createEventDispatcher, onMount } from 'svelte';
	import { apiClient } from '$api/client';
	import type { ChatMessage, CvChatPatch } from '$api/types';

	export let cvId: number;
	export let jdText: string = '';
	export let locale: 'es' | 'en' = 'es';

	const dispatch = createEventDispatcher<{ done: { applied: number }; error: void }>();

	/** Ventana de conversación que viaja al backend: coincide con
	 * MAX_TRANSCRIPT_MESSAGES; el backend además recorta por su cuenta.
	 * 32 mensajes = 16 turnos: la entrevista cubre TODOS los requisitos
	 * de la vacante, no solo los primeros. */
	const MAX_TRANSCRIPT = 32;

	type UiMessage = ChatMessage & { id: number };

	let messages: UiMessage[] = [];
	let seq = 0;
	let draft = '';
	let sending = false;
	let error = '';
	/** Qué paso falló, para ofrecer el reintento correcto. */
	let failedStep: 'turn' | 'apply' | null = null;
	let patch: CvChatPatch = {};
	let applied: number | null = null;
	let skipped: number | null = null;

	$: done = applied !== null;

	function push(role: ChatMessage['role'], text: string): void {
		seq += 1;
		messages = [...messages, { id: seq, role, text }];
	}

	/** Acumula lo extraído: los escalares se sobreescriben con el valor nuevo. */
	function mergePatch(acc: CvChatPatch, next: CvChatPatch): CvChatPatch {
		return {
			email: next.email?.trim() || acc.email,
			phone: next.phone?.trim() || acc.phone,
			location: next.location?.trim() || acc.location,
			summary: next.summary?.trim() || acc.summary,
			skills_add: [...(acc.skills_add ?? []), ...(next.skills_add ?? [])],
			experience_notes: [
				...(acc.experience_notes ?? []),
				...(next.experience_notes ?? [])
			],
			languages_add: [...(acc.languages_add ?? []), ...(next.languages_add ?? [])],
			gaps_confirmed: [...(acc.gaps_confirmed ?? []), ...(next.gaps_confirmed ?? [])]
		};
	}

	async function turn(): Promise<void> {
		sending = true;
		error = '';
		failedStep = null;
		try {
			const res = await apiClient.cvChatNext(cvId, {
				jd_text: jdText,
				transcript: messages
					.slice(-MAX_TRANSCRIPT)
					.map(({ role, text }) => ({ role, text })),
				locale,
				// Lo ya extraído: el backend lo resta de los temas pendientes
				// para que el asistente no pregunte otra vez lo mismo.
				extracted: patch
			});
			if (res.reply) push('agent', res.reply);
			if (res.question) push('agent', res.question);
			patch = mergePatch(patch, res.extracted ?? {});
			if (res.done) await finish();
		} catch {
			error = $_('adapt.chat.error');
			failedStep = 'turn';
			dispatch('error');
		} finally {
			sending = false;
		}
	}

	async function finish(): Promise<void> {
		try {
			const res = await apiClient.cvChatApply(cvId, { patch });
			applied = res.applied;
			// Lo que el backend NO pudo escribir (habilidad repetida, tope de
			// habilidades, nota sin entrada) se le dice al usuario: un dato
			// declarado y descartado en silencio es una mentira del chat.
			skipped = res.skipped;
			failedStep = null;
			dispatch('done', { applied: res.applied });
		} catch {
			error = $_('adapt.chat.applyError');
			failedStep = 'apply';
			dispatch('error');
		}
	}

	async function retry(): Promise<void> {
		const step = failedStep;
		error = '';
		failedStep = null;
		if (step === 'apply') {
			await finish();
		} else {
			await turn();
		}
	}

	function send(): void {
		const text = draft.trim();
		if (!text || sending || done) return;
		push('user', text);
		draft = '';
		void turn();
	}

	onMount(() => {
		void turn();
	});
</script>

<article class="cvchat" aria-label={$_('adapt.chat.title')}>
	<header class="cvchat__header">
		<h3 class="cvchat__title">{$_('adapt.chat.title')}</h3>
	</header>

	{#if applied !== null}
		<p class="cvchat__done" role="status">
			{#if applied > 0}
				{$_('adapt.chat.doneMany', { values: { count: applied } })}
			{:else if (patch.gaps_confirmed?.length)}
				{$_('adapt.chat.doneGaps', { values: { count: patch.gaps_confirmed.length } })}
			{:else}
				{$_('adapt.chat.doneNone')}
			{/if}
		</p>
		{#if skipped !== null && skipped > 0}
			<p class="cvchat__done cvchat__done--warn" role="status">
				{$_('adapt.chat.doneSkipped', { values: { count: skipped } })}
			</p>
		{/if}
	{/if}

	{#if error}
		<p class="cvchat__error" role="alert">
			{error}
			{#if failedStep !== null}
				<button type="button" class="cvchat__retry" on:click={retry}>
					{$_('adapt.chat.retry')}
				</button>
			{/if}
		</p>
	{/if}

	<div class="cvchat__log" role="log" aria-live="polite">
		{#each messages as message (message.id)}
			<p class="cvchat__msg cvchat__msg--{message.role}">{message.text}</p>
		{/each}
		{#if sending}
			<p class="cvchat__msg cvchat__msg--agent cvchat__msg--typing">
				{$_('adapt.chat.starting')}
			</p>
		{/if}
	</div>

	<form class="cvchat__form" on:submit|preventDefault={send}>
		<label class="cvchat__sr-only" for="cvchat-input">{$_('adapt.chat.inputLabel')}</label>
		<input
			id="cvchat-input"
			class="cvchat__input"
			type="text"
			bind:value={draft}
			disabled={sending || done}
			placeholder={$_('adapt.chat.placeholder')}
		/>
		<button
			type="submit"
			class="cvchat__send"
			disabled={sending || done || draft.trim() === ''}
		>
			{$_('adapt.chat.send')}
		</button>
	</form>
</article>

<style>
	.cvchat {
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
		padding: var(--space-4) var(--space-5);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card);
		background: var(--color-surface);
		box-shadow: var(--clay-raised);
	}

	.cvchat__header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-3);
		flex-wrap: wrap;
	}

	.cvchat__title {
		margin: 0;
		font-size: var(--text-md);
		color: var(--color-ink-strong);
	}

	.cvchat__done {
		margin: 0;
		padding: var(--space-3) var(--space-4);
		border: var(--border-width) solid var(--score-high-ink);
		border-radius: var(--radius-card);
		color: var(--score-high-ink);
		font-weight: 600;
	}

	.cvchat__done--warn {
		margin-top: var(--space-2);
		border-color: var(--score-mid-ink);
		color: var(--score-mid-ink);
		font-weight: 500;
	}

	.cvchat__error {
		margin: 0;
		color: var(--color-danger);
		font-size: var(--text-sm);
	}

	.cvchat__retry {
		margin-left: var(--space-2);
		padding: var(--space-1) var(--space-2);
		border: var(--border-width) solid var(--color-danger);
		border-radius: var(--radius-control);
		background: var(--clay-fill);
		color: var(--color-danger);
		cursor: pointer;
	}

	.cvchat__retry:focus-visible {
		box-shadow: var(--clay-focus-ring);
		outline: none;
	}

	.cvchat__log {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		max-height: 320px;
		overflow-y: auto;
	}

	.cvchat__msg {
		margin: 0;
		max-width: 85%;
		padding: var(--space-2) var(--space-3);
		border-radius: var(--radius-card);
		font-size: var(--text-sm);
		line-height: var(--leading-normal);
		white-space: pre-wrap;
	}

	.cvchat__msg--agent {
		align-self: flex-start;
		border: var(--border-width) solid var(--color-line);
		background: var(--color-surface-alt);
		color: var(--color-ink);
	}

	.cvchat__msg--user {
		align-self: flex-end;
		border: var(--border-width) solid var(--color-action);
		background: var(--clay-fill);
		color: var(--color-ink-strong);
	}

	.cvchat__msg--typing {
		color: var(--color-ink-muted);
	}

	.cvchat__form {
		display: flex;
		gap: var(--space-2);
	}

	.cvchat__input {
		flex: 1;
		padding: var(--space-2) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-control);
		background: var(--clay-fill);
		color: var(--color-ink);
		font-family: inherit;
	}

	.cvchat__input:focus {
		outline: 2px solid var(--color-action);
		outline-offset: 1px;
		border-color: var(--color-action);
	}

	.cvchat__send {
		padding: var(--space-2) var(--space-4);
		border: none;
		border-radius: var(--radius-control);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		cursor: pointer;
	}

	.cvchat__send:hover:not(:disabled) {
		background: var(--color-accent-hover);
	}

	.cvchat__send:focus-visible {
		box-shadow: var(--clay-focus-ring);
		outline: none;
	}

	.cvchat__send:disabled,
	.cvchat__input:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	.cvchat__sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		padding: 0;
		margin: -1px;
		overflow: hidden;
		clip: rect(0, 0, 0, 0);
		white-space: nowrap;
		border: 0;
	}
</style>
