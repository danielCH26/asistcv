<script lang="ts">
	/**
	 * La portada de eptus: la superficie editorial, clara.
	 *
	 * Existe porque "/" es la herramienta y la herramienta necesita cuenta,
	 * CV y una vacante pegada. Quien llega sin cuenta no entiende nada de eso
	 * en los primeros dos segundos. Esta página cuenta el producto, enséña
	 * los precios en pesos y cierra con una sola acción.
	 *
	 * Los PRECIOS vienen de la API (`GET /v1/billing/plans`): la tabla de COP
	 * vive en el backend (`cop_prices.py`) y la muestra la pasarela que cobra.
	 * Duplicar el número acá sería una segunda fuente de verdad.
	 */
	import { onMount } from 'svelte';
	import { _, json, locale } from 'svelte-i18n';
	import { apiClient } from '$api/client';
	import type { Plan } from '$api/types';
	import Logo from '$components/Logo.svelte';
	import Icon from '$components/Icon.svelte';
	import StepArt from '$components/StepArt.svelte';

	let plans: Plan[] = [];

	onMount(async () => {
		try {
			plans = await apiClient.plans();
		} catch {
			// Sin catálogo no hay precios: la sección se oculta en vez de
			// mostrar un cero, que sería un precio mentiroso.
			plans = [];
		}
	});

	const SHOWN = ['free', 'job_seeker_monthly', 'recruiter_starter'] as const;

	/** Un plan sin precio en COP no se muestra: la portada no puede prometer
	 *  una cifra que el backend no respalda. Si el catálogo todavía no trae
	 *  `price_cop` (backend viejo), la sección entera desaparece en vez de
	 *  pintar un "COPNaN". */
	type PlanWithCopPrice = Plan & { price_cop: number };

	function hasCopPrice(plan: Plan | undefined): plan is PlanWithCopPrice {
		return plan !== undefined && typeof plan.price_cop === 'number';
	}

	$: visiblePlans = SHOWN.map((id) => plans.find((p) => p.plan_id === id)).filter(
		hasCopPrice
	);

	function formatCop(value: number): string {
		return new Intl.NumberFormat($locale === 'en' ? 'en-US' : 'es-CO', {
			style: 'currency',
			currency: 'COP',
			maximumFractionDigits: 0
		}).format(value);
	}

	function featuresFor(planId: string): string[] {
		const key =
			planId === 'free'
				? 'marketing.pricing.freeFeatures'
				: planId === 'job_seeker_monthly'
					? 'marketing.pricing.seekerFeatures'
					: 'marketing.pricing.recruiterFeatures';
		// Las listas se leen con `json`: `$_` formatea a string y svelte-i18n
		// avisa (y devuelve nada) cuando el mensaje no es texto.
		const value = $json(key);
		return Array.isArray(value) ? (value as string[]) : [];
	}

	function nameFor(planId: string): string {
		if (planId === 'free') return $_('marketing.pricing.free');
		if (planId === 'job_seeker_monthly') return $_('app.nav.jobSeekerPlan');
		return $_('marketing.pricing.forRecruiters');
	}

	const features = [
		{ key: 'match', title: 'match', body: 'body' },
		{ key: 'adapt', title: 'title', body: 'body' },
		{ key: 'audit', title: 'title', body: 'body' },
		{ key: 'offers', title: 'title', body: 'body' }
	] as const;

	const faqs = ['q1', 'q2', 'q3', 'q4'] as const;
	const steps = ['one', 'two', 'three'] as const;

	/**
	 * Los tres momentos de la sección de personas.
	 *
	 * Las fotos están GENERADAS, así que no hay ninguna imagen con derechos
	 * de terceros. Y no son personas reales con citas: eptus vende
	 * "coincidencia honesta, sin adornos", y una foto con un testimonio
	 * inventado sería el adorno exacto que la marca no vende. Lo que se ve
	 * es lo que eptus le hace a la persona que llega.
	 */
	const people = [
		{ key: 'cv', photo: 'eptus-persona-vacante.jpg' },
		{ key: 'match', photo: 'eptus-persona-encaje.jpg' },
		{ key: 'offer', photo: 'eptus-persona-entrevista.jpg' }
	] as const;

	/**
	 * El titular se arma palabra por palabra: es lo que permite que entre
	 * escalonado, con la palabra acentuada cayendo al final.
	 */
	function words(text: string): string[] {
		return text.split(/\s+/).filter(Boolean);
	}

	$: titleWords = words($_('marketing.hero.title'));
	$: accentWords = words($_('marketing.hero.accent'));

	/**
	 * La problemática que eptus resuelve, en rotación.
	 *
	 * Describen el problema real de quien busca empleo —no son testimonios
	 * ni promesas—. Entran en rotación en el hero porque una sola frase fija
	 * no alcanza para decir por qué existe el producto, y cinco fijas
	 * cansan. La lista se lee del catálogo (`json`, no `$_`: `$_` formatea a
	 * string y svelte-i18n avisa cuando el mensaje no es texto).
	 */
	function problemPhrases(): string[] {
		const value = $json('marketing.problem.phrases');
		return Array.isArray(value) ? (value as string[]) : [];
	}

	$: problems = problemPhrases();

	/**
	 * El nombre de la marca, letra por letra, para que pueda entrar escalonado
	 * al lado del símbolo. "eptus" no se traduce: es el nombre.
	 */
	$: brandLetters = ($_('app.title') || 'eptus').split('');

	let problemIndex = 0;
	let reduceMotion = false;

	onMount(() => {
		// `matchMedia` no existe en jsdom ni en navegadores muy viejos: sin la
		// preferencia disponible, la rotación sigue (el movimiento reducido
		// lo apaga además el CSS de la animación de entrada).
		const query =
			typeof window.matchMedia === 'function'
				? window.matchMedia('(prefers-reduced-motion: reduce)')
				: null;
		const sync = () => {
			reduceMotion = query?.matches ?? false;
		};
		sync();
		query?.addEventListener('change', sync);

		const timer = setInterval(() => {
			// Con movimiento reducido la rotación se detiene y la frase queda
			// quieta. El colapso global de duraciones a 0.01ms no sirve acá:
			// una rotación a 0.01ms es un parpadeo, no una frase.
			if (!reduceMotion) {
				problemIndex = (problemIndex + 1) % Math.max(problems.length, 1);
			}
		}, 6000);

		return () => {
			clearInterval(timer);
			query?.removeEventListener('change', sync);
		};
	});
