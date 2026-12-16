type SendKey = Pick<
	KeyboardEvent,
	'key' | 'keyCode' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'isComposing'
>;

export function shouldSendChat(event: SendKey, ctrlEnterToSend = false): boolean {
	if (event.isComposing || event.keyCode === 229 || event.shiftKey) return false;
	if (event.key !== 'Enter' && event.keyCode !== 13) return false;
	return !ctrlEnterToSend || event.ctrlKey || event.metaKey;
}
