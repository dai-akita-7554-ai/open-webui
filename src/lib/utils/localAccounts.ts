// The login identifier is distinct from the optional profile handle.
export const loginName = (address = '') => address.replace(/@chat\.lan$/i, '');

// Count Unicode code points, matching Python's len(), including for supplementary characters.
export const validPassword = (value: string) => value.length > 0 && [...value].length <= 256;
export const validDisplayName = (value: string) =>
	value.trim().length > 0 && [...value.trim()].length <= 64;

export const accountError = (username: string, name: string, password?: string) => {
	if (!/^[a-zA-Z0-9._-]{3,32}$/.test(username)) return 'local.usernameHint';
	if (!validDisplayName(name)) return 'local.displayHint';
	if (password !== undefined && !validPassword(password)) return 'local.passwordHint';
	return null;
};
