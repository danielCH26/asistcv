import { fireEvent, render, screen, waitFor, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

// /profile muestra: user info + onboarding + CV list. El mock cubre los
// métodos que la página llama al montar.
vi.mock('$api/client', () => ({
	apiClient: {
		createCvStructured: vi.fn(),
		createProfile: vi.fn(),
		deleteCv: vi.fn(),
		getCv: vi.fn(),
		getProfile: vi.fn(),
		listCvs: vi.fn().mockResolvedValue([]),
		updateCv: vi.fn(),
		uploadCv: vi.fn()
	}
}));

// La página gatea todo el contenido detrás de requireSession() (client-side).
vi.mock('$stores/session', async () => {
	const { writable } = await import('svelte/store');
	const session = writable({
		user: { id: 1, email: 'test@asistcv.dev', full_name: 'Test', role: 'job_seeker' }
	});
	return {
		session,
		requireSession: vi.fn().mockResolvedValue(true),
		isOnboarding: vi.fn().mockReturnValue(false),
		completeOnboarding: vi.fn()
	};
});

import { apiClient } from '$api/client';
import ProfilePage from '../routes/profile/+page.svelte';

beforeEach(() => {
	vi.clearAllMocks();
	vi.mocked(apiClient.listCvs).mockResolvedValue([]);
});

describe('profile page — estructura básica', () => {
	it('renderiza el heading y la info del usuario', async () => {
		render(ProfilePage);

		expect(await screen.findByRole('heading', { name: /mi perfil/i })).toBeTruthy();
		// El texto del usuario está partido en nodos por el interpolador i18n.
		expect(screen.getAllByText(/test@asistcv\.dev/i)[0]).toBeTruthy();
	});

	it('muestra la sección de CVs con la empty state cuando no hay ninguno', async () => {
		render(ProfilePage);

		expect(await screen.findByText(/mis cv/i)).toBeTruthy();
		// Texto i18n broken-up en nodos — se busca el fragmento único más robusto.
		expect(screen.getAllByText(/CV cargados/i)[0]).toBeTruthy();
	});

	it('renderiza los controles de subida de CV', async () => {
		render(ProfilePage);

		expect(await screen.findByText(/subir cv en pdf/i)).toBeTruthy();
		expect(screen.getByText(/crear cv con el editor estructurado/i)).toBeTruthy();
	});
});

// El editor de edicion era un no-op que no mostraba formulario, y el
// unico formulario visible era el de CREACION, vacio: guardarlo habria
// hecho un POST de un CV nuevo (o, con editorCv seteado, un PATCH casi
// vacio que pisaba la experiencia). Estos tests fijan el contrato:
// Editar precarga los datos del CV y Guardar hace PATCH sobre ese CV.
describe('profile page — editor de edicion', () => {
	const CV_SUMMARY = {
		id: 7,
		original_filename: 'Daniel_Cordoba_CV_Automatizacion_ES.pdf',
		detected_locale: 'es',
		created_at: '2026-12-05T00:00:00Z',
		last_edited_at: '2026-12-05T00:00:00Z'
	};

	const STRUCTURED = {
		full_name: 'Daniel Elias',
		email: 'danielcordobahoward@gmail.com',
		phone: '+57 300 376 1794',
		location: 'Colombia',
		summary: 'Ingeniero especializado en automatizacion de procesos.',
		experience: [
			{
				title: 'Analista de Datos & Automatizacion',
				company: 'Gobernacion del Archipielago de San Andres',
				dates: 'Enero 2026 - Presente',
				description: 'Disenio e implemento pipelines ETL automatizados'
			}
		],
		education: [
			{
				title: 'Ingenieria en Ciencia de Datos',
				institution: 'Universidad Pontificia Bolivariana',
				dates: '2023 - 2026'
			}
		],
		skills: ['Python', 'Pipelines ETL', 'PostgreSQL'],
		languages: []
	};

	beforeEach(() => {
		vi.mocked(apiClient.listCvs).mockResolvedValue([CV_SUMMARY]);
		vi.mocked(apiClient.getCv).mockResolvedValue({
			...CV_SUMMARY,
			structured: STRUCTURED,
			raw_text: null
		} as never);
	});

	async function abrirEditor() {
		render(ProfilePage);
		const editBtn = await screen.findByRole('button', { name: 'Editar' });
		await fireEvent.click(editBtn);
		// La página tiene DOS CvStructuredForm en el DOM (el de creación,
		// colapsado, y el de edición): todas las consultas van acotadas al
		// section[aria-label="Editar CV"].
		const editor = await screen.findByRole('region', { name: 'Editar CV' });
		await within(editor).findByRole('button', { name: /guardar cv/i });
		return editor;
	}

	it('precarga los datos del CV al abrir Editar (guardar no puede pisarlos)', async () => {
		const editor = await abrirEditor();

		const nameInput = (await within(editor).findByLabelText(/nombre completo/i)) as HTMLInputElement;
		expect(nameInput.value).toBe('Daniel Elias');

		// La experiencia viaja al textarea: abrir + guardar no puede borrarla.
		const textareas = within(editor).getAllByRole('textbox') as HTMLTextAreaElement[];
		expect(textareas.some((t) => t.value.includes('pipelines ETL automatizados'))).toBe(true);
	});

	it('guardar hace PATCH sobre el CV editado, no POST de uno nuevo', async () => {
		vi.mocked(apiClient.updateCv).mockResolvedValue({
			...CV_SUMMARY,
			structured: STRUCTURED,
			raw_text: null
		} as never);

		const editor = await abrirEditor();

		await fireEvent.click(within(editor).getByRole('button', { name: /guardar cv/i }));

		await waitFor(() => expect(apiClient.updateCv).toHaveBeenCalledTimes(1));
		expect(vi.mocked(apiClient.updateCv).mock.calls[0][0]).toBe(7);
		expect(vi.mocked(apiClient.updateCv).mock.calls[0][1]).toMatchObject({
			full_name: 'Daniel Elias'
		});
		expect(apiClient.createCvStructured).not.toHaveBeenCalled();
	});

	it('cancelar cierra el editor sin llamar a la API', async () => {
		const editor = await abrirEditor();

		await fireEvent.click(within(editor).getByRole('button', { name: /cancelar/i }));

		await waitFor(() =>
			expect(screen.queryByRole('region', { name: 'Editar CV' })).toBeNull()
		);
		expect(apiClient.updateCv).not.toHaveBeenCalled();
		expect(apiClient.createCvStructured).not.toHaveBeenCalled();
	});

	// El perfil profesional y los enlaces son parte de la identidad del
	// CV: si el editor no los devuelve, el guardado los borra (y el
	// contacto del export salía sin el enlace de GitHub).
	it('guardar conserva el perfil profesional y los enlaces', async () => {
		vi.mocked(apiClient.getCv).mockResolvedValue({
			...CV_SUMMARY,
			structured: {
				...STRUCTURED,
				links: [{ label: 'GitHub', url: 'https://github.com/danielCH26' }]
			},
			raw_text: null
		} as never);
		vi.mocked(apiClient.updateCv).mockResolvedValue({
			...CV_SUMMARY,
			structured: STRUCTURED,
			raw_text: null
		} as never);

		const editor = await abrirEditor();

		const summaryBox = (await within(editor).findByLabelText(
			/perfil profesional/i
		)) as HTMLTextAreaElement;
		expect(summaryBox.value).toBe('Ingeniero especializado en automatizacion de procesos.');

		await fireEvent.click(within(editor).getByRole('button', { name: /guardar cv/i }));

		await waitFor(() => expect(apiClient.updateCv).toHaveBeenCalledTimes(1));
		expect(vi.mocked(apiClient.updateCv).mock.calls[0][1]).toMatchObject({
			summary: 'Ingeniero especializado en automatizacion de procesos.',
			links: [{ label: 'GitHub', url: 'https://github.com/danielCH26' }]
		});
	});
});
