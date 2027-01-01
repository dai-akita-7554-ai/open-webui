"""The local chat server's model alias. Embedding and lightweight models are independent."""

import os

QWEN_MODEL = 'Qwen3.5-122B-A10B'
NANO_MODEL = 'Mistral-5-Nano-Preview'
MAIN_MODEL = os.environ.get('LAN_CHAT_MAIN_MODEL', QWEN_MODEL)
if MAIN_MODEL not in (QWEN_MODEL, NANO_MODEL):
    raise ValueError('Unsupported LAN_CHAT_MAIN_MODEL')


def chat_profile():
    """Describe supported transitions for the composer, never grant model access."""
    previous = ['Qwen3-32B']
    if MAIN_MODEL == NANO_MODEL:
        previous.append(QWEN_MODEL)
    return {'id': MAIN_MODEL, 'vision': True, 'previous': previous}
