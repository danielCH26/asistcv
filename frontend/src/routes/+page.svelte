<script lang="ts">
	import { onMount } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import JdForm from '$components/JdForm.svelte';
	import Landing from '$components/Landing.svelte';
	import MatchResult from '$components/MatchResult.svelte';
	import { analysisStore } from '$stores/analysis';
	import { profileStore } from '$stores/profile';
	import { apiClient } from '$api/client';
	// La sesión nativa necesita un token vigente antes de pegarle a la API:
	// `refreshIfNeeded()` lo renueva si está por expirar.
	import { isAuthenticated, refreshIfNeeded } from '$stores/session';
	import { ApiError, type SubscriptionInfo } from '$api/types';
	let subscription: SubscriptionInfo | null = null;
	// 'unknown' | 'none' | 'some'. Si el usuario tiene un CV, el perfil se arma
	// solo a partir de ese CV en el primer match: no hay que anunciarle que
	// "no tiene perfil" cuando en realidad ya tiene el CV con el que crearlo.
	let cvState: 'unknown' | 'none' | 'some' = 'unknown';
	let setupError = '';

	onMount(async () => {
		if (!get(isAuthenticated)) return;
		await refreshIfNeeded();
		try {
			subscription = await apiClient.subscription();
		} catch {
			subscription = null;
		}
		try {
			cvState = (await apiClient.listCvs()).length > 0 ? 'some' : 'none';
		} catch {
			cvState = 'none';
		}
	});

	function usageLabel(): string {
		if (!subscription) return '';
		const matches = subscription.usage['matches_this_month'];
		const limit = subscription.limits['matches_per_month'];
		if (typeof matches !== 'number') return '';
		if (typeof limit !== 'number' || limit <= 0) {
			return $_('billing.usageUnlimited', { values: { used: matches } });
		}
		return $_('billing.usage', { values: { used: matches, limit } });
	}

	/**
	 * Garantiza un Profile propio para el contexto del match; lo crea desde el
	 * CV del usuario si falta (issue #132).
	 *
	 * Antes esto vivía en /profile (`ensureProfile`) y se perdió al mover el
	 * match a la home (#109): `profileStore` se quedaba en null y el submit
	 * salía con un `return` silencioso, así que "Analizar" no hacía nada para
	 * ningún usuario nuevo — ni request, ni error, ni spinner.
	 *
	 * La API ya expone POST /v1/profiles con ownership real (`owner_user_id`),
	 * así que el perfil se arma desde el CV que el usuario ya cargó.
	 */
	async function ensureProfile(): Promise<number> {
		const current = get(profileStore);
		if (current !== null) {
			try {
				await apiClient.getProfile(current);
				return current;
			} catch {
				// 404 = no existe o pertenece a otro usuario. En ambos casos el id
				// cacheado es inservible: olvidarlo evita volver a apuntar al
				// perfil de alguien más (issue #85).
				profileStore.forget();
			}
		}

		const cvs = await apiClient.listCvs();
		const first = cvs[0];
		if (!first) {
			throw new ApiError($_('home.cvRequired'), 409, 'no_cv', 'NO_CV');
		}

		const detail = await apiClient.getCv(first.id);
		const structured = detail.structured ?? {};
		const created = await apiClient.createProfile({
			name:
				typeof structured.full_name === 'string' && structured.full_name
					? structured.full_name
					: 'CV',
			headline: null,
			experience: { items: structured.experience ?? [] },
			skills: { items: structured.skills ?? [] },
			preferences: { location: structured.location ?? null }
		});
		profileStore.set(created.id);
		return created.id;
	}

	async function handleSubmit(event: CustomEvent<{ jdText: string }>) {
		setupError = '';
		try {
			const profileId = await ensureProfile();
			await analysisStore.submit(event.detail.jdText, profileId);
		} catch (err) {
			// El store de análisis se ocupa de sus propios errores; aquí llega
			// el fallo de preparar el perfil (p. ej. que no haya CV todavía).
			setupError = err instanceof ApiError ? err.message : $_('error.title');
		}
	}

	function retry() {
		analysisStore.reset();
		setupError = '';
	}
</script>

<svelte:head>
	<title>eptus · {$isAuthenticated ? $_('app.tagline') : $_('marketing.hero.title') + ' ' + $_('marketing.hero.accent')}</title>
</svelte:head>

