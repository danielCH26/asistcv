import { fireEvent, render, screen, waitFor } from '@testing-library/svelte';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { saveBlob } = vi.hoisted(() => ({ saveBlob: vi.fn() }));

vi.mock('$lib/download', async () => {
	const actual = await vi.importActual<typeof import('$lib/download')>('$lib/download');
	return { ...actual, saveBlob };
});

import DownloadButtons from '$lib/components/DownloadButtons.svelte';

beforeEach(() => {
	vi.clearAllMocks();
});

describe('DownloadButtons', () => {
	it('ofrece PDF y Word', () => {
		render(DownloadButtons, { load: vi.fn() });

		expect(screen.getByRole('button', { name: /descargar pdf/i })).toBeTruthy();
		expect(screen.getByRole('button', { name: /descargar word/i })).toBeTruthy();
	});

	it('pide el PDF y guarda el archivo con el nombre que devuelve el backend', async () => {
		const load = vi.fn(async () => ({
			blob: new Blob(['%PDF-1.4'], { type: 'application/pdf' }),
			filename: 'cv-ana-torres.pdf'
		}));
		render(DownloadButtons, { load });

		await fireEvent.click(screen.getByRole('button', { name: /descargar pdf/i }));

		await waitFor(() => expect(load).toHaveBeenCalledWith('pdf'));
		expect(saveBlob).toHaveBeenCalledTimes(1);
		expect(saveBlob.mock.calls[0][1]).toBe('cv-ana-torres.pdf');
	});

	it('pide Word cuando se pulsa el segundo botón', async () => {
		const load = vi.fn(async () => ({
			blob: new Blob(['PK'], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }),
			filename: 'cv-ana-torres.docx'
		}));
		render(DownloadButtons, { load });

		await fireEvent.click(screen.getByRole('button', { name: /descargar word/i }));

		await waitFor(() => expect(load).toHaveBeenCalledWith('docx'));
		expect(saveBlob.mock.calls[0][1]).toBe('cv-ana-torres.docx');
	});

	it('muestra el error cuando la descarga falla y no guarda nada', async () => {
		const load = vi.fn(async () => {
			throw new Error('boom');
		});
		render(DownloadButtons, { load });

		await fireEvent.click(screen.getByRole('button', { name: /descargar pdf/i }));

		await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
		expect(saveBlob).not.toHaveBeenCalled();
	});

	it('deshabilita los botones mientras hay una descarga en curso', async () => {
		// A no-op default keeps the function callable: the assignment below
		// happens inside the Promise executor, which TypeScript's control
		// flow analysis does not track.
		let release: () => void = () => {};
		const load = vi.fn(
			() =>
				new Promise<{ blob: Blob; filename: string }>((resolve) => {
					release = () => resolve({ blob: new Blob(['x']), filename: 'cv.pdf' });
				})
		);
		render(DownloadButtons, { load });

		const pdfButton = screen.getByRole('button', { name: /descargar pdf/i });
		await fireEvent.click(pdfButton);

		await waitFor(() => expect(screen.getByRole('button', { name: /preparando/i })).toBeTruthy());
		expect(screen.getByRole('button', { name: /descargar word/i })).toHaveProperty('disabled', true);

		release();
		await waitFor(() => expect(screen.getByRole('button', { name: /descargar pdf/i })).toBeTruthy());
	});
});
