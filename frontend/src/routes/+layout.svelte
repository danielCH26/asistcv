<script lang="ts">
	import '../app.css';
	import { setupI18n } from '$i18n/index';
	import LanguageToggle from '$components/LanguageToggle.svelte';
	import ThemeToggle from '$components/ThemeToggle.svelte';
	import Logo from '$components/Logo.svelte';
	import { page } from '$app/stores';
	import { _ } from 'svelte-i18n';
	import { isAuthenticated, isRecruiter, logout, session, startSessionRefresh } from '$stores/session';

	setupI18n();
	startSessionRefresh();

	$: pathname = $page.url.pathname;

	/**
	 * Dos superficies.
	 *
	 * La PORTADA (marketing) es clara y editorial: es donde se convierte.
	 * La APP es oscura e instrumentada: es donde se trabaja.
	 *
	 * La portada aparece cuando la persona NO tiene cuenta: si ya la tiene,
	 * "/" es la herramienta y tiene que verse como la herramienta. Lo mismo
	 * aplica a /audit: es el funnel anónimo (3 al día, sin registro) y vive
	 * en la superficie clara SOLO sin sesión. Con sesión, el encabezado de
	 * marketing siempre pinta "Iniciar sesión" y "Registrarse", y navegar
	 * ahí desde la app se lee como un deslogueo aunque el token siga vivo.
	 * Los documentos legales (/terms, /privacy, /cookies) también viven en
	 * la superficie clara: son páginas editoriales enlazadas desde el pie,
	 * no pantallas de trabajo.
	 */
	const LEGAL_PATHS = ['/terms', '/privacy', '/cookies'];

	/**
	 * Las pantallas de acceso (login / signup) no son páginas de marketing: la
	 * tarea es escribir un email, no recorrer un producto. Por eso comparten
	 * un pie compacto (legales en una línea) en vez del pie de cuatro columnas,
	 * y su contenido va centrado verticalmente en vez de pegado arriba con un
	 * vacío debajo. El mismo formulario, sin el ruido de alrededor.
	 */
	const AUTH_PATHS = ['/login', '/signup'];

	$: isMarketing =
		pathname === '/login' ||
		pathname === '/signup' ||
		(pathname === '/audit' && !$isAuthenticated) ||
		LEGAL_PATHS.some((p) => pathname.startsWith(p)) ||
		(pathname === '/' && !$isAuthenticated);

	$: isAuth = AUTH_PATHS.some((p) => pathname.startsWith(p));

	const year = new Date().getFullYear();
</script>

