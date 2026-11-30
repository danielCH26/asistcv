import { writable, type Writable } from 'svelte/store';

/**
 * Tema de eptus: la persona elige el material, y la eleccion se recuerda.
 *
 * Hay TRES estados, no dos, porque las dos superficies arrancan en materiales
 * distintos y ninguna de las dos tiene por qué ser la defecto:
 *
 *   · `null`   — sin preferencia: la PORTADA es clara (editorial) y la APP es
 *                oscura (instrumentada). Es el estado en el que vive todo el
 *                mundo hasta que decide lo contrario, y el que preserva el
 *                producto tal como estaba: la app nunca cambia sola.
 *   · `light`  — el material claro en las dos superficies.
 *   · `dark`   — el material oscuro en las dos superficies.
 *
 * El atributo `data-theme` va en `<html>` (no en el contenedor) para que los
 * tokens alcancen también al `background` de `body` y no se vea un halo claro
 * alrededor de la página oscura.
 *
 * La paleta no se duplica: el material oscuro es el MISMO bloque de tokens
 * que usa la app (ver `app.css`). Cambiar de tema cambia qué bloque se
 * aplica, no qué colores hay.
 */
export type Theme = 'light' | 'dark';

/** `null` = sin preferencia: cada superficie usa su material por defecto. */
export type ThemePreference = Theme | null;

/** Qué superficie está mirando la persona: define el material por defecto. */
export type ThemeSurface = 'marketing' | 'app';

const STORAGE_KEY = 'asistcv.theme';

export function loadInitialPreference(): ThemePreference {
	if (typeof localStorage === 'undefined') return null;
	const stored = localStorage.getItem(STORAGE_KEY);
	return stored === 'light' || stored === 'dark' ? stored : null;
}

export function applyThemeToDocument(value: ThemePreference): void {
	if (typeof document === 'undefined') return;
	if (value === null) {
		// Sin preferencia NO se pone el atributo: es lo que hace que la app
		// siga oscura por defecto. Quitarlo es distinto de poner "light".
		document.documentElement.removeAttribute('data-theme');
		return;
	}
	document.documentElement.setAttribute('data-theme', value);
}

/**
 * El material que se está viendo ahora mismo en una superficie.
 *
 * Sin preferencia, la portada es clara y la app es oscura. Con preferencia,
 * las dos son lo que la persona eligió.
 */
export function effectiveTheme(preference: ThemePreference, surface: ThemeSurface): Theme {
	if (preference !== null) return preference;
	return surface === 'app' ? 'dark' : 'light';
}

function createThemeStore() {
	const store: Writable<ThemePreference> = writable(loadInitialPreference());

	// El suscriptor corre al suscribirse: aplica la preferencia guardada al
	// cargar y persiste cada cambio. Sin esto habría que acordarse de llamar
	// a `applyTheme` en cada lado que cambia el valor.
	store.subscribe((value) => {
		applyThemeToDocument(value);
		if (typeof localStorage !== 'undefined') {
			if (value === null) localStorage.removeItem(STORAGE_KEY);
			else localStorage.setItem(STORAGE_KEY, value);
		}
	});

	return {
		subscribe: store.subscribe,
		set(value: ThemePreference) {
			store.set(value);
		},
		/**
		 * Pasa al material contrario al que se está viendo en esta superficie.
		 *
		 * El interruptor siempre deja una elección EXPLÍCITA: si la app está
		 * oscura por defecto y la persona aprieta el botón, queda en "claro"
		 * (guardado), no en "sin preferencia" — que la volvería a oscura y
		 * haría que el botón pareciera no hacer nada.
		 */
		toggle(surface: ThemeSurface) {
			store.update((value) =>
				effectiveTheme(value, surface) === 'dark' ? 'light' : 'dark'
			);
		}
	};
}

export const themeStore = createThemeStore();
