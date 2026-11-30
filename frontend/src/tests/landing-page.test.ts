import { render, screen, within } from '@testing-library/svelte';
import { describe, expect, it, vi } from 'vitest';

// La portada pide el catálogo de planes para mostrar los precios en COP. Sin
// catálogo la sección de planes se oculta (un cero sería un precio mentiroso).
vi.mock('$api/client', () => ({
	apiClient: {
		plans: vi.fn().mockResolvedValue([])
	}
}));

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

	it('las ilustraciones son decorativas: el texto vive en el HTML', () => {
		const { container } = render(Landing);
		const art = container.querySelector('.people__art svg');
		expect(art?.getAttribute('aria-hidden')).toBe('true');
	});
});
