/**
 * Formats the CV export endpoints accept.
 */
export type DownloadFormat = 'pdf' | 'docx';

/**
 * Trigger a browser download for a Blob.
 *
 * The export endpoints answer with `Content-Disposition: attachment`, but
 * `fetch` does not honour that header — the file only reaches the user's
 * disk if the client turns the response into an object URL and clicks a
 * synthetic anchor. `URL.revokeObjectURL` runs right after the click so
 * the blob does not stay in memory.
 *
 * @param blob - File content.
 * @param filename - Name proposed to the browser.
 */
export function saveBlob(blob: Blob, filename: string): void {
	const url = URL.createObjectURL(blob);
	const link = document.createElement('a');
	link.href = url;
	link.download = filename;
	link.rel = 'noopener';
	document.body.appendChild(link);
	link.click();
	link.remove();
	URL.revokeObjectURL(url);
}
