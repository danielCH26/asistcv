import { cleanup } from '@testing-library/svelte';
import { afterEach } from 'vitest';
import { setupI18n } from '$i18n/index';

// jsdom no implementa matchMedia: sin este stub, cualquier componente que
// lea la preferencia de "movimiento reducido" revienta con
// "window.matchMedia is not a function" en el onMount.
if (typeof window.matchMedia !== 'function') {
	window.matchMedia = ((query: string) => ({
		matches: false,
		media: query,
		onchange: null,
		addListener: () => {},
		removeListener: () => {},
		addEventListener: () => {},
		removeEventListener: () => {},
		dispatchEvent: () => false
	})) as unknown as typeof window.matchMedia;
}

// jsdom reporta navigator.language 'en-US': fijamos el catálogo canónico
// (es) antes de inicializar svelte-i18n (detectInitial lee localStorage).
localStorage.setItem('asistcv.locale', 'es');
setupI18n();

afterEach(() => {
	cleanup();
	localStorage.clear();
	sessionStorage.clear();
});
