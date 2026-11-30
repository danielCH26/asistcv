import { describe, expect, it } from 'vitest';
import type { Plan } from '$api/types';
import { currencyLabel, formatPlanAmount, formatPlanPrice, planPrice } from './plan-price';

function plan(overrides: Partial<Plan>): Plan {
	return {
		plan_id: 'job_seeker_monthly',
		name: 'Job Seeker Monthly',
		tier: 'job_seeker_monthly',
		price_cop: 29_000,
		price_cents: 900,
		currency: 'cop',
		interval: 'month',
		features: [],
		limits: {},
		...overrides
	};
}

describe('planPrice', () => {
	it('devuelve el precio en pesos cuando el plan está en COP', () => {
		expect(planPrice(plan({}))).toEqual({ amount: 29_000, currency: 'COP' });
	});

	it('devuelve el precio en dólares cuando el plan está en USD', () => {
		expect(planPrice(plan({ currency: 'usd' }))).toEqual({ amount: 9, currency: 'USD' });
	});

	it('no inventa un precio: sin el de la moneda del plan no hay precio', () => {
		expect(planPrice(plan({ price_cop: undefined }))).toBeNull();
		expect(planPrice(plan({ currency: 'usd', price_cents: undefined }))).toBeNull();
	});
});

describe('formatPlanPrice', () => {
	it('escribe los pesos como pesos colombianos', () => {
		expect(formatPlanPrice(29_000, 'COP', 'es')).toMatch(/29\.000/);
	});

	it('en inglés el peso lleva el código de la moneda', () => {
		expect(formatPlanPrice(29_000, 'COP', 'en')).toMatch(/COP/);
	});

	it('los dólares salen como moneda extranjera', () => {
		expect(formatPlanPrice(9, 'USD', 'es')).toMatch(/9/);
	});

	it('en español el peso lleva el código: "$" a secas no dice de qué moneda es', () => {
		// El signo del peso colombiano es el mismo del dólar. Una cifra sin
		// código ("$ 29.000") se puede leer como dólares, y el sitio hoy cobra
		// en pesos pero mañana puede cobrar en dólares.
		expect(formatPlanPrice(29_000, 'COP', 'es')).toMatch(/29\.000\s*COP/);
	});

	it('el dólar no repite el código: "US$" ya dice que es dólar', () => {
		expect(formatPlanPrice(9, 'USD', 'es')).not.toMatch(/USD/);
	});
});

describe('currencyLabel', () => {
	it('en español pide el código solo para el peso', () => {
		expect(currencyLabel('COP', 'es')).toBe('COP');
		expect(currencyLabel('USD', 'es')).toBe('');
	});

	it('en inglés no pide código: la cifra ya lo lleva', () => {
		expect(currencyLabel('COP', 'en')).toBe('');
		expect(currencyLabel('USD', 'en')).toBe('');
	});
});

describe('formatPlanAmount', () => {
	it('es la cifra sin el código, para poder pintarlo aparte', () => {
		expect(formatPlanAmount(29_000, 'COP', 'es')).not.toMatch(/COP/);
		expect(formatPlanAmount(29_000, 'COP', 'es')).toMatch(/29\.000/);
	});
});
