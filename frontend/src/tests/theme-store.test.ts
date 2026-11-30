import { get } from 'svelte/store';
import { beforeEach, describe, expect, it } from 'vitest';

import {
	applyThemeToDocument,
	effectiveTheme,
	loadInitialPreference,
	themeStore
} from '$stores/theme';

/**
 * El interruptor de tema no agrega una paleta nueva: decide qué material se
 * aplica y en cuál de las dos superficies. Estos tests fijan ese contrato,
 * porque un error acá se ve como "la app cambió de color sola" y nadie sabe
 * de dónde salió.
 */
describe('effectiveTheme — el material que se está viendo', () => {
	it('sin preferencia, la portada es clara y la app es oscura', () => {
		expect(effectiveTheme(null, 'marketing')).toBe('light');
		expect(effectiveTheme(null, 'app')).toBe('dark');
	});

	it('con preferencia explícita, las dos superficies usan el material elegido', () => {
		expect(effectiveTheme('dark', 'marketing')).toBe('dark');
		expect(effectiveTheme('dark', 'app')).toBe('dark');
		expect(effectiveTheme('light', 'marketing')).toBe('light');
		expect(effectiveTheme('light', 'app')).toBe('light');
	});
});

describe('applyThemeToDocument — el atributo en <html>', () => {
	it('sin preferencia NO escribe el atributo (la app sigue oscura por defecto)', () => {
		document.documentElement.setAttribute('data-theme', 'dark');
		applyThemeToDocument(null);
		expect(document.documentElement.hasAttribute('data-theme')).toBe(false);
	});

	it('con preferencia escribe el atributo', () => {
		applyThemeToDocument('dark');
		expect(document.documentElement.getAttribute('data-theme')).toBe('dark');

		applyThemeToDocument('light');
		expect(document.documentElement.getAttribute('data-theme')).toBe('light');
	});
});

describe('loadInitialPreference — lo que quedó guardado', () => {
	it('lee la preferencia guardada', () => {
		localStorage.setItem('asistcv.theme', 'dark');
		expect(loadInitialPreference()).toBe('dark');
	});

	it('un valor basura se lee como "sin preferencia", no como un tema', () => {
		localStorage.setItem('asistcv.theme', 'basura');
		expect(loadInitialPreference()).toBe(null);
	});

	it('sin nada guardado no hay preferencia', () => {
		expect(loadInitialPreference()).toBe(null);
	});
});

describe('themeStore — el interruptor', () => {
	beforeEach(() => {
		themeStore.set(null);
	});

	it('en la portada, el interruptor pasa a oscuro', () => {
		themeStore.toggle('marketing');
		expect(get(themeStore)).toBe('dark');
		expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
	});

	it('en la app, el interruptor pasa a claro (allí el material por defecto es el oscuro)', () => {
		themeStore.toggle('app');
		expect(get(themeStore)).toBe('light');
		expect(document.documentElement.getAttribute('data-theme')).toBe('light');
	});

	it('el interruptor SIEMPRE deja una elección explícita', () => {
		// Si volviera a "sin preferencia", el botón parecería no hacer nada:
		// en la app, volver al valor por defecto dejaría la app oscura otra vez.
		themeStore.toggle('app');
		expect(get(themeStore)).not.toBe(null);
	});

	it('la preferencia se recuerda entre sesiones', () => {
		themeStore.set('dark');
		expect(localStorage.getItem('asistcv.theme')).toBe('dark');
	});

	it('sin preferencia no queda nada guardado', () => {
		themeStore.set(null);
		expect(localStorage.getItem('asistcv.theme')).toBe(null);
	});
});
