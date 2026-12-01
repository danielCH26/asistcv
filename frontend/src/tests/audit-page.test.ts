import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('$api/client', () => ({
	apiClient: {
		auditAnonymous: vi.fn(),
		captureAuditEmail: vi.fn()
	}
}));

import { apiClient } from '$api/client';
import { auditStore } from '$stores/audit';
import { session } from '$stores/session';
import AuditPage from '../routes/audit/+page.svelte';

const mockedAudit = vi.mocked(apiClient.auditAnonymous);

const RESULT = {
	audit_token: 'tok-123',
	score: 72,
	strengths: ['Python'],
	gaps: ['SQL'],
	energy_level: 'high',
	reasoning: 'Buen match general.'
};

const SESSION = {
	accessToken: 'access-token',
	refreshToken: 'refresh-token',
	user: {
		id: 1,
		email: 'ana@example.com',
		role: 'job_seeker' as const,
		full_name: 'Ana Pérez',
		locale: 'es'
	},
	expiresAt: Date.now() + 10 * 60 * 1000
};

beforeEach(() => {
	vi.clearAllMocks();
	auditStore.reset();
	session.clear();
});

// Localizado por placeholder, no por el label. El placeholder distingue este
// campo del textarea del CV ("texto de tu hoja de vida") y no es la cadena que
// se retoca al cambiar la redacción. Buscarlo por label ataba el test al texto
// en ingles de una etiqueta que la app nunca mostro en espanol.
const JD_PLACEHOLDER = /descripci(o|ó)n (completa )?del puesto|descripci(o|ó)n completa de la vacante|full job description|job description/i;

async function expandJd() {
	const toggle = screen.getByRole('button', { name: /vacante en mente|job opening/i });
	await fireEvent.click(toggle);
}

async function fillJd() {
	await expandJd();
	const jd = screen.getByPlaceholderText(JD_PLACEHOLDER);
	await fireEvent.input(jd, { target: { value: 'x'.repeat(60) } });
}

async function selectPdf(name = 'cv.pdf') {
	const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
	const file = new File(['%PDF-1.4 test'], name, { type: 'application/pdf' });
	await fireEvent.change(fileInput, { target: { files: [file] } });
	return file;
}

describe('audit page — upload de PDF (default)', () => {
	it('con archivo seleccionado envía multipart con cv_file, no cv_text', async () => {
		mockedAudit.mockResolvedValueOnce(RESULT);
		render(AuditPage);

		await fillJd();
		const file = await selectPdf();
		await fireEvent.click(screen.getByRole('button', { name: /auditar mi cv/i }));

		await waitFor(() => expect(mockedAudit).toHaveBeenCalledTimes(1));
		const payload = mockedAudit.mock.calls[0][0];
		expect(payload.cv_file).toBe(file);
		expect(payload.cv_text).toBeUndefined();
	});

	it('muestra nombre y tamaño del archivo seleccionado', async () => {
		render(AuditPage);

		await selectPdf('mi-cv.pdf');

		expect(screen.getByText(/mi-cv\.pdf · \d+(\.\d+)? (KB|MB)/)).toBeTruthy();
	});

	it('422 PDF_NO_TEXT renderiza el mensaje de PDF sin texto', async () => {
		const { ApiError } = await import('$api/types');
		mockedAudit.mockRejectedValueOnce(new ApiError('scan', 422, '', 'PDF_NO_TEXT'));
		render(AuditPage);

		await fillJd();
		await selectPdf('scan.pdf');
		await fireEvent.click(screen.getByRole('button', { name: /auditar mi cv/i }));

		const alert = await screen.findByRole('alert');
		expect(alert.textContent).toMatch(/texto extraíble/i);
	});
});

describe('audit page — estado del selector de modo y del CTA', () => {
	it('marca un único modo como activo', async () => {
		render(AuditPage);

		const tabs = screen.getAllByRole('tab');
		expect(tabs).toHaveLength(2);
		const [pdf, text] = tabs;

		expect(pdf.getAttribute('aria-selected')).toBe('true');
		expect(text.getAttribute('aria-selected')).toBe('false');
		expect(pdf.className).toContain('active');

		await fireEvent.click(text);

		expect(text.getAttribute('aria-selected')).toBe('true');
		expect(pdf.getAttribute('aria-selected')).toBe('false');
		expect(text.className).toContain('active');
		expect(pdf.className).not.toContain('active');
	});

	it('el CTA no se habilita hasta que hay un CV', async () => {
		render(AuditPage);

		const submit = screen.getByRole('button', { name: /auditar mi cv/i }) as HTMLButtonElement;
		expect(submit.disabled).toBe(true);
		// Y hay una pista que explica por qué.
		expect(screen.getByText(/adjunta un pdf o pega el texto de tu cv/i)).toBeTruthy();

		await selectPdf();

		await waitFor(() => expect(submit.disabled).toBe(false));
	});
});

describe('audit page — JD opcional', () => {
	it('la sección de JD está colapsada por defecto', async () => {
		render(AuditPage);

		expect(screen.queryByPlaceholderText(JD_PLACEHOLDER)).toBeNull();

		await expandJd();
		expect(screen.getByPlaceholderText(JD_PLACEHOLDER)).toBeTruthy();
	});

	it('sin JD el submit es exitoso y no envía jd_text', async () => {
		mockedAudit.mockResolvedValueOnce(RESULT);
		render(AuditPage);

		await selectPdf();
		await fireEvent.click(screen.getByRole('button', { name: /auditar mi cv/i }));

		await waitFor(() => expect(mockedAudit).toHaveBeenCalledTimes(1));
		const payload = mockedAudit.mock.calls[0][0];
		expect(payload.jd_text).toBeUndefined();
		expect(payload.cv_file).toBeTruthy();
	});

	it('expandiendo y completando el JD se envía jd_text', async () => {
		mockedAudit.mockResolvedValueOnce(RESULT);
		render(AuditPage);

		await fillJd();
		await selectPdf();
		await fireEvent.click(screen.getByRole('button', { name: /auditar mi cv/i }));

		await waitFor(() => expect(mockedAudit).toHaveBeenCalledTimes(1));
		const payload = mockedAudit.mock.calls[0][0];
		expect(payload.jd_text).toBe('x'.repeat(60));
	});
});

describe('audit page — CTA de registro según la sesión', () => {
	async function submitAndWaitForTheResult() {
		mockedAudit.mockResolvedValueOnce(RESULT);
		render(AuditPage);

		await selectPdf();
		await fireEvent.click(screen.getByRole('button', { name: /auditar mi cv/i }));
		await waitFor(() => expect(screen.getByText(String(RESULT.score))).toBeTruthy());
	}

	it('con sesión activa el resultado NO muestra el CTA de registro', async () => {
		// "Crea tu cuenta para guardar" le dice a quien ya está logueado
		// que no lo está — parte de la confusión de "audit me desloguea".
		session.set(SESSION);

		await submitAndWaitForTheResult();

		expect(screen.queryByText(/crea tu cuenta para guardar/i)).toBeNull();
	});

	it('sin sesión el resultado sí muestra el CTA de registro', async () => {
		await submitAndWaitForTheResult();

		expect(screen.getByText(/crea tu cuenta para guardar/i)).toBeTruthy();
	});
});
