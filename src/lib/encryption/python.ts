import type { Limits } from './limits';

type Binary = { name: string; bytes: ArrayBuffer };
export type PythonResult = { text: string; overflow: boolean; files: Binary[] };
export function validName(name: string) {
	return (
		typeof name === 'string' &&
		name.length > 0 &&
		name.length <= 255 &&
		!/[/\\\u0000-\u001f]/.test(name) &&
		name !== '.' &&
		name !== '..'
	);
}
export function pythonBlock(content: string) {
	return content.match(/```(?:python|py)\s*\n([\s\S]*?)```/i)?.[1] ?? '';
}
export function checkOutput(value: PythonResult, limits: Limits) {
	if (
		typeof value?.text !== 'string' ||
		new TextEncoder().encode(value.text).length > limits.stdoutMB * 1e6 + 4 ||
		!Array.isArray(value.files) ||
		value.files.length > 100
	)
		throw Error('Python output limit');
	let size = 0,
		images = 0;
	for (const file of value.files) {
		if (!validName(file.name) || !(file.bytes instanceof ArrayBuffer)) throw Error('Invalid file');
		size += file.bytes.byteLength;
		if (/\.(png|gif|webp|jpe?g|svg)$/i.test(file.name)) images++;
	}
	if (size > limits.pythonOutputMB * 1e6 || images > limits.plots) throw Error('Python file limit');
	return value;
}

async function assets(signal: AbortSignal) {
	const local = async (name: string) => {
		const r = await fetch('/pyodide/' + name, { signal, credentials: 'omit', redirect: 'error' });
		if (!r.ok) throw Error('Python package unavailable');
		return r.arrayBuffer();
	};
	const lock = await local('pyodide-lock.json');
	const packages = JSON.parse(new TextDecoder().decode(lock)).packages;
	const names = new Set([
		'pyodide.mjs',
		'pyodide.asm.mjs',
		'pyodide.asm.wasm',
		'python_stdlib.zip'
	]);
	function add(name: string) {
		const p = packages[name];
		if (!p || !/^[a-zA-Z0-9_.+-]+\.whl$/.test(p.file_name)) throw Error('Invalid package');
		if (names.has(p.file_name)) return;
		names.add(p.file_name);
		p.depends.forEach(add);
	}
	for (const n of ['numpy', 'pandas', 'matplotlib', 'scipy', 'openpyxl']) add(n);
	const result: Record<string, ArrayBuffer> = { 'pyodide-lock.json': lock };
	await Promise.all(
		[...names].map(async (name) => {
			result[name] = await local(name);
		})
	);
	return result;
}

// No same-origin permission. The iframe holds no secrets, only mediating a fresh worker.
// A dedicated port prevents unrelated postMessage events from completing the job.
const frameHTML = `<!doctype html>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval' blob:; worker-src blob:; connect-src 'none'; base-uri 'none'; form-action 'none'">
<script>
addEventListener('message',event=>{
 if(event.source!==parent)return;
 const port=event.ports[0];
 const worker=new Worker(URL.createObjectURL(new Blob([event.data.script],{type:'text/javascript'})));
 worker.onmessage=({data})=>{worker.terminate();port.postMessage(data)};
 worker.onerror=()=>{worker.terminate();port.postMessage({failed:true})};
 port.onmessage=()=>worker.terminate();
 const data=event.data;
 worker.postMessage(data,[...Object.values(data.assets),...data.inputs.map(f=>f.bytes)]);
},{once:true});
</script>`;

export async function executePython(
	code: string,
	files: File[],
	limits: Limits,
	signal: AbortSignal,
	onStart: () => void
) {
	if (
		files.some((f) => !validName(f.name)) ||
		new Set(files.map((f) => f.name)).size !== files.length
	)
		throw Error('Check filenames');
	if (files.reduce((sum, f) => sum + f.size, 0) > limits.pythonInputMB * 1e6)
		throw Error('Python input limit');
	const script = await fetch('/vault-python.js', {
		signal,
		credentials: 'omit',
		redirect: 'error'
	}).then((r) => {
		if (!r.ok) throw Error('Missing worker');
		return r.text();
	});
	const resources = await assets(signal);
	const inputs = await Promise.all(
		files.map(async (f) => ({ name: f.name, bytes: await f.arrayBuffer() }))
	);
	signal.throwIfAborted();
	const frame = document.createElement('iframe');
	frame.hidden = true;
	frame.sandbox.add('allow-scripts');
	const channel = new MessageChannel();
	try {
		const output = await new Promise<PythonResult>((resolve, reject) => {
			const stop = () => reject(signal.reason);
			signal.addEventListener('abort', stop, { once: true });
			channel.port1.onmessage = ({ data }) => {
				signal.removeEventListener('abort', stop);
				resolve(data);
			};
			frame.onload = () => {
				onStart();
				frame.contentWindow?.postMessage({ code, script, assets: resources, inputs, limits }, '*', [
					channel.port2,
					...Object.values(resources),
					...inputs.map((f) => f.bytes)
				]);
			};
			frame.srcdoc = frameHTML;
			document.body.appendChild(frame);
		});
		if (!output?.files) throw Error('Python runtime unavailable or file limit exceeded');
		return checkOutput(output, limits);
	} finally {
		channel.port1.postMessage('stop');
		channel.port1.close();
		frame.remove();
	}
}
