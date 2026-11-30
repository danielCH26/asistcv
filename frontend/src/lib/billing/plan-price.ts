/**
 * El precio de un plan, en la moneda en que se cobra.
 *
 * El catálogo (`GET /v1/billing/plans`) trae los dos precios —pesos
 * colombianos y centavos de dólar— y un campo `currency` que dice cuál de
 * los dos es el vivo: el que cobra la pasarela y el que ve el usuario.
 *
 * La UI nunca inventa una cifra: si el precio de la moneda del plan no
 * viene, no hay precio que mostrar y el plan no se pinta. Así la pantalla
 * y el cobro nunca pueden discrepar.
 */
import type { Plan } from '$api/types';

export interface PlanPrice {
	/** El monto en la unidad mayor de la moneda (29.000 pesos, 9 dólares). */
	amount: number;
	/** Código ISO de la moneda (ISO 4217). */
	currency: string;
}

/** El precio del plan en la moneda que se cobra, o `null` si el catálogo no lo trae. */
export function planPrice(plan: Plan): PlanPrice | null {
	const currency = (plan.currency || 'cop').toLowerCase();
	if (currency === 'usd') {
		if (typeof plan.price_cents !== 'number') return null;
		return { amount: plan.price_cents / 100, currency: 'USD' };
	}
	if (typeof plan.price_cop !== 'number') return null;
	return { amount: plan.price_cop, currency: 'COP' };
}

/**
 * La cifra como la ve el usuario.
 *
 * `es-CO` escribe los pesos como "$ 29.000" (la convención colombiana) y
 * los dólares como "US$ 9" (moneda extranjera). En inglés el peso lleva el
 * código ("COP 29,000") para que no se confunda con otro dólar.
 *
 * El locale puede llegar nulo (el store de i18n lo expone así hasta que
 * resuelve): en ese caso se usa el formato colombiano, que es el del producto.
 */
export function formatPlanAmount(amount: number, currency: string, locale?: string | null): string {
	const code = currency.toUpperCase();
	const isCop = code === 'COP';
	const en = locale === 'en';
	return new Intl.NumberFormat(en ? 'en-US' : 'es-CO', {
		style: 'currency',
		currency: code,
		currencyDisplay: en ? 'code' : 'symbol',
		minimumFractionDigits: isCop ? 0 : amount % 1 === 0 ? 0 : 2,
		maximumFractionDigits: isCop ? 0 : 2
	}).format(amount);
}

/**
 * El código de la moneda que hay que poner al lado de la cifra, o cadena
 * vacía cuando el símbolo ya la identifica.
 *
 * El peso colombiano sale como "$", el mismo signo de un dólar: sin el
 * código, "29.000" no dice de qué moneda es, y un sitio que hoy cobra en
 * pesos puede cobrar en dólares mañana. El dólar sí sale como "US$", que ya
 * se identifica solo.
 *
 * En inglés la cifra ya va con el código ("COP 29,000"), así que aquí no se
 * repite.
 */
export function currencyLabel(currency: string, locale?: string | null): string {
	if (locale === 'en') return '';
	return currency.toUpperCase() === 'COP' ? 'COP' : '';
}

/**
 * La cifra completa, con la moneda salida: "$ 29.000 COP".
 *
 * Es la versión de una sola pieza, para los lugares donde la cifra y su
 * moneda van juntas. Cuando la UI quiere pintar el código aparte (para que
 * no compita con el tamaño de la cifra), usa `formatPlanAmount` +
 * `currencyLabel`.
 */
export function formatPlanPrice(amount: number, currency: string, locale?: string | null): string {
	const formatted = formatPlanAmount(amount, currency, locale);
	const label = currencyLabel(currency, locale);
	return label ? `${formatted} ${label}` : formatted;
}
