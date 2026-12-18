import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from open_webui.utils import local_service as service


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, LAN_CHAT_SERVICE_NAME='Example Assistant'))
        service.gpu_summary.cache_clear()
        self.addCleanup(service.gpu_summary.cache_clear)

    def test_subject(self):
        for q in (
            'このチャットのＧＰＵは？',
            '君はどのモデル？',
            'どのPCで動いていますか？',
            'ここのLLMの仕様',
            'Example Assistantのサーバは？',
            'このAIのVRAM容量は？',
        ):
            self.assertEqual(service.for_question(q), 'Example Assistant', q)
        for q in (
            'このAI論文のモデル構成を説明して',
            'このチャットの内容を要約して',
            '別サーバのGPUは？',
            'このチャットで話したGPUは？',
            '君のモデルは？を英訳して',
            'このチャットのモデルを変更するには？',
            None,
            'このチャットのGPU' * 100,
        ):
            self.assertFalse(service.for_question(q), q)
        with patch.dict(os.environ, LAN_CHAT_SERVICE_NAME=''):
            self.assertFalse(service.for_question('このチャットのGPUは？'))

    async def test_allowlist_and_cache(self):
        with (
            patch.dict(
                os.environ,
                LAN_CHAT_MACHINE='Sample workstation',
                LAN_CHAT_ENGINE='Example engine',
                LAN_CHAT_LOCAL_GPU='true',
                LAN_CHAT_SECRET='private-field',
            ),
            patch.object(subprocess, 'run', return_value=SimpleNamespace(stdout='Example GPU, 16384\n')) as run,
        ):
            for _ in range(2):
                facts = await service.context('Example Assistant', 'Model-A')
                for value in ('Sample workstation', 'Example engine', 'Example GPU', '16.0 GiB', 'Model-A'):
                    self.assertIn(value, facts)
                self.assertNotIn('private-field', facts)
            run.assert_called_once()
            self.assertIn('--query-gpu=name,memory.total', run.call_args.args[0])

    async def test_gpu_optional(self):
        with patch.object(subprocess, 'run', side_effect=OSError('private-error')) as run:
            for enabled in ('false', 'true'):
                with patch.dict(os.environ, LAN_CHAT_LOCAL_GPU=enabled):
                    facts = await service.context('Sample', '/private-path/model')
                    self.assertNotIn('private', facts)
                    self.assertNotIn('搭載GPU', facts)
            run.assert_called_once()
