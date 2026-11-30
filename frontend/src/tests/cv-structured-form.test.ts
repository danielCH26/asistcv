import { fireEvent, render, screen } from '@testing-library/svelte';
import { describe, expect, it } from 'vitest';
import CvStructuredForm from '$lib/components/CvStructuredForm.svelte';
import type { CVStructuredData } from '$lib/api/types';

const INITIAL = {
	full_name: 'Ana Torres',
	email: 'ana@example.com',
	phone: '+57 300 123 4567',
	location: 'Bogota',
	skills: ['Python', 'FastAPI'],
	experience: [
		{
			title: 'Senior Backend Engineer',
			company: 'Nubank',
			dates: '2021 - presente',
			description: 'Liderando un equipo de 6 ingenieros\nReduciendo la latencia p95 un 38%'
		}
	],
	education: [{ title: 'Ingenieria de Software', institution: 'UNAL', dates: '2015 - 2019' }],
	languages: ['Espanol']
};

describe('CvStructuredForm', () => {
	it('muestra los bullets de la experiencia en el editor', () => {
		render(CvStructuredForm, { initial: INITIAL });

		const textareas = screen.getAllByRole('textbox') as HTMLTextAreaElement[];
		const experience = textareas.find((t) => t.value.includes('Senior Backend Engineer'));

		expect(experience).toBeTruthy();
		expect(experience?.value).toContain('Liderando un equipo de 6 ingenieros');
		expect(experience?.value).toContain('Reduciendo la latencia p95 un 38%');
	});

	it('no pierde los bullets ni las fechas al guardar', async () => {
		const { component } = render(CvStructuredForm, { initial: INITIAL });

		const submitted: CVStructuredData[] = [];
		component.$on('submit', (event) => {
			submitted.push(event.detail);
		});

		await fireEvent.click(screen.getByRole('button', { name: /guardar cv/i }));

		const payload = submitted[0];
		const experience = payload?.experience as Record<string, unknown>[];
		expect(experience).toHaveLength(1);
		expect(experience[0].title).toBe('Senior Backend Engineer');
		expect(experience[0].company).toBe('Nubank');
		expect(experience[0].dates).toBe('2021 - presente');
		expect(experience[0].description).toBe(
			'Liderando un equipo de 6 ingenieros\nReduciendo la latencia p95 un 38%'
		);

		const education = payload?.education as Record<string, unknown>[];
		expect(education[0].title).toBe('Ingenieria de Software');
		expect(education[0].institution).toBe('UNAL');
		expect(education[0].dates).toBe('2015 - 2019');
	});

	it('acepta el formato legacy (años) sin romperlo', async () => {
		const { component } = render(CvStructuredForm, {
			initial: {
				...INITIAL,
				experience: [{ title: 'Dev', company: 'Acme', years: '5' }]
			}
		});

		const submitted: CVStructuredData[] = [];
		component.$on('submit', (event) => {
			submitted.push(event.detail);
		});

		await fireEvent.click(screen.getByRole('button', { name: /guardar cv/i }));

		const payload = submitted[0];
		const experience = payload?.experience as Record<string, unknown>[];
		expect(experience[0].title).toBe('Dev');
		expect(experience[0].dates).toBe('5');
	});
});
