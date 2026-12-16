import { WEBUI_API_BASE_URL } from '$lib/constants';

// Raw bytes go only to the local service, never to file storage or a third party.
async function requestOCR(image: Blob, proof: string, resize: boolean, signal?: AbortSignal) {
	const response = await fetch(WEBUI_API_BASE_URL + '/vault/ocr' + (resize ? '?resize=true' : ''), {
		method: 'POST',
		headers: {
			Authorization: 'Bearer ' + localStorage.token,
			'Content-Type': 'application/octet-stream',
			...(proof ? { 'X-Vault-Proof': proof } : {})
		},
		body: image,
		cache: 'no-store',
		redirect: 'error',
		signal
	});
	if (!response.ok) throw Error('OCR unavailable');
	return response;
}

export async function imageOCR(
	image: Blob,
	proof: string,
	signal: AbortSignal
): Promise<{ text: string; url: string }> {
	return (await requestOCR(image, proof, false, signal)).json();
}

export async function prepareInlineImage(image: Blob, proof: string, signal?: AbortSignal) {
	return (await requestOCR(image, proof, true, signal)).blob();
}