{#if isMarketing}
	<div class="marketing">
		<header class="marketing__header">
			<a class="marketing__brand" href="/">
				<span class="marketing__logo"><Logo size={24} /></span>
				<strong>{$_('app.title')}</strong>
			</a>

			<nav class="marketing__nav">
				<a href="/audit">{$_('marketing.nav.audit')}</a>
				<a href="/#planes">{$_('marketing.nav.pricing')}</a>
			</nav>

			<div class="marketing__actions">
				<LanguageToggle />
				<ThemeToggle surface="marketing" />
				<a class="marketing__login" href="/login">{$_('marketing.nav.login')}</a>
				<a class="btn btn--primary" href="/signup">{$_('marketing.nav.signup')}</a>
			</div>
		</header>

		<main class="marketing__main" class:marketing__main--auth={isAuth}>
			<slot />
		</main>

		{#if isAuth}
			<footer class="marketing__footer marketing__footer--compact">
				<nav class="marketing__footer-compact-legal" aria-label={$_('marketing.footer.legal')}>
					<a href="/privacy">{$_('marketing.footer.privacy')}</a>
					<a href="/terms">{$_('marketing.footer.terms')}</a>
					<a href="/cookies">{$_('marketing.footer.cookies')}</a>
				</nav>
				<p class="marketing__footer-rights">{$_('marketing.footer.rights', { values: { year } })}</p>
			</footer>
		{:else}
		<footer class="marketing__footer">
			<div class="marketing__footer-grid">
				<div class="marketing__footer-brand">
					<span class="marketing__logo marketing__logo--footer"><Logo size={22} /></span>
					<p>{$_('app.tagline')}</p>
					<small>{$_('marketing.footer.madeIn')}</small>
				</div>

				<div class="marketing__footer-col">
					<h3>{$_('marketing.footer.product')}</h3>
					<a href="/">{$_('marketing.footer.match')}</a>
					<a href="/adapt">{$_('marketing.footer.adapt')}</a>
					<a href="/audit">{$_('marketing.footer.audit')}</a>
					<a href="/job-offers">{$_('marketing.footer.offers')}</a>
				</div>

				<div class="marketing__footer-col">
					<h3>{$_('marketing.footer.account')}</h3>
					<a href="/login">{$_('marketing.footer.login')}</a>
					<a href="/signup">{$_('marketing.footer.signup')}</a>
					<a href="/#planes">{$_('marketing.footer.pricing')}</a>
				</div>

				<div class="marketing__footer-col">
					<h3>{$_('marketing.footer.legal')}</h3>
					<a href="/privacy">{$_('marketing.footer.privacy')}</a>
					<a href="/terms">{$_('marketing.footer.terms')}</a>
					<a href="/cookies">{$_('marketing.footer.cookies')}</a>
					<a href="mailto:eptus.asistcv@gmail.com">{$_('marketing.footer.contact')}</a>
				</div>
			</div>

			<p class="marketing__footer-rights">
				{$_('marketing.footer.rights', { values: { year } })}
			</p>
		</footer>
		{/if}
	</div>
{:else}
	<div class="app-shell" data-surface="app">
		<header class="app-shell__header">
			<a class="app-shell__brand" href="/">
				<span class="app-shell__logo"><Logo size={24} /></span>
				<span class="app-shell__title">
					<strong>{$_('app.title')}</strong>
					<small>{$_('app.tagline')}</small>
				</span>
			</a>

			<nav class="app-shell__nav">
				<a class="app-shell__link" class:is-active={pathname === '/'} href="/">{$_('app.nav.home')}</a>
				<a
					class="app-shell__link"
					class:is-active={pathname.startsWith('/adapt')}
					href="/adapt">{$_('app.nav.jobAdapt')}</a
				>
				<a
					class="app-shell__link"
					class:is-active={pathname.startsWith('/history')}
					href="/history">{$_('app.nav.history')}</a
				>
				<a
					class="app-shell__link"
					class:is-active={pathname.startsWith('/job-offers')}
					href="/job-offers">{$_('app.nav.jobOffers')}</a
				>
				<a
					class="app-shell__link"
					class:is-active={pathname.startsWith('/audit')}
					href="/audit">{$_('app.nav.audit')}</a
				>
				<a
					class="app-shell__link app-shell__link--quiet"
					class:is-active={pathname.startsWith('/profile')}
					href="/profile">{$_('app.nav.profile')}</a
				>
			</nav>

			<div class="app-shell__actions">
				{#if $isRecruiter}
					<a
						class="app-shell__link app-shell__link--quiet"
						class:is-active={pathname.startsWith('/recruiter')}
						href="/recruiter">{$_('app.nav.recruiter')}</a
					>
				{/if}
				<a
					class="app-shell__link app-shell__link--quiet"
					class:is-active={pathname.startsWith('/billing')}
					href="/billing">{$_('app.nav.billing')}</a
				>
				<LanguageToggle />
				<ThemeToggle surface="app" />
				{#if $isAuthenticated}
					<button
						type="button"
						class="app-shell__session"
						title={$session?.user.email ?? ''}
						on:click={() => logout()}>{$_('app.nav.logout')}</button
					>
				{:else}
					<!-- Una persona sin sesión puede caer en cualquier ruta de la app
					     (un enlace compartido, un historial). Sin estos dos enlaces
					     no tenía ninguna forma de entrar. -->
					<a class="app-shell__link app-shell__link--quiet" href="/login"
						>{$_('marketing.nav.login')}</a
					>
					<a class="btn btn--primary app-shell__cta" href="/signup"
						>{$_('marketing.nav.signup')}</a
					>
				{/if}
			</div>
		</header>

		<main class="app-shell__main">
			<slot />
		</main>

		<footer class="app-shell__footer">
			<span>eptus</span>
			<span class="app-shell__footer-tag">{$_('marketing.footer.madeIn')}</span>
			<span class="app-shell__footer-tag">
				{$_('marketing.footer.rights', { values: { year } })}
			</span>
			<!-- Las legales también dentro de la app: quien trabaja logueado
			     no debería tener que salir a la portada para leerlas. -->
			<nav class="app-shell__footer-legal" aria-label={$_('marketing.footer.legal')}>
				<a href="/privacy">{$_('marketing.footer.privacy')}</a>
				<a href="/terms">{$_('marketing.footer.terms')}</a>
				<a href="/cookies">{$_('marketing.footer.cookies')}</a>
			</nav>
		</footer>
	</div>
{/if}

<style>
	/* =====================================================================
	   PORTADA — la superficie editorial, clara
	   ===================================================================== */
	.marketing {
		display: flex;
		flex-direction: column;
		min-height: 100vh;
		background: var(--color-canvas);
	}

	.marketing__header {
		display: flex;
		align-items: center;
		gap: var(--space-6);
		padding: var(--space-4) var(--space-6);
		border-bottom: var(--border-width) solid var(--color-line);
		background: var(--color-canvas);
	}

	.marketing__brand {
		display: inline-flex;
		align-items: center;
		gap: var(--space-3);
		color: var(--color-ink-strong);
		font-size: var(--text-lg);
		letter-spacing: var(--tracking-tight);
	}

	.marketing__brand:hover {
		text-decoration: none;
	}

	.marketing__logo {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		color: var(--color-ink-strong);
	}

	.marketing__nav {
		display: flex;
		gap: var(--space-5);
		margin-left: var(--space-6);
	}

	.marketing__nav a {
		font-size: var(--text-sm);
		color: var(--color-ink-muted);
	}

	.marketing__nav a:hover {
		color: var(--color-ink-strong);
		text-decoration: none;
	}

	.marketing__actions {
		display: flex;
		align-items: center;
		gap: var(--space-4);
		margin-left: auto;
	}

	.marketing__login {
		font-size: var(--text-sm);
		font-weight: 600;
		color: var(--color-ink-strong);
	}

	.marketing__main {
		flex: 1;
		width: 100%;
		max-width: var(--layout-marketing-max);
		margin: 0 auto;
		padding: 0 var(--space-6);
	}

	/* Acceso: el formulario va al centro óptico de la pantalla, no pegado al
	   borde superior con el resto vacío debajo. */
	.marketing__main--auth {
		display: flex;
		flex-direction: column;
		justify-content: center;
		padding-block: var(--space-8);
	}

	/* Pie de una línea para las pantallas de acceso: los legales y el
	   copyright alcanzan. Nada de cuatro columnas en una pantalla cuya tarea
	   es escribir un correo. */
	.marketing__footer--compact {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-3) var(--space-5);
		padding: var(--space-4) var(--space-6);
		border-top: var(--border-width) solid var(--color-line);
		background: var(--color-canvas);
		font-size: var(--text-xs);
		color: var(--color-ink-muted);
	}

	.marketing__footer-compact-legal {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-4);
	}

	.marketing__footer-compact-legal a {
		color: var(--color-ink-muted);
	}

	.marketing__footer-compact-legal a:hover {
		color: var(--color-ink);
		text-decoration: none;
	}

	.marketing__footer--compact .marketing__footer-rights {
		max-width: none;
		margin: 0;
		padding-top: 0;
		border-top: none;
	}

	.marketing__footer {
		margin-top: var(--space-9);
		padding: var(--space-8) var(--space-6) var(--space-6);
		border-top: var(--border-width) solid var(--color-line);
		background: var(--color-surface);
	}

	.marketing__footer-grid {
		display: grid;
		grid-template-columns: 2fr repeat(3, 1fr);
		gap: var(--space-6);
		max-width: var(--layout-marketing-max);
		margin: 0 auto;
	}

	.marketing__footer-brand p {
		margin: var(--space-3) 0 var(--space-1);
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.marketing__footer-brand small {
		color: var(--color-ink-muted);
		font-size: var(--text-xs);
	}

	.marketing__logo--footer {
		color: var(--color-ink-strong);
	}

	.marketing__footer-col {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
	}

	.marketing__footer-col h3 {
		margin: 0 0 var(--space-2);
		font-size: var(--text-2xs);
		letter-spacing: var(--tracking-widest);
		text-transform: uppercase;
		color: var(--color-ink-muted);
	}

	.marketing__footer-col a {
		font-size: var(--text-sm);
		color: var(--color-ink);
	}

	.marketing__footer-rights {
		max-width: var(--layout-marketing-max);
		margin: var(--space-7) auto 0;
		padding-top: var(--space-5);
		border-top: var(--border-width) solid var(--color-line);
		font-size: var(--text-xs);
		color: var(--color-ink-muted);
	}

	@media (max-width: 880px) {
		.marketing__header {
			flex-wrap: wrap;
			gap: var(--space-4);
		}

		.marketing__nav {
			order: 3;
			width: 100%;
			margin-left: 0;
		}

		.marketing__footer-grid {
			grid-template-columns: 1fr 1fr;
		}
	}

	@media (max-width: 640px) {
		.marketing__main {
			padding: 0 var(--space-4);
		}

		.marketing__header,
		.marketing__footer {
			padding-left: var(--space-4);
			padding-right: var(--space-4);
		}

		.marketing__footer-grid {
			grid-template-columns: 1fr;
		}
	}

	/* =====================================================================
	   APP — la superficie instrumentada, oscura
	   ===================================================================== */
	.app-shell {
		display: flex;
		flex-direction: column;
		min-height: 100vh;
		background: var(--color-canvas);
		color: var(--color-ink);
	}

	.app-shell__header {
		display: flex;
		align-items: center;
		gap: var(--space-5);
		padding: var(--space-3) var(--space-6);
		background: var(--color-canvas);
		border-bottom: var(--border-width) solid var(--color-line);
	}

	.app-shell__brand {
		display: inline-flex;
		align-items: center;
		gap: var(--space-3);
		color: var(--color-ink-strong);
	}

	.app-shell__brand:hover {
		text-decoration: none;
	}

	.app-shell__logo {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		width: var(--space-5);
		height: var(--space-5);
		/* El marco de la marca usa la tinta (estructura); la pieza lleva el
		   color de marca, y el token ya se invierte solo en la app. */
		color: var(--color-ink-strong);
	}

	.app-shell__title {
		display: flex;
		flex-direction: column;
		line-height: var(--leading-tight);
	}

	.app-shell__title strong {
		font-size: var(--text-md);
		letter-spacing: var(--tracking-tight);
	}

	.app-shell__title small {
		font-size: var(--text-2xs);
		color: var(--color-ink-muted);
	}

	.app-shell__nav {
		display: flex;
		/* The nav is the one part of the shell whose width is CONTENT-driven:
		   it grows with the number of links (3 logged out, 6 for a recruiter)
		   and with the label length of the active locale. Below 640px it is
		   given `width: 100%` on its own row, and 6 links do not fit a 327px
		   row -- they overflowed the page sideways. Letting the links wrap
		   inside the nav is what keeps that row from becoming a scrollbar.
		   The links keep their own padding and gap; only their line breaking
		   changes. */
		flex-wrap: wrap;
		gap: var(--space-3);
		margin-left: auto;
		margin-right: var(--space-4);
	}

	.app-shell__link {
		padding: var(--space-2) var(--space-3);
		border-radius: var(--radius-control);
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
	}

	.app-shell__link:hover {
		background: var(--color-surface-alt);
		color: var(--color-ink);
		text-decoration: none;
	}

	/* El activo NO se rellena: en una superficie oscura un bloque de color
	   compite con el contenido. El activo se marca con el color de marca y
	   una línea de acento abajo. */
	.app-shell__link.is-active {
		color: var(--color-ink-strong);
		background: var(--color-surface-alt);
	}

	.app-shell__link--quiet {
		color: var(--color-ink-muted);
	}

	.app-shell__actions {
		display: flex;
		align-items: center;
		gap: var(--space-2);
	}

	.app-shell__session {
		padding: var(--space-2) var(--space-3);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-control);
		background: var(--color-surface);
		color: var(--color-ink);
		font-size: var(--text-sm);
		cursor: pointer;
		transition: border-color var(--duration-fast) var(--ease-standard);
	}

	.app-shell__session:hover {
		border-color: var(--color-line-strong);
	}

	.app-shell__session:focus-visible {
		outline: none;
		box-shadow: var(--clay-focus-ring);
	}

	.app-shell__cta {
		padding: var(--space-2) var(--space-3);
		font-size: var(--text-sm);
	}

	.app-shell__main {
		flex: 1;
		width: 100%;
		max-width: var(--layout-content-max);
		margin: 0 auto;
		padding: var(--space-7) var(--space-5);
	}

	.app-shell__footer {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-4);
		padding: var(--space-4) var(--space-6);
		border-top: var(--border-width) solid var(--color-line);
		color: var(--color-ink-muted);
		font-size: var(--text-xs);
	}

	.app-shell__footer-tag {
		color: var(--color-ink-muted);
	}

	.app-shell__footer-legal {
		display: flex;
		gap: var(--space-3);
		margin-left: auto;
	}

	.app-shell__footer-legal a {
		color: var(--color-ink-muted);
	}

	.app-shell__footer-legal a:hover {
		color: var(--color-ink);
		text-decoration: none;
	}

	@media (max-width: 880px) {
		.app-shell__header {
			flex-wrap: wrap;
			gap: var(--space-3);
			padding: var(--space-3) var(--space-4);
		}

		.app-shell__nav {
			order: 3;
			width: 100%;
			margin-left: 0;
			margin-right: 0;
		}

		.app-shell__actions {
			margin-left: auto;
		}

		.app-shell__main {
			padding: var(--space-5) var(--space-4);
		}
	}
</style>
