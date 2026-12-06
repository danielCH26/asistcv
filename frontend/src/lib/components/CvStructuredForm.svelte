<script lang="ts">
	import { _ } from 'svelte-i18n';
	import { createEventDispatcher } from 'svelte';
	import type { CVStructuredData } from '$api/types';

	/**
	 * Editor estructurado de CV. Emite `submit` con el payload
	 * listo para `POST /v1/cvs/structured` o `PATCH /v1/cvs/{id}`.
	 */

	export let initial: CVStructuredData | null = null;
	export let disabled = false;

	const dispatch = createEventDispatcher<{ submit: CVStructuredData }>();

	let fullName = initial?.full_name ?? '';
	let email = initial?.email ?? '';
	let phone = initial?.phone ?? '';
	let location = initial?.location ?? '';
	let skillsText = (initial?.skills ?? []).join(', ');
	/** PERFIL PROFESIONAL: el párrafo bajo la línea de contacto. */
	let summary = initial?.summary ?? '';

	/** Idiomas: "Inglés: Avanzado, Español: Nativo". Cada entrada puede
	 * venir como string plano o como {name, level} del extractor. */
	let languagesText = (initial?.languages ?? [])
		.map((item: unknown) => {
			if (typeof item === 'string') return item;
			const entry = item as { name?: string; level?: string };
			return [entry.name, entry.level].filter(Boolean).join(': ');
		})
		.filter(Boolean)
		.join(', ');

	/** Enlaces: "GitHub: https://github.com/x, Portafolio: https://y". */
	let linksText = (initial?.links ?? [])
		.map((item: unknown) => {
			const entry = item as { label?: string; url?: string };
			return [entry.label, entry.url].filter(Boolean).join(': ');
		})
		.filter(Boolean)
		.join(', ');

	function parseLanguages(text: string): Array<string | { name: string; level: string }> {
		return text
			.split(',')
			.map((part) => part.trim())
			.filter((part) => part !== '')
			.map((part) => {
				const [name, level] = part.split(':').map((piece) => piece.trim());
				if (!name) return null;
				return level ? { name, level } : name;
			})
			.filter((item): item is string | { name: string; level: string } => item !== null);
	}

	function parseLinks(text: string): { label: string; url: string }[] {
		return text
			.split(',')
			.map((part) => part.trim())
			.filter((part) => part !== '')
			.map((part) => {
				// El URL lleva dos puntos ("https://"): se separa por el
				// PRIMER dos puntos, no por todos.
				const separator = part.indexOf(':');
				if (separator === -1) return { label: part, url: '' };
				return {
					label: part.slice(0, separator).trim(),
					url: part.slice(separator + 1).trim()
				};
			})
			.filter((link) => link.label !== '' && link.url !== '');
	}

	/**
	 * Experiencia: una entrada por bloque, separadas por una línea en
	 * blanco. La primera línea es "Puesto | Empresa | Fechas"; las
	 * líneas siguientes son los bullets de esa entrada.
	 *
	 * El bloque con líneas en blanco preserva los bullets: el editor
	 * guarda lo que el usuario ve, y abrir + guardar un CV subido no
	 * puede borrar la experiencia que el extractor encontró.
	 */
	let experienceText = (initial?.experience ?? [])
		.map((entry) => {
			const head = [entry.title, entry.company, entry.dates ?? entry.years]
				.filter(Boolean)
				.join(' | ');
			const description =
				typeof entry.description === 'string' ? entry.description.trim() : '';
			return description ? `${head}\n${description}` : head;
		})
		.join('\n\n');

	/** Educación: una entrada por línea — "Título | Institución | Fechas". */
	let educationText = (initial?.education ?? [])
		.map((entry) =>
			[entry.title ?? entry.degree, entry.institution ?? entry.company, entry.dates ?? entry.year]
				.filter(Boolean)
				.join(' | ')
		)
		.join('\n');

	function parseExperience(text: string): Record<string, unknown>[] {
		return text
			.split(/\n\s*\n/)
			.map((block) => block.trim())
			.filter((block) => block !== '')
			.map((block) => {
				const [head, ...rest] = block.split('\n');
				const parts = head.split('|').map((part) => part.trim());
				const entry: Record<string, unknown> = {};
				if (parts[0]) entry.title = parts[0];
				if (parts[1]) entry.company = parts[1];
				if (parts[2]) entry.dates = parts[2];
				const description = rest.join('\n').trim();
				if (description) entry.description = description;
				return entry;
			});
	}

	function parseEducation(text: string): Record<string, unknown>[] {
		return text
			.split('\n')
			.map((line) => line.trim())
			.filter((line) => line !== '')
			.map((line) => {
				const parts = line.split('|').map((part) => part.trim());
				const entry: Record<string, unknown> = {};
				if (parts[0]) entry.title = parts[0];
				if (parts[1]) entry.institution = parts[1];
				if (parts[2]) entry.dates = parts[2];
				return entry;
			});
	}

	function handleSubmit() {
		dispatch('submit', {
			full_name: fullName.trim() || 'CV',
			email: email.trim() || null,
			phone: phone.trim() || null,
			location: location.trim() || null,
			summary: summary.trim() || null,
			experience: parseExperience(experienceText ?? ''),
			education: parseEducation(educationText ?? ''),
			skills: skillsText
				.split(',')
				.map((s) => s.trim())
				.filter((s) => s !== ''),
			languages: parseLanguages(languagesText ?? ''),
			links: parseLinks(linksText ?? '')
		});
	}
