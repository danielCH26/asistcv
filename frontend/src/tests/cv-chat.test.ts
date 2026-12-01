import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';

vi.mock('$api/client', async (importOriginal) => {
	const actual = await importOriginal<typeof import('$api/client')>();
	return {
		apiClient: {
			...actual.apiClient,
			cvChatNext: vi.fn(),
			cvChatApply: vi.fn()
		}
	};
});

import { apiClient } from '$api/client';
import CvChat from '$components/CvChat.svelte';

const mockedNext = vi.mocked(apiClient.cvChatNext);
const mockedApply = vi.mocked(apiClient.cvChatApply);

const FIRST_TURN = {
	reply: 'Hola, te haré unas preguntas.',
	question: '¿En qué ciudad vives?',
	done: false,
	extracted: {} as Record<string, unknown>
};

const FINAL_TURN = {
	reply: 'Gracias.',
	question: '',
	done: true,
	extracted: {
		email: null,
		phone: null,
		location: 'Bogotá',
		summary: null,
		skills_add: ['Power BI'],
		experience_notes: []
	}
};

beforeEach(() => {
	vi.clearAllMocks();
});

describe('CvChat.svelte', () => {
	it('monta y muestra la primera pregunta del asistente', async () => {
		mockedNext.mockResolvedValueOnce(FIRST_TURN);
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(1));

		const payload = mockedNext.mock.calls[0][1];
		expect(payload.jd_text).toBe('');
		expect(payload.transcript).toEqual([]);
		expect(payload.locale).toBe('es');

		await waitFor(() =>
			expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy()
		);
	});

	it('envía la respuesta del usuario y acumula lo extraído hasta aplicar', async () => {
		mockedNext
			.mockResolvedValueOnce(FIRST_TURN)
			// El agente extrae la ciudad y cierra: apply debe llevar el parche completo.
			.mockResolvedValueOnce(FINAL_TURN);
		mockedApply.mockResolvedValueOnce({
			structured: {} as import('$api/types').CVStructuredData,
			applied: 2,
			skipped: 0
		});
		const doneListener = vi.fn();
		const { component } = render(CvChat, { cvId: 7, jdText: '', locale: 'es' });
		component.$on('done', doneListener);

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		const input = screen.getByLabelText(/tu respuesta/i) as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'Vivo en Bogotá y sé Power BI' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(2));
		// El transcript que viaja al backend lleva solo role/text.
		expect(mockedNext.mock.calls[1][1].transcript).toEqual([
			{ role: 'agent', text: 'Hola, te haré unas preguntas.' },
			{ role: 'agent', text: '¿En qué ciudad vives?' },
			{ role: 'user', text: 'Vivo en Bogotá y sé Power BI' }
		]);

		await waitFor(() => expect(mockedApply).toHaveBeenCalledTimes(1));
		expect(mockedApply.mock.calls[0][1].patch).toMatchObject({
			location: 'Bogotá',
			skills_add: ['Power BI']
		});
		expect(doneListener).toHaveBeenCalledWith(
			expect.objectContaining({ detail: { applied: 2 } })
		);
		await waitFor(() =>
			expect(screen.getByText(/actualizamos tu CV con 2 datos nuevos/)).toBeTruthy()
		);
		// Terminado: el formulario queda deshabilitado.
		expect((screen.getByLabelText(/tu respuesta/i) as HTMLInputElement).disabled).toBe(true);
	});

	it('el JD del contexto viaja en cada turno', async () => {
		mockedNext.mockResolvedValueOnce(FIRST_TURN);
		render(CvChat, { cvId: 7, jdText: 'Analista de datos con Power BI', locale: 'es' });

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(1));
		expect(mockedNext.mock.calls[0][1].jd_text).toBe('Analista de datos con Power BI');
	});

	it('error del backend muestra la alerta y no aplica nada', async () => {
		const { ApiError } = await import('$api/types');
		mockedNext.mockRejectedValueOnce(new ApiError('llm', 502, '', 'CHAT_LLM_ERROR'));
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		const alert = await screen.findByRole('alert');
		expect(alert.textContent).toMatch(/asistente no pudo responder/i);
		expect(mockedApply).not.toHaveBeenCalled();
	});

	it('omitir cierra sin llamar a apply', async () => {
		mockedNext.mockResolvedValueOnce(FIRST_TURN);
		const closeListener = vi.fn();
		const { component } = render(CvChat, { cvId: 7, jdText: '', locale: 'es' });
		component.$on('close', closeListener);

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		await fireEvent.click(screen.getByRole('button', { name: /adaptar sin completar/i }));

		expect(closeListener).toHaveBeenCalledTimes(1);
		expect(mockedApply).not.toHaveBeenCalled();
	});
});
