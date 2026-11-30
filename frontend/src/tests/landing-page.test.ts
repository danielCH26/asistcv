import { render, screen, waitFor, within } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';
import type { Plan } from '$api/types';

// La portada pide el catálogo de planes para mostrar los precios en la moneda
// en que se cobra (hoy, pesos colombianos).
// Sin catálogo la sección de planes se oculta (un cero sería un precio mentiroso).
vi.mock('$api/client', () => ({
	apiClient: {
		plans: vi.fn().mockResolvedValue([])
	}
}));

import { apiClient } from '$api/client';
import Landing from '$lib/components/Landing.svelte';

describe('portada — la marca y las personas', () => {
	it('el hero muestra la marca animada', () => {
		const { container } = render(Landing);
		expect(container.querySelector('.logo--animated')).toBeTruthy();
	});

	it('la marca animada conserva la geometría de la marca', () => {
		const { container } = render(Landing);
		const piece = container.querySelector('.logo__piece');
		const frame = container.querySelector('.logo__frame');
		expect(piece?.getAttribute('r')).toBe('5.2');
		expect(frame?.getAttribute('d')).toBe(
			'M21.5 3.5 H3.5 V28.5 H28.5 V10.5 A7 7 0 0 0 21.5 3.5 Z'
		);
	});

	it('la sección de personas trae los tres momentos', () => {
		render(Landing);

		const section = document.querySelector('.people');
		expect(section).toBeTruthy();

		const items = within(section as HTMLElement).getAllByRole('listitem');
		expect(items).toHaveLength(3);
	});

	it('la sección de personas explica el producto, no inventa testimonios', () => {
		render(Landing);

		const section = document.querySelector('.people') as HTMLElement;
		const text = section.textContent ?? '';

		expect(text).toContain('Antes de la entrevista');
		// Sin comillas ni comillas latinas: eptus no vende testimonios que
		// nadie firmó. (Comillas rectas, tipográficas y latinas.)
		expect(text).not.toMatch(/[""«»]/u);
	});

	it('las fotos tienen alt propio y se cargan diferidas', () => {
		const { container } = render(Landing);

		const photos = Array.from(container.querySelectorAll('.people__art img'));
		expect(photos).toHaveLength(3);
		for (const photo of photos) {
			expect(photo.getAttribute('alt')).toBeTruthy();
			expect(photo.getAttribute('loading')).toBe('lazy');
			expect(photo.getAttribute('src')).toMatch(/^\/people\//);
		}
	});

	it('la sección de planes existe siempre: el ancla #planes lleva a alguna parte', () => {
		// El catálogo devuelve [] en este test, igual que cuando la API no
		// responde. La sección no puede desaparecer, porque el CTA "Ver
		// planes" y el pie apuntan a #planes.
		render(Landing);

		const planes = document.querySelector('#planes');
		expect(planes).toBeTruthy();
		expect(planes?.textContent).toContain('Planes');
	});

	it('sin catálogo, la sección de planes lo dice en vez de fingir un precio', () => {
		render(Landing);

		const planes = document.querySelector('#planes') as HTMLElement;
		expect(planes.querySelector('.plans')).toBeFalsy();
		expect(planes.textContent).toContain('No pudimos cargar los precios');
	});

	it('con catálogo, la cifra se muestra en la moneda en que se cobra', async () => {
		// El catálogo trae el precio en COP (lo que cobra Wompi) y el de USD,
		// y `currency` dice cuál manda. La portada muestra ese.
		const plan: Plan = {
			plan_id: 'job_seeker_monthly',
			name: 'Job Seeker Monthly',
			tier: 'job_seeker_monthly',
			price_cop: 29_000,
			price_cents: 900,
			currency: 'cop',
			interval: 'month',
			features: [],
			limits: {}
		};
		vi.mocked(apiClient.plans).mockResolvedValueOnce([plan]);

		render(Landing);

		const planes = await waitFor(() => {
			const section = document.querySelector('#planes .plans');
			expect(section).toBeTruthy();
			return section as HTMLElement;
		});

		// 29.000 pesos, no 900 centavos ni "US$ 9".
		expect(planes.textContent).toMatch(/29\.000/);
		expect(planes.textContent).not.toMatch(/US\$/);
		// Y la moneda dice: el "$" a secas se puede leer como un dólar.
		expect(planes.textContent).toMatch(/COP/);
	});

	it('si el catálogo pasa a dólares, la portada muestra dólares', async () => {
		const plan: Plan = {
			plan_id: 'job_seeker_monthly',
			name: 'Job Seeker Monthly',
			tier: 'job_seeker_monthly',
			price_cop: 29_000,
			price_cents: 900,
			currency: 'usd',
			interval: 'month',
			features: [],
			limits: {}
		};
		vi.mocked(apiClient.plans).mockResolvedValueOnce([plan]);

		render(Landing);

		const planes = await waitFor(() => {
			const section = document.querySelector('#planes .plans');
			expect(section).toBeTruthy();
			return section as HTMLElement;
		});

		expect(planes.textContent).toMatch(/US\$\s*9/);
		expect(planes.textContent).not.toMatch(/29\.000/);
	});

	it('el hero muestra la problemática en rotación', () => {
		const { container } = render(Landing);

		const phrase = container.querySelector('.problem__phrase');
		expect(phrase?.textContent?.trim()).toBe('40 postulaciones y ninguna certeza.');
	});

	it('la rotación tiene una versión fija para lectores de pantalla', () => {
		const { container } = render(Landing);

		const staticCopy = container.querySelector('.problem__sr');
		expect(staticCopy?.textContent).toContain('El problema');
		// La frase giratoria es decorativa: no se anuncia en cada cambio.
		expect(container.querySelector('.problem__text')?.getAttribute('aria-hidden')).toBe('true');
	});

	it('el titular entra palabra por palabra', () => {
		const { container } = render(Landing);

		const words = container.querySelectorAll('h1 .h1__word');
		expect(words.length).toBeGreaterThan(3);
	});

	it('las secciones se diferencian por material', () => {
		const { container } = render(Landing);

		expect(container.querySelector('.section--indigo')).toBeTruthy();
		expect(container.querySelector('.section--tint')).toBeTruthy();
	});

	it('cada paso tiene su ilustración', () => {
		const { container } = render(Landing);

		const arts = container.querySelectorAll('.steps__art svg');
		expect(arts).toHaveLength(3);
	});

	it('cada tarjeta de qué te da tiene su icono', () => {
		const { container } = render(Landing);

		const icons = container.querySelectorAll('.features__icon svg');
		expect(icons).toHaveLength(4);
	});

	it('las ilustraciones y los iconos son decorativos', () => {
		const { container } = render(Landing);

		// El texto de al lado ya explica cada paso y cada tarjeta: los dibujos
		// no pueden repetirlo en el árbol de accesibilidad.
		const drawings = container.querySelectorAll('.steps__art svg, .features__icon svg');
		expect(drawings.length).toBe(7);
		for (const drawing of drawings) {
			expect(drawing.getAttribute('aria-hidden')).toBe('true');
		}
	});
});
