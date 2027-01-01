import os
import runpy
import unittest
from unittest.mock import patch

from open_webui.utils import lan_models, lan_vision


class LocalChatModelTest(unittest.TestCase):
    def profile(self, **env):
        with patch.dict(os.environ, env, clear=True):
            module = runpy.run_path(lan_models.__file__)
        return module['chat_profile']()

    def test_alias_and_upgrade_path(self):
        self.assertEqual(lan_vision.MODEL, lan_models.MAIN_MODEL)
        self.assertEqual(
            self.profile(),
            {'id': 'Qwen3.5-122B-A10B', 'vision': True, 'previous': ['Qwen3-32B']},
        )
        self.assertEqual(
            self.profile(LAN_CHAT_MAIN_MODEL='Mistral-5-Nano-Preview'),
            {'id': 'Mistral-5-Nano-Preview', 'vision': True, 'previous': ['Qwen3-32B', 'Qwen3.5-122B-A10B']},
        )

    def test_unrecognized_settings_do_not_silently_select_a_model(self):
        for value in ('', 'unknown', 'Qwen3-Embedding-0.6B', 'Qwen3-4B-Instruct-2507'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.profile(LAN_CHAT_MAIN_MODEL=value)
