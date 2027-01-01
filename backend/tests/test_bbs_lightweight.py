"""A private board, a fake child and a local Unix socket. No model files or GPU required."""

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web

from open_webui.bbs import lightweight, minds
from open_webui.bbs.store import Store


class LightweightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = Store(self.root / 'hdd' / 'community' / 'matrix' / 'bbs.sqlite3')
        self.enterContext(patch.dict('sys.modules', {'open_webui.env': SimpleNamespace(DATA_DIR=self.root / 'data')}))
        self.enterContext(patch.dict(os.environ, LAN_CHAT_LOCAL_GPU='true', LAN_CHAT_IMAGE_DIR=''))
        self.proc = SimpleNamespace(returncode=None, kill=Mock(), wait=AsyncMock())

    def test_private_stable_selection_and_ineligible_rosters(self):
        profiles = minds.profiles()
        self.store.init(profiles)
        self.store.post(None, '過去', '', '自分の投稿', [1, 0], 1)
        before = self.store.context(1)
        roster = self.store.path.parent / '4b-residents.json'

        def read():
            return lightweight.residents(self.store)

        self.assertFalse(read())
        ids = list(range(1, 21))
        roster.write_text(json.dumps(ids))
        self.assertEqual(read(), frozenset(ids))
        self.store.init(minds.profiles())
        self.assertEqual(read(), frozenset(ids))
        self.assertEqual(before, self.store.context(1))
        with patch.dict(os.environ, LAN_CHAT_LOCAL_GPU='false'):
            self.assertFalse(read())
        verifier = next(i for i, p in enumerate(profiles, 1) if p['role'] == 'verify')
        bad_ids = [[x] + ids[1:] for x in [True, 2, 999, verifier, '1']]
        for invalid in [ids[:-1], ids + [21], *bad_ids]:
            roster.write_text(json.dumps(invalid))
            with self.assertLogs(lightweight.__name__, level='WARNING'):
                self.assertFalse(read())

    async def test_resource_guard_and_fixed_offline_worker(self):
        def memory(gigabytes):
            return {'free': gigabytes * 1024**3}

        with (
            patch.object(lightweight.sampler, 'snapshot') as load,
            patch.object(asyncio, 'create_subprocess_exec', return_value=self.proc) as spawn,
        ):
            for sample in ({}, dict(vram=memory(5), ram=memory(12)), dict(vram=memory(8), ram=memory(4))):
                load.return_value = sample
                with self.assertRaises(RuntimeError):
                    await lightweight._start('/tmp', 'test.sock')
            spawn.assert_not_awaited()
            load.return_value = dict(vram=memory(6), ram=memory(5))
            await lightweight._start('/tmp', 'test.sock')
            args, options = spawn.await_args
            engine = self.root / 'engine'
            self.assertEqual(args[0], str(engine / 'llama-b13802/llama-server'))
            self.assertEqual(
                [Path(path) for path in options['env']['LD_LIBRARY_PATH'].split(':')],
                [engine / 'llama-b13802', engine / 'cudart-llama-b13802-bin-ubuntu-cuda-12.8-x64'],
            )
            for flag, value in (
                ('--model', str(self.root / 'illustration/weights/z-encoder.gguf')),
                ('--host', 'test.sock'),
                ('--alias', lightweight.MODEL),
                ('--parallel', '1'),
                ('--ctx-size', '24576'),
                ('--cache-type-k', 'q8_0'),
                ('--cache-type-v', 'q8_0'),
            ):
                self.assertEqual(args[args.index(flag) + 1], value)
            for flag in ('--offline', '--no-context-shift', '--no-webui', '--no-mmproj', '--no-chat-input-special'):
                self.assertIn(flag, args)
            self.assertNotIn('WEBUI_SECRET_KEY', options['env'])
            self.assertEqual(options['stderr'], asyncio.subprocess.DEVNULL)

            images = self.root / 'custom-images'
            with patch.dict(os.environ, LAN_CHAT_IMAGE_DIR=str(images)):
                await lightweight._start('/tmp', 'test.sock')
            override = spawn.await_args.args
            self.assertEqual(override[0], args[0])
            self.assertEqual(override[override.index('--model') + 1], str(images / 'weights/z-encoder.gguf'))

    async def test_arrival_before_process_handle_is_ready(self):
        await self.enterAsyncContext(asyncio.timeout(3))
        spawning, finish = asyncio.Event(), asyncio.Event()

        async def spawn(*args, **kwargs):
            spawning.set()
            await finish.wait()
            return self.proc

        memory = dict(free=8 * 1024**3)
        with (
            patch.object(lightweight.sampler, 'snapshot', return_value=dict(vram=memory, ram=memory)),
            patch.object(asyncio, 'create_subprocess_exec', side_effect=spawn),
        ):
            task = asyncio.create_task(lightweight._start('/tmp', 'test.sock'))
            await spawning.wait()
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            finish.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.proc.kill.assert_called_once()
            self.proc.wait.assert_awaited_once()

    async def test_private_socket_template_count_and_completion(self):
        seen = []

        async def handler(request):
            seen.append(request.path)
            if request.path == '/props':
                return web.json_response(
                    dict(
                        model_alias=lightweight.MODEL,
                        total_slots=1,
                        default_generation_settings=dict(n_ctx=24576),
                    )
                )
            data = await request.json()
            if request.path == '/apply-template':
                self.assertEqual(data['messages'], messages)
                return web.json_response(dict(prompt='template'))
            if request.path == '/tokenize':
                self.assertEqual(data, dict(content='template', add_special=False, parse_special=True))
                return web.json_response(dict(tokens=[4, 5]))
            self.assertEqual(data['model'], lightweight.MODEL)
            self.assertNotIn('reasoning_budget_tokens', data)
            self.assertEqual(data['chat_template_kwargs'], {'enable_thinking': False})
            self.assertEqual(data['messages'], messages)
            self.assertNotIn('tools', data)
            self.assertNotIn('Cookie', request.headers)
            self.assertNotIn('Authorization', request.headers)
            row = dict(finish_reason='stop', message=dict(content='{"action":"skip"}'))
            return web.json_response(dict(choices=[row]))

        async def start(temp, socket):
            self.assertEqual(Path(temp).stat().st_mode & 0o077, 0)
            app = web.Application()
            app.router.add_route('*', '/{tail:.*}', handler)
            runner = web.AppRunner(app)
            self.addAsyncCleanup(runner.cleanup)
            await runner.setup()
            await web.UnixSite(runner, socket).start()
            return self.proc

        messages = [dict(role='system', content='選んでください'), dict(role='user', content='{}')]
        with patch.object(lightweight, '_start', side_effect=start):
            async with lightweight.visit() as complete:
                self.assertEqual(await complete(messages, {}, {'max_tokens': 192}), {'action': 'skip'})
        self.assertEqual(seen, ['/props', '/apply-template', '/tokenize', '/v1/chat/completions'])
        self.proc.kill.assert_called_once()
        self.proc.wait.assert_awaited_once()

    async def test_cancel_during_startup_and_timeout_reap_worker(self):
        started = asyncio.Event()
        await self.enterAsyncContext(asyncio.timeout(3))

        async def starting(*args):
            started.set()
            await asyncio.Event().wait()

        async def launch():
            async with lightweight.visit():
                self.fail('Unexpected ready state')

        with (
            patch.object(lightweight, '_start', return_value=self.proc),
            patch.object(lightweight, '_ready', side_effect=starting) as ready,
        ):
            task = asyncio.create_task(launch())
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.proc.wait.assert_awaited_once()
            ready.side_effect = TimeoutError
            with self.assertRaises(TimeoutError):
                await launch()
        self.assertEqual(self.proc.kill.call_count, 2)
        self.assertEqual(self.proc.wait.await_count, 2)
