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

const SECOND_TURN = {
	reply: 'Entendido.',
	question: '¿Cuál es tu correo?',
	done: false,
	// El agente extrae lo que el usuario acaba de decir.
	extracted: {
		email: null,
		phone: null,
		location: 'Bogotá',
		summary: null,
		skills_add: ['Power BI'],
		experience_notes: []
	}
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

const THIRD_TURN = {
	reply: 'Listo, ya tengo todo.',
	question: '',
	done: true,
	extracted: {
		email: null,
		phone: null,
		location: null,
		summary: null,
		skills_add: [],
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
		const errorListener = vi.fn();
		const { component } = render(CvChat, { cvId: 7, jdText: '', locale: 'es' });
		component.$on('error', errorListener);

		const alert = await screen.findByRole('alert');
		expect(alert.textContent).toMatch(/asistente no pudo responder/i);
		expect(mockedApply).not.toHaveBeenCalled();
		// El padre se entera del fallo: es lo que habilita la salida
		// "continuar sin completar" en la página de adaptación.
		await waitFor(() => expect(errorListener).toHaveBeenCalledTimes(1));
	});

	it('el chat es obligatorio: no ofrece salida antes de terminar', async () => {
		mockedNext.mockResolvedValueOnce(FIRST_TURN);
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		// Sin botón de salto: antes de adaptar hay que pasar por aquí.
		expect(screen.queryByRole('button', { name: /adaptar sin completar/i })).toBeNull();
		expect(screen.queryByRole('button', { name: /omitir|continuar/i })).toBeNull();
		expect(mockedApply).not.toHaveBeenCalled();
	});

	it('el reintento vuelve a pedir el turno al asistente', async () => {
		const { ApiError } = await import('$api/types');
		mockedNext
			.mockRejectedValueOnce(new ApiError('llm', 502, '', 'CHAT_LLM_ERROR'))
			.mockResolvedValueOnce(FIRST_TURN);
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		const retry = await screen.findByRole('button', { name: /reintentar/i });
		await fireEvent.click(retry);

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(2));
		await waitFor(() =>
			expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy()
		);
	});

	it('envía lo ya extraído para que el asistente no pregunte otra vez', async () => {
		mockedNext
			.mockResolvedValueOnce(FIRST_TURN)
			.mockResolvedValueOnce(SECOND_TURN)
			.mockResolvedValueOnce(THIRD_TURN);
		mockedApply.mockResolvedValueOnce({
			structured: {} as import('$api/types').CVStructuredData,
			applied: 2,
			skipped: 0
		});
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		const input = screen.getByLabelText(/tu respuesta/i) as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'Vivo en Bogotá' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		// Turno 2: el agente extrae la ciudad y pregunta lo siguiente.
		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(2));
		await waitFor(() => expect(screen.getByText('¿Cuál es tu correo?')).toBeTruthy());

		await fireEvent.input(input, { target: { value: 'daniel@ejemplo.com' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(3));
		// El tercer turno lleva lo ya extraído: el backend lo resta de los
		// temas pendientes para no volver a preguntar por la ciudad.
		expect(mockedNext.mock.calls[2][1].extracted).toMatchObject({
			location: 'Bogotá',
			skills_add: ['Power BI']
		});
	});

	it('recorta el transcript a la ventana reciente (32 mensajes)', async () => {
		// Una entrevista por requisitos de la JD supera los 32 mensajes:
		// el cliente debe enviar solo la ventana reciente (el backend,
		// además, recorta por su cuenta).
		const LOOP_TURN = {
			reply: 'Ok.',
			question: '¿Siguiente pregunta?',
			done: false,
			extracted: {} as Record<string, unknown>
		};
		mockedNext.mockResolvedValue(LOOP_TURN);

		render(CvChat, { cvId: 7, jdText: 'Analista de datos con Power BI', locale: 'es' });
		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(1));

		const input = screen.getByLabelText(/tu respuesta/i) as HTMLInputElement;
		for (let i = 1; i <= 34; i++) {
			await fireEvent.input(input, { target: { value: `respuesta ${i}` } });
			await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));
			await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(i + 1));
		}

		const last = mockedNext.mock.calls[mockedNext.mock.calls.length - 1][1];
		expect(last.transcript.length).toBeLessThanOrEqual(32);
		const texts = last.transcript.map((m) => m.text);
		expect(texts).toContain('respuesta 34');
		// La más antigua quedó fuera de la ventana (igualdad exacta:
		// "respuesta 1" sería subcadena de "respuesta 10".."19").
		expect(texts).not.toContain('respuesta 1');
	});

	it('avisa cuando un dato confirmado no se pudo guardar', async () => {
		// Un dato declarado y descartado en silencio (habilidad repetida,
		// tope de habilidades) es una mentira del chat: se le dice.
		mockedNext
			.mockResolvedValueOnce(FIRST_TURN)
			.mockResolvedValueOnce(FINAL_TURN);
		mockedApply.mockResolvedValueOnce({
			structured: {} as import('$api/types').CVStructuredData,
			applied: 1,
			skipped: 2
		});
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		const input = screen.getByLabelText(/tu respuesta/i) as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'Vivo en Bogotá' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		await waitFor(() =>
			expect(screen.getByText(/2 dato\(s\) no se pudieron guardar/)).toBeTruthy()
		);
	});

	it('no dice que el CV cubre la vacante cuando hubo brechas confirmadas', async () => {
		// Si el usuario solo confirmó brechas, el CV no cambia: el mensaje
		// tiene que decirlo, no prometer que el CV ya cubre la vacante.
		mockedNext.mockResolvedValueOnce({
			reply: 'Entendido, lo anoto como una brecha.',
			question: '',
			done: true,
			extracted: {
				email: null,
				phone: null,
				location: null,
				summary: null,
				skills_add: [],
				experience_notes: [],
				gaps_confirmed: ['Django', 'Vue.js']
			}
		});
		mockedApply.mockResolvedValueOnce({
			structured: {} as import('$api/types').CVStructuredData,
			applied: 0,
			skipped: 0
		});
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() =>
			expect(screen.getByText(/la vacante pide 2 cosas que confirmaste no tener/)).toBeTruthy()
		);
		expect(screen.queryByText(/Tu CV ya cubre lo que pide la vacante/)).toBeNull();
	});

	it('acumula las brechas confirmadas y las viaja al backend', async () => {
		// Las brechas (requisitos que el usuario dice no tener) no son
		// datos del CV: viajan como estado del chat para que el agente no
		// pregunte dos veces y el cierre las liste.
		mockedNext
			.mockResolvedValueOnce(FIRST_TURN)
			.mockResolvedValueOnce({
				reply: 'Entendido, lo dejamos como brecha.',
				question: '¿Algo más?',
				done: false,
				extracted: {
					email: null,
					phone: null,
					location: null,
					summary: null,
					skills_add: [],
					experience_notes: [],
					gaps_confirmed: ['Django']
				}
			})
			.mockResolvedValueOnce(THIRD_TURN);
		mockedApply.mockResolvedValueOnce({
			structured: {} as import('$api/types').CVStructuredData,
			applied: 0,
			skipped: 0
		});
		render(CvChat, { cvId: 7, jdText: '', locale: 'es' });

		await waitFor(() => expect(screen.getByText('¿En qué ciudad vives?')).toBeTruthy());

		const input = screen.getByLabelText(/tu respuesta/i) as HTMLInputElement;
		await fireEvent.input(input, { target: { value: 'No tengo Django' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(2));
		await waitFor(() => expect(screen.getByText('¿Algo más?')).toBeTruthy());

		await fireEvent.input(input, { target: { value: 'Nada más' } });
		await fireEvent.click(screen.getByRole('button', { name: /enviar/i }));

		await waitFor(() => expect(mockedNext).toHaveBeenCalledTimes(3));
		// El turno 3 lleva lo ya confirmado, brechas incluidas.
		expect(mockedNext.mock.calls[2][1].extracted).toMatchObject({
			gaps_confirmed: ['Django']
		});
	});
});