{#if !$isAuthenticated}
	<!-- Sin cuenta, "/" es la portada: la herramienta exige CV, cuenta y una
	   vacante pegada, y nada de eso se entiende en los primeros dos segundos. -->
	<Landing />
{:else}
	<section class="home">
		<header class="page-header">
			<div>
				<h1 class="page-header__title">{$_('home.heading')}</h1>
				<p class="page-header__intro">{$_('home.intro')}</p>
			</div>
			<div class="home__meta">
				{#if $profileStore !== null}
					<p class="home__profile">
						{$_('home.profileLabel')}: <strong>#{$profileStore}</strong>
					</p>
				{/if}
				{#if usageLabel()}
					<p class="home__usage">{usageLabel()}</p>
				{/if}
			</div>
		</header>

		{#if cvState === 'none' && $profileStore === null}
			<!-- Sin CV no hay match posible: el match crea el perfil desde el CV
			   (ensureProfile) y sin CV lanza NO_CV. En vez de dejar el
			   formulario ahí para que falle al enviar, se dice qué falta y se
			   da el paso siguiente. -->
			<section class="empty-state home__no-profile" data-testid="home-no-profile">
				<h2>{$_('home.noProfileTitle')}</h2>
				<p>{$_('home.noProfileBody')}</p>
				<a class="home__no-profile-cta" href="/profile">{$_('home.profileMissingCta')}</a>
			</section>
		{/if}

		<JdForm on:submit={handleSubmit} loading={$analysisStore.status === 'loading'} />

		{#if $analysisStore.status === 'loading'}
			<section class="home__loading" aria-live="polite">
				<div class="home__spinner" aria-hidden="true"></div>
				<h2>{$_('loading.title')}</h2>
				<p>{$_('loading.subtitle')}</p>
				<small>{$_('loading.detail')}</small>
			</section>
		{/if}

		{#if $analysisStore.status === 'error'}
			<section class="home__error alert" role="alert">
				<h2>{$_('error.title')}</h2>
				<p>{$analysisStore.error}</p>
				<button type="button" on:click={retry}>{$_('error.retry')}</button>
			</section>
		{/if}

		{#if setupError}
			<section class="home__error alert" role="alert" data-testid="home-setup-error">
				<h2>{$_('error.title')}</h2>
				<p>{setupError}</p>
				<a class="home__setup-cta" href="/profile">{$_('home.profileMissingCta')}</a>
			</section>
		{/if}

		{#if $analysisStore.status === 'done' && $analysisStore.result}
			<MatchResult analysis={$analysisStore.result} />
			<a class="home__adapt-cta" href="/adapt">{$_('home.adaptCta')}</a>
		{/if}
	</section>
{/if}

<style>
	.home {
		display: flex;
		flex-direction: column;
		gap: var(--space-5);
	}

	.home__meta {
		display: flex;
		flex-direction: column;
		align-items: flex-end;
		gap: var(--space-1);
		text-align: right;
	}

	/* Estado vacío con CTA: sin CV no hay match posible, así que en vez de
	   dejar el formulario ahí para que falle, se explica qué falta. */
	.home__no-profile p {
		max-width: 44ch;
		margin: 0;
	}

	.home__no-profile-cta {
		padding: var(--space-2) var(--space-4);
		border: var(--border-width) solid transparent;
		border-radius: var(--radius-control);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		font-size: var(--text-sm);
		text-decoration: none;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.home__no-profile-cta:hover {
		text-decoration: none;
		box-shadow: var(--clay-lifted);
	}

	.home__no-profile-cta:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	/* Match → adapt is the product's natural next step: the CTA rides the
	   result with the primary control treatment (control, so clay). El CTA de
	   setup comparte tratamiento porque es el mismo tipo de acción. */
	.home__adapt-cta,
	.home__setup-cta {
		align-self: flex-start;
		padding: var(--space-2) var(--space-4);
		border: var(--border-width) solid transparent;
		border-radius: var(--radius-control);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		font-size: var(--text-sm);
		text-decoration: none;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.home__adapt-cta:hover,
	.home__setup-cta:hover {
		text-decoration: none;
		box-shadow: var(--clay-lifted);
	}

	.home__adapt-cta:focus-visible,
	.home__setup-cta:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	.home__profile {
		font-size: var(--text-sm);
	}

	.home__usage {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--color-ink-muted);
	}

	/* Status panels, not controls. Flat. */
	.home__loading,
	.home__error {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: var(--space-2);
		padding: var(--space-5);
		border-radius: var(--radius-panel);
		text-align: center;
	}

	.home__loading {
		background: var(--color-surface);
		border: var(--border-width) solid var(--color-line);
	}

	.home__error {
		color: var(--color-danger);
	}

	.home__spinner {
		width: var(--space-6);
		height: var(--space-6);
		border-radius: var(--radius-circle);
		border: var(--border-width-heavy) solid var(--color-line);
		border-top-color: var(--color-action);
		animation: spin 0.9s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	/* A control: clay. */
	.home__error button {
		margin-top: var(--space-2);
		padding: var(--space-2) var(--space-4);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-control);
		background: var(--clay-fill);
		color: var(--color-danger);
		font-weight: 600;
		cursor: pointer;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.home__error button:hover {
		box-shadow: var(--clay-lifted);
	}

	.home__error button:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}
</style>