</script>

<form class="cv-form" on:submit|preventDefault={handleSubmit}>
	<label>
		{$_('cv.form.fullName')}
		<input type="text" bind:value={fullName} required />
	</label>

	<div class="cv-form__row">
		<label>
			{$_('cv.form.email')}
			<input type="email" bind:value={email} />
		</label>
		<label>
			{$_('cv.form.phone')}
			<input type="tel" bind:value={phone} />
		</label>
	</div>

	<label>
		{$_('cv.form.location')}
		<input type="text" bind:value={location} />
	</label>

	<label>
		{$_('cv.form.summary')}
		<small>{$_('cv.form.summaryHint')}</small>
		<textarea rows="3" bind:value={summary} />
	</label>

	<label>
		{$_('cv.form.skills')}
		<small>{$_('cv.form.skillsHint')}</small>
		<textarea rows="2" bind:value={skillsText} />
	</label>

	<label>
		{$_('cv.form.languages')}
		<small>{$_('cv.form.languagesHint')}</small>
		<input type="text" bind:value={languagesText} />
	</label>

	<label>
		{$_('cv.form.links')}
		<small>{$_('cv.form.linksHint')}</small>
		<input type="text" bind:value={linksText} />
	</label>

	<label>
		{$_('cv.form.experience')}
		<small>{$_('cv.form.experienceHint')}</small>
		<textarea rows="4" bind:value={experienceText} />
	</label>

	<label>
		{$_('cv.form.education')}
		<small>{$_('cv.form.educationHint')}</small>
		<textarea rows="3" bind:value={educationText} />
	</label>

	<button type="submit" disabled={disabled}>
		{disabled ? $_('cv.form.saving') : $_('cv.form.save')}
	</button>
</form>

<style>
	.cv-form {
		display: flex;
		flex-direction: column;
		gap: var(--space-4);
	}

	.cv-form label {
		display: flex;
		flex-direction: column;
		gap: var(--space-1);
		font-size: var(--text-sm);
		color: var(--color-ink);
	}

	.cv-form small {
		color: var(--color-ink-muted);
	}

	.cv-form input,
	.cv-form textarea {
		padding: var(--space-2) var(--space-3);
		border: 1px solid var(--color-line);
		border-radius: var(--radius-control);
		background: var(--clay-fill);
		color: var(--color-ink-strong);
		font-family: inherit;
		resize: vertical;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	.cv-form input:focus-visible,
	.cv-form textarea:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	.cv-form__row {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: var(--space-4);
	}

	button[type='submit'] {
		align-self: flex-start;
		padding: var(--space-2) var(--space-5);
		border: none;
		border-radius: var(--radius-card);
		background: var(--color-action);
		color: var(--color-on-action);
		font-weight: 600;
		cursor: pointer;
		box-shadow: var(--clay-raised);
		transition: box-shadow var(--duration-fast) var(--ease-standard);
	}

	button[type='submit']:hover:not(:disabled) {
		box-shadow: var(--clay-lifted);
	}

	button[type='submit']:focus-visible {
		box-shadow: var(--clay-focus-ring), var(--clay-raised);
		outline: none;
	}

	button[type='submit']:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	@media (max-width: 640px) {
		.cv-form__row {
			grid-template-columns: 1fr;
		}
	}
</style>
