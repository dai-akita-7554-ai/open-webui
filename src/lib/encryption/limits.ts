// Matches the server's VaultLimits. Values and maximums are loaded from the server.
export type Limits = {
	searchSeconds: number;
	pdfMB: number;
	textMB: number;
	sheetMB: number;
	imageMB: number;
	extractSeconds: number;
	webSeconds: number;
	queries: number;
	results: number;
	webTotal: number;
	connectSeconds: number;
	pageSeconds: number;
	webPdfSeconds: number;
	pageMB: number;
	webPdfMB: number;
	pages: number;
	parallel: number;
	pythonSeconds: number;
	pythonExtend: number;
	pythonInputMB: number;
	pythonOutputMB: number;
	stdoutMB: number;
	plots: number;
};