</script>

<section class="landing">
	<!-- ===================== HERO ===================== -->
	<header class="hero">
		<!-- Primera sección: solo la marca y su mensaje. El símbolo cuenta la
		     metáfora ("la pieza que encaja"), el nombre la firma y el titular
		     dice qué promete eptus. Nada más aquí. -->
		<div class="hero__brand">
			<div class="hero__mark">
				<span class="hero__mark-plate">
					<Logo size={72} animated />
				</span>
				<span class="hero__wordmark">
					{#each brandLetters as letter, i}
						<span class="hero__letter" style="--i: {i}">{letter}</span>
					{/each}
				</span>
			</div>

			<h1>
				{#each titleWords as word, i}
					<span class="h1__word" style="--i: {i}">{word}</span>{' '}
				{/each}
				<em>
					{#each accentWords as word, i}
						<span class="h1__word" style="--i: {i + titleWords.length}">{word}</span>{' '}
					{/each}
				</em>
			</h1>
		</div>

		<!-- Segunda sección: el problema que eptus resuelve y lo que sigue:
		     la frase en rotación, el subtítulo y las acciones. -->
		<div class="hero__body">
			<p class="eyebrow">{$_('marketing.hero.kicker')}</p>

			<!-- La problemática que eptus resuelve, en rotación. Para lectores de
			     pantalla hay una versión fija: la rotación es decorativa y no
			     se anuncia en cada cambio. -->
			<div class="problem">
				<span class="problem__sr">{$_('marketing.problem.sr')}</span>
				<p class="problem__text" aria-hidden="true">
					{#key problemIndex}
						<span class="problem__phrase">{problems[problemIndex] ?? ''}</span>
					{/key}
				</p>
			</div>

			<p class="hero__subtitle">{$_('marketing.hero.subtitle')}</p>
			<div class="hero__actions">
				<a class="btn btn--primary" href="/signup">{$_('marketing.hero.ctaPrimary')}</a>
				<a class="btn btn--ghost" href="#planes">{$_('marketing.hero.ctaSecondary')}</a>
			</div>
			<ul class="hero__trust">
				<li>{$_('marketing.hero.trust1')}</li>
				<li>{$_('marketing.hero.trust2')}</li>
				<li>{$_('marketing.hero.trust3')}</li>
			</ul>
		</div>
	</header>

	<!-- ===================== PERSONAS ===================== -->
	<section class="section section--indigo people" id="personas">
		<h2 class="section__title">{$_('marketing.people.heading')}</h2>
		<p class="section__subtitle">{$_('marketing.people.subtitle')}</p>
		<ul class="people__grid">
			{#each people as moment}
				<li class="people__item">
					<div class="people__art">
						<img
							src="/people/{moment.photo}"
							alt={$_(`marketing.people.${moment.key}.alt`)}
							width="1024"
							height="576"
							loading="lazy"
							decoding="async"
						/>
					</div>
					<h3>{$_(`marketing.people.${moment.key}.title`)}</h3>
					<p>{$_(`marketing.people.${moment.key}.body`)}</p>
				</li>
			{/each}
		</ul>
	</section>

	<!-- ===================== PASOS ===================== -->
	<section class="section" id="como-funciona">
		<h2 class="section__title">{$_('marketing.steps.heading')}</h2>
		<p class="section__subtitle">{$_('marketing.steps.subtitle')}</p>
		<ol class="steps">
			{#each steps as step, index}
				<li class="steps__item">
					<span class="steps__art">
						<StepArt step={step} />
					</span>
					<span class="steps__number">{String(index + 1).padStart(2, '0')}</span>
					<h3>{$_(`marketing.steps.${step}.title`)}</h3>
					<p>{$_(`marketing.steps.${step}.body`)}</p>
				</li>
			{/each}
		</ol>
	</section>

	<!-- ===================== FEATURES ===================== -->
	<section class="section section--tint" id="producto">
		<h2 class="section__title">{$_('marketing.features.heading')}</h2>
		<p class="section__subtitle">{$_('marketing.features.subtitle')}</p>
		<div class="features">
			{#each features as feature}
				<article class="features__item">
					<span class="features__icon">
						<Icon name={feature.key} />
					</span>
					<h3>{$_(`marketing.features.${feature.key}.title`)}</h3>
					<p>{$_(`marketing.features.${feature.key}.body`)}</p>
				</article>
			{/each}
		</div>
	</section>

	<!-- ===================== PLANES ===================== -->
	<!-- La sección existe SIEMPRE: el CTA "Ver planes" y los enlaces del pie
	     apuntan a #planes. Si el catálogo no se puede cargar, la sección lo
	     dice en vez de desaparecer — un ancla que no lleva a ninguna parte
	     es un enlace roto, y el precio sigue siendo el mismo. -->
	<section class="section" id="planes">
		<h2 class="section__title">{$_('marketing.pricing.heading')}</h2>
		<p class="section__subtitle">{$_('marketing.pricing.subtitle')}</p>
		{#if visiblePlans.length > 0}
			<div class="plans">
				{#each visiblePlans as plan}
					<article class="plans__item" class:plans__item--highlight={plan.plan_id === 'job_seeker_monthly'}>
						<p class="plans__name">{nameFor(plan.plan_id)}</p>
						<p class="plans__amount">
							{plan.price_cop === 0
								? $_('marketing.pricing.free')
								: formatCop(plan.price_cop)}
							{#if plan.price_cop > 0}
								<small>{$_('marketing.pricing.perMonth')}</small>
							{/if}
						</p>
						{#if plan.plan_id === 'job_seeker_monthly'}
							<p class="plans__badge">{$_('marketing.pricing.mostPopular')}</p>
						{/if}
						<ul class="plans__features">
							{#each featuresFor(plan.plan_id) as feature}
								<li>{feature}</li>
							{/each}
						</ul>
						<a class="btn btn--primary plans__cta" href="/signup">
							{plan.price_cop === 0 ? $_('marketing.hero.ctaPrimary') : $_('marketing.pricing.cta')}
						</a>
					</article>
				{/each}
			</div>
		{:else}
			<p class="plans__unavailable">{$_('marketing.pricing.unavailable')}</p>
		{/if}
	</section>

	<!-- ===================== FAQ ===================== -->
	<section class="section section--tint" id="faq">
		<h2 class="section__title">{$_('marketing.faq.heading')}</h2>
		<dl class="faq">
			{#each faqs as faq}
				<div class="faq__item">
					<dt>{$_(`marketing.faq.${faq}`)}</dt>
					<dd>{$_(`marketing.faq.a${faq.slice(1)}`)}</dd>
				</div>
			{/each}
		</dl>
	</section>

	<!-- ===================== CTA FINAL ===================== -->
	<section class="final">
		<h2>{$_('marketing.final.title')}</h2>
		<p>{$_('marketing.final.body')}</p>
		<a class="btn btn--primary" href="/signup">{$_('marketing.final.cta')}</a>
	</section>
</section>

<style>
	.landing {
		display: flex;
		flex-direction: column;
		gap: var(--space-9);
	}

	/* --- Hero --------------------------------------------------------------- */
	.hero {
		display: flex;
		flex-direction: column;
		gap: var(--space-9);
		padding: var(--space-9) 0 var(--space-8);
	}

	/* Primera sección del hero: la marca y su mensaje. En pantallas anchas la
	   marca ocupa su propia columna —la del ancho de la marca, no media
	   pantalla—: así la marca y el titular forman un solo bloque compuesto
	   en vez de dos cosas separadas por un vacío. */
	.hero__brand {
		display: grid;
		grid-template-columns: 1fr;
		align-items: center;
		gap: var(--space-7);
	}

	@media (min-width: 880px) {
		.hero__brand {
			grid-template-columns: auto minmax(0, 1fr);
			gap: var(--space-9);
		}
	}

	/* Segunda sección del hero: el problema, el subtítulo y las acciones. */
	.hero__body {
		max-width: 46rem;
	}

	.hero__mark {
		display: inline-flex;
		align-items: center;
		gap: var(--space-4);
		/* El bloque no entra con la entrada genérica del hero: la marca se
		   dibuja sola y el nombre entra letra por letra. */
		animation: none;
	}

	.hero__mark-plate {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		padding: var(--space-4);
		background: var(--color-surface);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-panel);
		box-shadow: var(--clay-raised);
		color: var(--color-ink-strong);
	}

	/* El nombre de la marca, al lado del símbolo. Entra letra por letra,
	   con el mismo resorte del titular. La entrada completa dura ~3 s: cada
	   letra tarda 1 s en entrar y van escalonadas cada 350 ms, así que la
	   última se asienta en el segundo 3. */
	.hero__wordmark {
		display: inline-flex;
		font-size: var(--text-4xl);
		font-weight: 600;
		letter-spacing: var(--tracking-tighter);
		line-height: 1;
		color: var(--color-ink-strong);
	}

	.hero__letter {
		display: inline-block;
		animation: h1-word calc(var(--duration-slow) * 2.95) var(--ease-out) backwards;
		animation-delay: calc(
			var(--duration-slow) * 1.75 + var(--duration-slow) * var(--i) * 1.03
		);
	}

	/* La última letra no carga el tracking del final: se lo devuelve, o
	   el nombre se ve corrido hacia la izquierda. */
	.hero__letter:last-child {
		margin-right: 0.03em;
	}

	/* La entrada de la segunda sección del hero: el texto sube escalonado.
	   Las duraciones salen de los tokens de movimiento, así que el bloque de
	   `prefers-reduced-motion` las colapsa y la portada aparece ya lista. */
	.hero__body > * {
		animation: hero-rise calc(var(--duration-slow) * 1.4) var(--ease-out) backwards;
	}

	.hero__body > *:nth-child(1) {
		animation-delay: calc(var(--duration-slow) * 0.2);
	}

	.hero__body > *:nth-child(2) {
		animation-delay: calc(var(--duration-slow) * 0.4);
	}

	.hero__body > *:nth-child(3) {
		animation-delay: calc(var(--duration-slow) * 0.6);
	}

	.hero__body > *:nth-child(4) {
		animation-delay: calc(var(--duration-slow) * 0.8);
	}

	.hero__body > *:nth-child(5) {
		animation-delay: calc(var(--duration-slow) * 1);
	}

	/* --- La problemática, en rotación ------------------------------------- */
	.problem {
		display: flex;
		align-items: flex-start;
		gap: var(--space-3);
		margin: 0 0 var(--space-5);
		padding-left: var(--space-4);
		border-left: var(--border-width-heavy) solid var(--color-action);
		/* La frase manda en el hero: es el problema que eptus resuelve, y
		   tiene que leerse de un vistazo. El tamaño vive en el contenedor
		   para que el alto reservado se mida en la misma escala. */
		font-size: var(--text-display-sm);
		line-height: var(--leading-snug);
		/* Se reservan dos líneas para que el hero no salte cuando cambia
		   la frase. */
		min-height: 2.5em;
	}

	/* La versión fija para lectores de pantalla: la rotación es decorativa y
	   no debe anunciar cada cambio. */
	.problem__sr {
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

	.problem__text {
		margin: 0;
		font-size: inherit;
		line-height: inherit;
		letter-spacing: var(--tracking-tight);
		font-weight: 600;
		color: var(--color-ink-strong);
	}

	.problem__phrase {
		display: inline-block;
		animation: problem-in calc(var(--duration-slow) * 1.2) var(--ease-out) backwards;
	}

	@keyframes problem-in {
		from {
			opacity: 0;
			transform: translateY(8px);
		}

		to {
			opacity: 1;
			transform: none;
		}
	}

	/* La rotación ES movimiento: con movimiento reducido la frase se queda
	   quieta. Acá no alcanza el colapso global de duraciones a 0.01ms —una
	   rotación a 0.01ms es un parpadeo, no una frase— y por eso la detiene el
	   propio JavaScript, que además ya lee la misma preferencia. */
	@media (prefers-reduced-motion: reduce) {
		.problem__phrase {
			animation: none;
		}
	}

	@media (max-width: 640px) {
		.problem {
			/* En pantallas angostas la frase baja de escala y las más largas
			   ocupan tres líneas: se reservan las tres para que el CTA no se
			   mueva. */
			font-size: var(--text-2xl);
			min-height: 3.75em;
		}
	}

	@keyframes hero-rise {
		from {
			opacity: 0;
			transform: translateY(10px);
		}

		to {
			opacity: 1;
			transform: none;
		}
	}

	.hero h1 {
		margin: 0;
		font-size: var(--text-display-lg);
		line-height: 1.02;
		letter-spacing: var(--tracking-tighter);
		font-weight: 600;
		color: var(--color-ink-strong);
	}

	/* El titular no entra como bloque: entra palabra por palabra, y con el
	   mismo compás lento de la marca —cada palabra tarda 900 ms y van
	   escalonadas cada 160 ms, así que el titular se asienta un poco antes
	   que el nombre. */
	.h1__word {
		display: inline-block;
		animation: h1-word calc(var(--duration-slow) * 2.65) var(--ease-out) backwards;
		animation-delay: calc(
			var(--duration-slow) * 2.9 + var(--duration-slow) * var(--i) * 0.47
		);
	}

	@keyframes h1-word {
		from {
			opacity: 0;
			transform: translateY(0.35em);
		}

		to {
			opacity: 1;
			transform: none;
		}
	}

	.hero h1 em {
		font-style: normal;
		color: var(--color-action);
	}

	.hero__subtitle {
		margin: 0 0 var(--space-6);
		font-size: var(--text-lg);
		line-height: var(--leading-relaxed);
		color: var(--color-ink-muted);
		max-width: 38rem;
	}

	.hero__actions {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-3);
		margin-bottom: var(--space-5);
	}

	.hero__trust {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-5);
		margin: 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-sm);
		color: var(--color-ink-muted);
	}

	.hero__trust li {
		display: flex;
		align-items: center;
		gap: var(--space-2);
	}

	.hero__trust li::before {
		content: '';
		width: 5px;
		height: 5px;
		border-radius: var(--radius-circle);
		background: var(--color-action);
	}

	/* --- Secciones ---------------------------------------------------------- */
	.section {
		padding-top: var(--space-7);
		border-top: var(--border-width) solid var(--color-line);
	}

	/* Cada bloque de la portada lleva su propio material, para que la
	   página se lea por secciones y no como una columna interminable. Los
	   materiales son los del sistema — `--color-action-muted` para el bloque
	   humano y `--color-surface-alt` para los de contenido—, así que no
	   entra ningún color nuevo ni se mueve la paleta. */
	.section--indigo,
	.section--tint {
		margin-top: var(--space-7);
		padding: var(--space-6);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-panel);
	}

	.section--indigo {
		background: var(--color-action-muted);
	}

	.section--tint {
		background: var(--color-surface-alt);
	}

	.section__title {
		margin: 0;
		font-size: var(--text-3xl);
		line-height: var(--leading-tight);
		letter-spacing: var(--tracking-tighter);
		font-weight: 600;
		color: var(--color-ink-strong);
	}

	.section__subtitle {
		margin: var(--space-3) 0 var(--space-6);
		font-size: var(--text-lg);
		color: var(--color-ink-muted);
		max-width: 40rem;
	}

	/* --- Pasos -------------------------------------------------------------- */
	.steps {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
		gap: var(--space-6);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.steps__item {
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		padding-top: var(--space-4);
		border-top: var(--border-width-thick) solid var(--color-ink-strong);
	}

	/* La ilustración va arriba del texto: el paso se entiende antes de
	   leerlo. Es una maqueta del producto, no una captura. */
	.steps__art {
		display: block;
		padding: var(--space-4);
		margin-bottom: var(--space-3);
		background: var(--color-surface-alt);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card-lg);
	}

	.steps__number {
		font-family: var(--font-mono);
		font-size: var(--text-xs);
		letter-spacing: var(--tracking-wide);
		color: var(--color-action);
	}

	.steps__item h3 {
		margin: 0;
		font-size: var(--text-lg);
		letter-spacing: var(--tracking-tight);
		color: var(--color-ink-strong);
	}

	.steps__item p {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
		line-height: var(--leading-relaxed);
	}

	/* --- Features ----------------------------------------------------------- */
	.features {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
		gap: var(--space-5);
	}

	.features__item {
		padding: var(--space-5);
		background: var(--color-surface);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card-lg);
		box-shadow: var(--clay-raised);
	}

	/* El icono va en su propia baldosa: la tarjeta deja de ser solo texto y
	   el lector reconoce la categoría de un vistazo. */
	.features__icon {
		display: grid;
		place-items: center;
		width: var(--space-7);
		height: var(--space-7);
		margin-bottom: var(--space-4);
		border-radius: var(--radius-control);
		background: var(--color-action-muted);
		color: var(--color-action);
	}

	.features__item h3 {
		margin: 0 0 var(--space-2);
		font-size: var(--text-md);
		letter-spacing: var(--tracking-tight);
		color: var(--color-ink-strong);
	}

	.features__item p {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
		line-height: var(--leading-relaxed);
	}

	/* --- Personas ------------------------------------------------------------ */
	.people__grid {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: var(--space-5);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.people__item {
		display: flex;
		flex-direction: column;
		gap: var(--space-3);
		padding: var(--space-4);
		background: var(--color-surface);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-card-lg);
		box-shadow: var(--clay-raised);
	}

	.people__art {
		overflow: hidden;
		border-radius: var(--radius-card);
		background: var(--color-surface-alt);
	}

	.people__art img {
		display: block;
		width: 100%;
		height: auto;
		aspect-ratio: 16 / 9;
		object-fit: cover;
	}

	.people__item h3 {
		margin: 0;
		font-size: var(--text-lg);
		letter-spacing: var(--tracking-tight);
		color: var(--color-ink-strong);
	}

	.people__item p {
		margin: 0;
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
		line-height: var(--leading-relaxed);
	}

	/* --- Planes ------------------------------------------------------------- */
	.plans {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: 0;
		border-top: var(--border-width) solid var(--color-line);
	}

	.plans__item {
		display: flex;
		flex-direction: column;
		padding: var(--space-5) var(--space-6);
		border-left: var(--border-width) solid var(--color-line);
	}

	.plans__item:first-child {
		border-left: none;
		padding-left: 0;
	}

	.plans__item--highlight {
		background: var(--color-surface);
		border-radius: var(--radius-card-lg);
		border-left: none;
		box-shadow: var(--clay-raised);
	}

	.plans__name {
		margin: 0;
		font-size: var(--text-xs);
		letter-spacing: var(--tracking-widest);
		text-transform: uppercase;
		color: var(--color-ink-muted);
	}

	.plans__amount {
		margin: var(--space-3) 0 var(--space-2);
		font-size: var(--text-4xl);
		font-weight: 600;
		letter-spacing: var(--tracking-tighter);
		color: var(--color-ink-strong);
	}

	.plans__amount small {
		font-size: var(--text-sm);
		font-weight: 500;
		color: var(--color-ink-muted);
		letter-spacing: 0;
	}

	.plans__badge {
		margin: 0 0 var(--space-3);
		font-size: var(--text-2xs);
		letter-spacing: var(--tracking-widest);
		text-transform: uppercase;
		color: var(--color-action);
	}

	.plans__features {
		margin: var(--space-3) 0 var(--space-5);
		padding: 0;
		list-style: none;
		display: flex;
		flex-direction: column;
		gap: var(--space-2);
		font-size: var(--text-sm);
		color: var(--color-ink-muted);
	}

	.plans__features li {
		padding-left: var(--space-4);
		position: relative;
	}

	.plans__features li::before {
		content: '';
		position: absolute;
		left: 0;
		top: 0.55em;
		width: 4px;
		height: 4px;
		border-radius: var(--radius-circle);
		background: var(--color-line-strong);
	}

	.plans__cta {
		margin-top: auto;
		align-self: flex-start;
	}

	/* Sin catálogo la sección sigue existiendo (el ancla #planes tiene que
	   llevar a alguna parte), pero sin fingir un precio. */
	.plans__unavailable {
		margin: 0;
		padding: var(--space-5);
		background: var(--color-surface);
		border: var(--border-width) dashed var(--color-line-strong);
		border-radius: var(--radius-card-lg);
		color: var(--color-ink-muted);
		font-size: var(--text-sm);
		line-height: var(--leading-relaxed);
	}

	/* --- FAQ ---------------------------------------------------------------- */
	.faq {
		margin: 0;
		display: flex;
		flex-direction: column;
	}

	.faq__item {
		display: grid;
		grid-template-columns: minmax(220px, 1fr) 2fr;
		gap: var(--space-5);
		padding: var(--space-4) 0;
		border-bottom: var(--border-width) solid var(--color-line);
	}

	.faq__item dt {
		font-weight: 600;
		color: var(--color-ink-strong);
	}

	.faq__item dd {
		margin: 0;
		color: var(--color-ink-muted);
		line-height: var(--leading-relaxed);
	}

	/* --- CTA final ---------------------------------------------------------- */
	.final {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--space-3);
		padding: var(--space-8) var(--space-6);
		background: var(--color-surface);
		border: var(--border-width) solid var(--color-line);
		border-radius: var(--radius-panel);
	}

	.final h2 {
		margin: 0;
		font-size: var(--text-3xl);
		letter-spacing: var(--tracking-tighter);
		color: var(--color-ink-strong);
	}

	.final p {
		margin: 0 0 var(--space-3);
		color: var(--color-ink-muted);
		max-width: 36rem;
	}

	@media (max-width: 640px) {
		.hero {
			padding-top: var(--space-7);
		}

		.hero h1 {
			font-size: var(--text-display);
		}

		.section--indigo,
		.section--tint {
			padding: var(--space-4);
		}

		.faq__item {
			grid-template-columns: 1fr;
			gap: var(--space-2);
		}

		.plans__item {
			border-left: none;
			padding-left: 0;
			padding-right: 0;
		}
	}
</style>
