import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, it } from 'vitest';

import ThemeToggle from '$lib/components/ThemeToggle.svelte';
import { themeStore } from '$stores/theme';

/**
 * El interruptor dice la ACCIÓN, no el estado, y la acción depende de la
 * superficie: en la portada se parte de claro y en la app de oscuro.
 */
describe('ThemeToggle', () => {
	beforeEach(() => {
		themeStore.set(null);
	});

	it('en la portada anuncia el paso a tema oscuro', () => {
		render(ThemeToggle, { surface: 'marketing' });
		expect(screen.getByRole('button', { name: /tema oscuro/i })).toBeTruthy();
	});

	it('en la app anuncia el paso a tema claro', () => {
		render(ThemeToggle, { surface: 'app' });
		expect(screen.getByRole('button', { name: /tema claro/i })).toBeTruthy();
	});

	it('al apretarlo en la portada, la página queda en tema oscuro', async () => {
		render(ThemeToggle, { surface: 'marketing' });
		await fireEvent.click(screen.getByRole('button'));
		expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
	});

	it('al apretarlo en la app, la página queda en tema claro', async () => {
		render(ThemeToggle, { surface: 'app' });
		await fireEvent.click(screen.getByRole('button'));
		expect(document.documentElement.getAttribute('data-theme')).toBe('light');
	});
});
